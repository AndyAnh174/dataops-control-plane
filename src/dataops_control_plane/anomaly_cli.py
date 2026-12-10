"""Train a project's anomaly model from the data-quality reports the platform already stored.

Only reports of runs that succeeded and never had an incident are used, so the model learns
what normal batches of that project look like. Reads DATAOPS_DATABASE_URL like the platform,
so it runs inside the platform container of a compose install:

    docker compose -f compose.release.yaml run --rm --user root -v ./models:/out platform \\
        python -m dataops_control_plane.anomaly_cli train \\
        --provider jenkins --project-ref acme/shop --out /out
    docker compose -f compose.release.yaml restart platform

`train` writes /out/<provider>__<owner>__<repo>/, the directory name the platform looks up
for that project. `export` prints the same profiles as JSON lines, for training elsewhere
(benchmark/anomaly/colab_train_anomaly.ipynb).
"""

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from sqlalchemy import func
from sqlalchemy.engine import Engine
from sqlmodel import Session, create_engine, select

from dataops_control_plane.domain.models import Incident, PipelineReport, PipelineRun
from dataops_control_plane.services.anomaly_detection import (
    AnomalyDetector,
    features_from_report,
)
from dataops_control_plane.services.anomaly_models import project_model_key

MIN_BATCHES = 30
# With enough history, thresholds are calibrated on the most recent quarter instead of on
# the batches the forest was fitted on.
HOLD_OUT_FROM = 60


def normal_profiles(engine: Engine, project_ref: str, provider: str | None = None) -> list:
    """Feature rows of the healthy data-quality reports of one project, oldest first."""
    with Session(engine) as session:
        incident_runs = set(session.exec(select(Incident.pipeline_run_id)).all())
        statement = (
            select(PipelineReport, PipelineRun)
            .join(PipelineRun, PipelineRun.id == PipelineReport.pipeline_run_id)
            .where(
                func.lower(PipelineRun.project_ref) == project_ref.lower(),
                PipelineRun.status == "SUCCESS",
                PipelineReport.report_type == "data-quality",
            )
            .order_by(PipelineReport.received_at)
        )
        if provider:
            statement = statement.where(PipelineRun.provider == provider)
        return [
            features_from_report(report.payload)
            for report, run in session.exec(statement)
            if run.id not in incident_runs and report.payload.get("profile")
        ]


def train_project_model(
    rows: Sequence[dict],
    *,
    provider: str,
    project_ref: str,
    out: Path,
    fpr_budget: float = 0.02,
) -> AnomalyDetector:
    if len(rows) < MIN_BATCHES:
        raise ValueError(
            f"{len(rows)} normal batches stored for {provider}:{project_ref}; "
            f"at least {MIN_BATCHES} are needed. Keep the pipeline reporting and retry later."
        )
    split = len(rows) * 3 // 4 if len(rows) >= HOLD_OUT_FROM else len(rows)
    detector = AnomalyDetector.train(
        rows[:split],
        calibration_rows=rows[split:] or None,
        fpr_budget=fpr_budget,
        notes=f"Trained on {len(rows)} normal batches of {provider}:{project_ref}.",
    )
    detector.save(out / project_model_key(provider, project_ref))
    return detector


def main(argv: list[str] | None = None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--database-url", default=os.environ.get("DATAOPS_DATABASE_URL"))
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    train = commands.add_parser("train", parents=[common], help="train and save the model")
    train.add_argument("--provider", required=True)
    train.add_argument("--project-ref", required=True)
    train.add_argument("--out", default=os.environ.get("DATAOPS_ANOMALY_MODEL_PATH") or "models")
    train.add_argument("--fpr-budget", type=float, default=0.02)
    export = commands.add_parser("export", parents=[common], help="print normal profiles")
    export.add_argument("--provider")
    export.add_argument("--project-ref", required=True)
    args = parser.parse_args(argv)
    if not args.database_url:
        parser.error("Set DATAOPS_DATABASE_URL or pass --database-url")

    rows = normal_profiles(create_engine(args.database_url), args.project_ref, args.provider)
    if args.command == "export":
        for row in rows:
            print(json.dumps(row, sort_keys=True))
        print(f"exported {len(rows)} normal batches", file=sys.stderr)
        return 0
    try:
        detector = train_project_model(
            rows,
            provider=args.provider,
            project_ref=args.project_ref,
            out=Path(args.out),
            fpr_budget=args.fpr_budget,
        )
    except ValueError as exc:
        print(f"anomaly model: {exc}", file=sys.stderr)
        return 1
    card = detector.card
    target = Path(args.out) / project_model_key(args.provider, args.project_ref)
    print(
        f"anomaly model {card.version}: {len(card.feature_names)} features, "
        f"{card.n_training_samples} training / {card.n_calibration_samples} calibration "
        f"batches -> {target}. Restart the platform to load it."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
