#!/usr/bin/env python3
"""dataops-cli: connect any CI job to a DataOps Platform (single file, standard library only).

Get it from your platform (`curl -fsSL "$DATAOPS_URL/agent/dataops-cli.py" -o dataops-cli.py`)
or run it from the platform image
(`docker run --rm IMAGE python -m dataops_control_plane.agent.dataops_cli ...`). Python 3.9+.

    dataops-cli event RUNNING                       # start of the build
    dataops-cli profile batch.csv --config data.json --out dq.json   # data tests + profile
    dataops-cli report dq.json --gate               # send; exit 3 if the anomaly model rejects it
    dataops-cli logs build.log --stage deploy       # attach log lines to the run
    dataops-cli event FAILED --stage data-tests     # end of the build (or SUCCESS)
    dataops-cli verify --status PASSED              # recovery jobs: report the re-test result

Environment:
    DATAOPS_URL, DATAOPS_TOKEN    platform URL and the project token (secret)
    DATAOPS_PROVIDER              jenkins | gitlab | github | ... (as registered in the platform)
    DATAOPS_PROJECT_REF           repository registered in the platform, e.g. owner/repo
    Run identity is read from the CI: Jenkins (JOB_NAME, BUILD_NUMBER, GIT_COMMIT, BRANCH_NAME),
    GitLab (CI_*), GitHub Actions (GITHUB_*); DATAOPS_RUN_ID / DATAOPS_COMMIT / DATAOPS_BRANCH
    override them.
    Recovery jobs: INCIDENT_ID, ATTEMPT_ID, IDEMPOTENCY_KEY, EXTERNAL_REFERENCE.

Reporting is best effort (a platform outage never fails your build) except `report --gate`
and `verify`, whose answers the build depends on.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

UTC = timezone.utc  # noqa: UP017 - datetime.UTC needs Python 3.11; CI agents may have 3.9

VERSION = "0.2.0"
RUN_ID_FILE = Path(".dataops-run-id")
ANOMALY_EXIT_CODE = 3
RULE_FAILURE_EXIT_CODE = 1


# --------------------------------------------------------------------------- profiling


def _number(raw: object) -> float | None:
    if raw is None:
        return None
    text = str(raw).strip().replace(",", ".")
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _quantile(sorted_values: list[float], q: float) -> float:
    if not sorted_values:
        return 0.0
    position = (len(sorted_values) - 1) * q
    lower, upper = math.floor(position), math.ceil(position)
    if lower == upper:
        return sorted_values[lower]
    weight = position - lower
    return sorted_values[lower] * (1 - weight) + sorted_values[upper] * weight


def _field_value(row: dict, field: dict) -> float | None:
    """Numeric value of a field: one column, or the sum of the positive values of several."""
    if "columns" in field:
        values = [_number(row.get(column)) for column in field["columns"]]
        return sum(value for value in values if value is not None and value > 0)
    return _number(row.get(field["column"]))


def _blank(row: dict, column: str) -> bool:
    value = row.get(column)
    return value is None or not str(value).strip()


def profile_rows(rows: list[dict], config: dict) -> dict[str, float]:
    """Numeric profile of one batch, driven by the `fields` section of the config.

    Feature names: row_count, null_rate.<f>, duplicate_rate.<f>, zero_rate.<f>,
    <transform>_<f>.<stat>, rate.<name>, unknown_rate.<f>, entropy.<f>.
    """
    count = len(rows)
    features: dict[str, float] = {"row_count": float(count)}
    fields: dict = config.get("fields", {})
    if count == 0:
        for name, field in fields.items():
            for feature in _feature_names_for(name, field):
                features[feature] = 0.0
        return features
    for name, field in fields.items():
        numeric = field.get("numeric")
        values = [_field_value(row, field) for row in rows] if numeric else None
        if field.get("null_rate"):
            if numeric:
                nulls = sum(1 for value in values if value is None)
            else:
                nulls = sum(_blank(row, field["column"]) for row in rows)
            features[f"null_rate.{name}"] = nulls / count
        if field.get("key"):
            present = [str(row.get(field["column"]) or "").strip() for row in rows]
            present = [value for value in present if value]
            features[f"duplicate_rate.{name}"] = (len(present) - len(set(present))) / count
        if field.get("zero_rate"):
            features[f"zero_rate.{name}"] = (
                sum(1 for value in values if value is not None and value <= 0) / count
            )
        if numeric == "log10":
            transformed = sorted(math.log10(v) for v in values if v is not None and v > 0)
        elif numeric == "log1p":
            transformed = [math.log1p(max(v, 0.0)) for v in values if v is not None]
        elif numeric == "raw":
            transformed = sorted(v for v in values if v is not None)
        else:
            transformed = None
        if transformed is not None:
            mean = sum(transformed) / len(transformed) if transformed else 0.0
            for stat in field.get("stats", ["mean"]):
                key = f"{numeric}_{name}.{stat}"
                if stat == "mean":
                    features[key] = mean
                elif stat == "std":
                    features[key] = (
                        math.sqrt(sum((v - mean) ** 2 for v in transformed) / len(transformed))
                        if transformed
                        else 0.0
                    )
                elif stat.startswith("p") and stat[1:].isdigit():
                    features[key] = _quantile(sorted(transformed), int(stat[1:]) / 100)
        if "value_rates" in field:
            counts = Counter(str(row.get(field["column"]) or "").strip() for row in rows)
            for rate_name, matches in field["value_rates"].items():
                features[f"rate.{rate_name}"] = sum(counts.get(v, 0) for v in matches) / count
        if "allowed" in field:
            allowed = list(field["allowed"])
            counts = Counter(str(row.get(field["column"]) or "").strip() for row in rows)
            if field.get("unknown_rate", True):
                unknown = sum(n for value, n in counts.items() if value not in allowed)
                features[f"unknown_rate.{name}"] = unknown / count
            if field.get("entropy", True):
                entropy = 0.0
                for value in allowed:
                    share = counts.get(value, 0) / count
                    if share > 0:
                        entropy -= share * math.log(share)
                features[f"entropy.{name}"] = entropy
    return features


def _feature_names_for(name: str, field: dict) -> list[str]:
    names = []
    if field.get("null_rate"):
        names.append(f"null_rate.{name}")
    if field.get("key"):
        names.append(f"duplicate_rate.{name}")
    if field.get("zero_rate"):
        names.append(f"zero_rate.{name}")
    if field.get("numeric") in {"log10", "log1p", "raw"}:
        names += [f"{field['numeric']}_{name}.{stat}" for stat in field.get("stats", ["mean"])]
    names += [f"rate.{rate}" for rate in field.get("value_rates", {})]
    if "allowed" in field:
        if field.get("unknown_rate", True):
            names.append(f"unknown_rate.{name}")
        if field.get("entropy", True):
            names.append(f"entropy.{name}")
    return names


def rule_checks(rows: list[dict], config: dict, profile: dict[str, float] | None = None) -> list:
    """Static data tests from the `rules` section (the data-quality report `checks`)."""
    profile = profile if profile is not None else profile_rows(rows, config)
    rules = config.get("rules", {})
    required = list(config.get("required_columns", []))
    columns = set().union(*(row.keys() for row in rows)) if rows else set()
    checks = []

    def add(check_id, dimension, success, expectation, expected, observed):
        checks.append(
            {
                "id": check_id,
                "dimension": dimension,
                "success": bool(success),
                "expectation": expectation,
                "expected": expected,
                "observed": observed,
            }
        )

    if required:
        missing = [column for column in required if column not in columns]
        add(
            "schema.required_columns",
            "schema",
            not missing,
            "expect_table_columns_to_contain_set",
            required,
            missing,
        )
    if "min_rows" in rules:
        add(
            "volume.min_rows",
            "volume",
            profile["row_count"] >= rules["min_rows"],
            "expect_table_row_count_to_be_at_least",
            rules["min_rows"],
            int(profile["row_count"]),
        )
    for name, limit in rules.get("max_null_rate", {}).items():
        observed = profile.get(f"null_rate.{name}", 0.0)
        add(
            f"completeness.{name}",
            "completeness",
            observed <= limit,
            "expect_column_values_to_not_be_null"
            if limit == 0
            else "expect_column_null_rate_at_most",
            float(limit),
            round(observed, 4),
        )
    for name, limit in rules.get("max_duplicate_rate", {}).items():
        observed = profile.get(f"duplicate_rate.{name}", 0.0)
        add(
            f"uniqueness.{name}",
            "uniqueness",
            observed <= limit,
            "expect_column_duplicate_rate_at_most",
            limit,
            round(observed, 4),
        )
    for name, limit in rules.get("max_zero_rate", {}).items():
        observed = profile.get(f"zero_rate.{name}", 0.0)
        add(
            f"validity.{name}_positive",
            "validity",
            observed <= limit,
            "expect_column_zero_or_negative_rate_at_most",
            limit,
            round(observed, 4),
        )
    return checks


def build_report(rows: list[dict], config: dict) -> dict:
    profile = profile_rows(rows, config)
    checks = rule_checks(rows, config, profile) or [
        {
            "id": "volume.non_empty",
            "dimension": "volume",
            "success": bool(rows),
            "expectation": "expect_table_row_count_to_be_at_least",
            "expected": 1,
            "observed": len(rows),
        }
    ]
    passed = sum(1 for check in checks if check["success"])
    return {
        "schema_version": "1.1",
        "contract": config.get("contract", {"name": "dataset", "version": "1"}),
        "scenario": "none",
        "success": bool(rows) and passed == len(checks),
        "summary": {"checks": len(checks), "passed": passed, "failed": len(checks) - passed},
        "checks": checks,
        "dataset": {"row_count": len(rows), "columns": list(rows[0].keys()) if rows else ["empty"]},
        "generated_at": datetime.now(UTC).isoformat(),
        "profile": {name: value for name, value in profile.items() if name != "row_count"},
    }


def read_csv(path: Path, config: dict) -> list[dict]:
    with path.open(encoding=config.get("encoding", "utf-8-sig"), newline="") as handle:
        return list(csv.DictReader(handle, delimiter=config.get("delimiter", ",")))


# --------------------------------------------------------------------------- platform API


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _request(method: str, path: str, body: object) -> dict:
    url = _env("DATAOPS_URL").rstrip("/") + path
    if not url.startswith(("https://", "http://")):
        raise ValueError("DATAOPS_URL must be an http(s) URL")
    request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method=method)
    request.add_header("Content-Type", "application/json")
    request.add_header("Authorization", "Bearer " + _env("DATAOPS_TOKEN"))
    request.add_header("User-Agent", f"dataops-cli/{VERSION}")
    with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310 - scheme checked
        payload = response.read()
    return json.loads(payload) if payload else {}


def _run_identity() -> tuple[str, str, str]:
    run_id = _env("DATAOPS_RUN_ID")
    if not run_id:
        if _env("BUILD_NUMBER"):
            run_id = f"{_env('JOB_NAME', 'job')}#{_env('BUILD_NUMBER')}"
        elif _env("CI_PIPELINE_ID"):
            run_id = f"{_env('CI_PROJECT_PATH', 'gitlab')}#{_env('CI_PIPELINE_ID')}"
        elif _env("GITHUB_RUN_ID"):
            run_id = f"{_env('GITHUB_WORKFLOW', 'github')}#{_env('GITHUB_RUN_ID')}"
        else:
            run_id = "local#" + datetime.now(UTC).strftime("%Y%m%d%H%M%S")
    commit = (
        _env("DATAOPS_COMMIT")
        or _env("GIT_COMMIT")
        or _env("CI_COMMIT_SHA")
        or _env("GITHUB_SHA")
        or "0000000"
    )
    branch = (
        _env("DATAOPS_BRANCH")
        or _env("BRANCH_NAME")
        or _env("GIT_BRANCH")
        or _env("CI_COMMIT_REF_NAME")
        or _env("GITHUB_REF_NAME")
        or "main"
    )
    if branch.startswith("origin/"):
        branch = branch[len("origin/") :]
    return run_id, commit[:128], branch


def _run_id() -> str:
    if not RUN_ID_FILE.exists():
        raise RuntimeError("send `event RUNNING` first: no DataOps run id for this build")
    return RUN_ID_FILE.read_text(encoding="utf-8").strip()


def command_event(args: argparse.Namespace) -> int:
    run_id, commit, branch = _run_identity()
    body = {
        "event_id": f"{_env('DATAOPS_PROVIDER', 'jenkins')}:{run_id}:{args.status}",
        "event_type": "pipeline.status",
        "occurred_at": datetime.now(UTC).isoformat(),
        "provider": _env("DATAOPS_PROVIDER", "jenkins"),
        "project_ref": _env("DATAOPS_PROJECT_REF"),
        "external_run_id": run_id,
        "attempt": 1,
        "commit_sha": commit,
        "branch": branch,
        "status": args.status,
    }
    if args.stage:
        body["failed_stage"] = args.stage
    receipt = _request("POST", "/api/v1/events/pipeline", body)
    RUN_ID_FILE.write_text(receipt["run_id"], encoding="utf-8")
    print(f"dataops: run {receipt['run_id']} -> {receipt['run_status']}")
    return 0


def command_logs(args: argparse.Namespace) -> int:
    lines = Path(args.file).read_text(encoding="utf-8", errors="replace").splitlines()[-400:]
    now = datetime.now(UTC).isoformat()
    entries = []
    for sequence, line in enumerate(lines):
        if not line.strip():
            continue
        lowered = line.lower()
        level = "ERROR" if ("error" in lowered or "traceback" in lowered) else "INFO"
        entries.append(
            {
                "occurred_at": now,
                "job_name": _env("JOB_NAME") or _env("CI_JOB_NAME") or "ci",
                "stage": args.stage,
                "level": level,
                "stream": "stdout",
                "sequence": sequence,
                "message": line[:100_000],
            }
        )
    if entries:
        _request("POST", f"/api/v1/runs/{_run_id()}/logs", {"entries": entries[-500:]})
    print(f"dataops: sent {len(entries)} log lines for {args.stage}")
    return 0


def command_profile(args: argparse.Namespace) -> int:
    config = json.loads(Path(args.config).read_text(encoding="utf-8"))
    rows = read_csv(Path(args.csv_file), config)
    report = build_report(rows, config)
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for check in report["checks"]:
        mark = "PASS" if check["success"] else "FAIL"
        print(f"data: [{mark}] {check['id']}: observed {check['observed']}")
    return 0 if report["success"] else RULE_FAILURE_EXIT_CODE


def command_report(args: argparse.Namespace) -> int:
    report = json.loads(Path(args.file).read_text(encoding="utf-8"))
    try:
        receipt = _request("POST", f"/api/v1/runs/{_run_id()}/reports/data-quality", report)
    except (OSError, urllib.error.URLError, RuntimeError, ValueError) as exc:
        if args.gate:
            print(f"dataops: cannot score the batch ({exc}); holding it", file=sys.stderr)
            return ANOMALY_EXIT_CODE
        raise
    verdict = receipt.get("anomaly")
    print("dataops: anomaly verdict " + json.dumps(verdict))
    if args.gate and verdict and verdict.get("is_anomaly"):
        return ANOMALY_EXIT_CODE
    return 0


def command_verify(args: argparse.Namespace) -> int:
    body = {
        "idempotency_key": _env("IDEMPOTENCY_KEY"),
        "status": args.status,
        "external_reference": _env("EXTERNAL_REFERENCE"),
        "details": json.loads(args.details),
    }
    path = (
        f"/api/v1/incidents/{_env('INCIDENT_ID')}/recovery-attempts/"
        f"{_env('ATTEMPT_ID')}/verification"
    )
    receipt = _request("POST", path, body)
    print(f"dataops: verification {args.status} -> attempt {receipt.get('status')}")
    return 0


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(prog="dataops-cli", description=__doc__.split("\n")[0])
    parser.add_argument("--version", action="version", version=f"dataops-cli {VERSION}")
    commands = parser.add_subparsers(dest="command", required=True)
    event = commands.add_parser("event", help="report the build status")
    event.add_argument("status", choices=["RUNNING", "SUCCESS", "FAILED", "CANCELED"])
    event.add_argument("--stage", default="")
    logs = commands.add_parser("logs", help="attach a log file to the run")
    logs.add_argument("file")
    logs.add_argument("--stage", required=True)
    profile = commands.add_parser("profile", help="data tests + profile of a CSV batch")
    profile.add_argument("csv_file")
    profile.add_argument("--config", required=True)
    profile.add_argument("--out", default="data-quality-report.json")
    report = commands.add_parser("report", help="send a data-quality report")
    report.add_argument("file")
    report.add_argument("--gate", action="store_true", help="exit 3 when the batch is anomalous")
    verify = commands.add_parser("verify", help="report a recovery verification")
    verify.add_argument("--status", choices=["PASSED", "FAILED"], required=True)
    verify.add_argument("--details", default="{}")
    args = parser.parse_args(argv)

    if args.command == "profile":
        return command_profile(args)
    strict = args.command == "verify" or getattr(args, "gate", False)
    if not _env("DATAOPS_URL") or not _env("DATAOPS_TOKEN"):
        print("dataops: DATAOPS_URL/DATAOPS_TOKEN not set; skipping", file=sys.stderr)
        return ANOMALY_EXIT_CODE if getattr(args, "gate", False) else (1 if strict else 0)
    handlers = {
        "event": command_event,
        "logs": command_logs,
        "report": command_report,
        "verify": command_verify,
    }
    try:
        return handlers[args.command](args)
    except (OSError, urllib.error.URLError, RuntimeError, KeyError, ValueError) as exc:
        print(f"dataops: {args.command} failed: {exc}", file=sys.stderr)
        return 1 if strict else 0


if __name__ == "__main__":
    sys.exit(main())
