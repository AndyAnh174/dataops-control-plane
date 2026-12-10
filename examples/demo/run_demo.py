"""Local demo: four Jenkins-like builds of the BanThuoc catalogue import against a running platform.

    build #100  clean batch                    -> gate passes, run SUCCESS
    build #101  supplier API timed out         -> RCA SOURCE_TIMEOUT -> RETRY (automatic)
    build #102  part of the prices in thousand -> every rule passes, the model holds the batch
                                                  -> QUARANTINE (automatic)
    build #103  smoke test after deploy failed -> IMAGE_CRASH -> ROLLBACK_IMAGE waits for approval

A small HTTP server plays the CI recovery job: it checks the HMAC signature of each recovery
webhook, "runs" the action and reports the re-test with `dataops-cli verify`. The CLI itself
is downloaded from the platform, like a real pipeline would.

Platform side (see examples/demo/README.md): compose.release.yaml with
DATAOPS_AUTOMATIC_RECOVERY_ENABLED=true and DATAOPS_RECOVERY_WEBHOOK_URL pointing here.

    DATAOPS_URL=http://localhost:8000 DATAOPS_TOKEN=<project token> \\
    DATAOPS_RECOVERY_WEBHOOK_SECRET=<same as the platform> \\
    uv run python examples/demo/run_demo.py
"""

import argparse
import csv
import hashlib
import hmac
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "benchmark" / "anomaly"))
from simulate import inject, normal_rows  # noqa: E402

CONFIG = ROOT / "examples" / "banthuoc-catalog.json"
MAX_SKEW_SECONDS = 300


def say(message: str) -> None:
    print(time.strftime("%H:%M:%S"), message, flush=True)


class Pipeline:
    """One Jenkins build: its own workspace and the environment Jenkins would export."""

    def __init__(self, cli: Path, workdir: Path, job: str, number: int) -> None:
        self.cli = cli
        self.workspace = workdir / f"{job}-{number}"
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.env = {
            **os.environ,
            "JOB_NAME": job,
            "BUILD_NUMBER": str(number),
            "GIT_COMMIT": hashlib.sha1(f"{job}{number}".encode()).hexdigest(),
            "BRANCH_NAME": "main",
            "PYTHONIOENCODING": "utf-8",
        }

    def cli_run(self, *args: str, env: dict | None = None) -> int:
        result = subprocess.run(  # noqa: S603 - fixed interpreter and CLI path
            [sys.executable, str(self.cli), *args],
            cwd=self.workspace,
            env={**self.env, **(env or {})},
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        for line in (result.stdout + result.stderr).splitlines():
            if line.startswith(("dataops", "data: [FAIL]")):
                print("           " + line, flush=True)
        return result.returncode

    def write(self, name: str, text: str) -> Path:
        path = self.workspace / name
        path.write_text(text, encoding="utf-8")
        return path

    def batch(self, rows: list[dict[str, str]]) -> Path:
        path = self.workspace / "catalog.csv"
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        return path


class RecoveryJob(BaseHTTPRequestHandler):
    """Plays the CI recovery job behind DATAOPS_RECOVERY_WEBHOOK_URL."""

    cli: Path
    workdir: Path
    secret: bytes
    done: list

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        timestamp = self.headers.get("X-DataOps-Timestamp", "")
        expected = (
            "sha256=" + hmac.new(self.secret, f"{timestamp}.".encode() + body, "sha256").hexdigest()
        )
        fresh = timestamp.isdigit() and abs(time.time() - int(timestamp)) < MAX_SKEW_SECONDS
        if not fresh or not hmac.compare_digest(
            expected, self.headers.get("X-DataOps-Signature", "")
        ):
            say("recovery job: rejected a webhook with a bad signature")
            self.send_response(401)
            self.end_headers()
            return
        self.send_response(202)
        self.end_headers()
        request = json.loads(body)
        threading.Thread(target=self.recover, args=(request,), daemon=True).start()

    def recover(self, request: dict) -> None:
        action = request["recovery_action"]
        say(
            f"recovery job: {action} for {request['source_run']} "
            f"(stage {request['failed_stage']}, parameters {json.dumps(request['parameters'])})"
        )
        time.sleep(2)  # the real job retries the import, moves the batch, or switches colour
        job = Pipeline(self.cli, self.workdir, "dataops-recovery", len(self.done) + 1)
        code = job.cli_run(
            "verify",
            "--status",
            "PASSED",
            "--details",
            json.dumps({"action": action, "re_test": "passed"}),
            env={
                "INCIDENT_ID": request["incident_id"],
                "ATTEMPT_ID": request["attempt_id"],
                "IDEMPOTENCY_KEY": request["idempotency_key"],
                "EXTERNAL_REFERENCE": request["external_reference"],
            },
        )
        self.done.append((action, request["source_run"], code))

    def log_message(self, *args) -> None:
        return


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--listen", default="127.0.0.1:9099", help="recovery webhook address")
    parser.add_argument("--job", default="banthuoc-catalog-import")
    parser.add_argument("--first-build", type=int, default=100)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--wait-minutes", type=float, default=15)
    args = parser.parse_args()
    for name in ("DATAOPS_URL", "DATAOPS_TOKEN", "DATAOPS_RECOVERY_WEBHOOK_SECRET"):
        if not os.environ.get(name):
            parser.error(f"set {name}")
    os.environ.setdefault("DATAOPS_PROVIDER", "jenkins")
    os.environ.setdefault("DATAOPS_PROJECT_REF", "andyanh174/banthuoc-seo")
    url = os.environ["DATAOPS_URL"].rstrip("/")

    workdir = Path(tempfile.mkdtemp(prefix="dataops-demo-"))
    cli = workdir / "dataops-cli.py"
    with urllib.request.urlopen(f"{url}/agent/dataops-cli.py", timeout=10) as response:  # noqa: S310
        cli.write_bytes(response.read())
    say(f"downloaded dataops-cli from {url}/agent/dataops-cli.py into {workdir}")

    host, port = args.listen.rsplit(":", 1)
    RecoveryJob.cli, RecoveryJob.workdir = cli, workdir
    RecoveryJob.secret = os.environ["DATAOPS_RECOVERY_WEBHOOK_SECRET"].encode()
    RecoveryJob.done = []
    server = ThreadingHTTPServer((host, int(port)), RecoveryJob)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    say(f"recovery job listening on http://{args.listen}")

    rng = np.random.default_rng(args.seed)
    number = args.first_build

    def build(title: str) -> Pipeline:
        nonlocal number
        say(f"--- build #{number}: {title}")
        pipeline = Pipeline(cli, workdir, args.job, number)
        number += 1
        pipeline.cli_run("event", "RUNNING")
        return pipeline

    def data_tests(pipeline: Pipeline, rows: list[dict[str, str]]) -> int:
        batch = pipeline.batch(rows)
        code = pipeline.cli_run("profile", str(batch), "--config", str(CONFIG), "--out", "dq.json")
        if code:
            return code
        return pipeline.cli_run("report", "dq.json", "--gate")

    clean = build("clean catalogue batch")
    code = data_tests(clean, normal_rows(rng))
    clean.cli_run("event", "SUCCESS" if code == 0 else "FAILED", "--stage", "data-tests")
    say(f"gate exit code {code}")

    timeout = build("supplier price feed times out")
    log = timeout.write(
        "import.log",
        "Fetching supplier price feed https://supplier.example/api/prices\n"
        "ERROR requests.exceptions.ReadTimeout: supplier API timed out after 30 s\n",
    )
    timeout.cli_run("logs", str(log), "--stage", "import")
    timeout.cli_run("event", "FAILED", "--stage", "import")

    silent = build("part of the prices entered in thousand VND")
    code = data_tests(silent, inject(rng, normal_rows(rng), "price_unit_error"))
    say(f"gate exit code {code} (3 = batch held by the anomaly model)")
    log = silent.write("gate.log", "ERROR data gate: anomaly model held the catalogue batch\n")
    silent.cli_run("logs", str(log), "--stage", "data-tests")
    silent.cli_run("event", "FAILED", "--stage", "data-tests")

    crash = build("new release fails its smoke test")
    code = data_tests(crash, normal_rows(rng))
    log = crash.write(
        "smoke.log",
        "deploy: switched banthuoc-seo to green\n"
        "ERROR smoke test failed: GET /api/health returned 502 Bad Gateway\n",
    )
    crash.cli_run("logs", str(log), "--stage", "smoke-test")
    crash.cli_run("event", "FAILED", "--stage", "smoke-test")

    say(
        "waiting for recovery: RETRY and QUARANTINE run on their own; approve the rollback in "
        f"{url}/app (incident of build #{number - 1})"
    )
    deadline = time.monotonic() + args.wait_minutes * 60
    while len(RecoveryJob.done) < 3 and time.monotonic() < deadline:
        time.sleep(1)
    server.shutdown()
    for action, source_run, code in RecoveryJob.done:
        say(f"recovered {source_run}: {action}, verification {'sent' if code == 0 else 'FAILED'}")
    return 0 if len(RecoveryJob.done) == 3 else 1


if __name__ == "__main__":
    sys.exit(main())
