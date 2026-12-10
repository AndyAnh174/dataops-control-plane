"""Export the numeric profile of every healthy data-quality report as JSON lines.

Training data for the anomaly model (see benchmark/anomaly/colab_train_anomaly.ipynb).
Only runs that succeeded and never had an incident are exported, so the model learns from
normal batches. Reads DATAOPS_DATABASE_URL like the platform.

    python scripts/export_dq_profiles.py --project-ref AndyAnh174/BanThuoc-SEO > profiles.jsonl
"""

import argparse
import json
import os
import sys

from sqlmodel import Session, create_engine, select

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from dataops_control_plane.domain.models import Incident, PipelineReport, PipelineRun  # noqa: E402
from dataops_control_plane.services.anomaly_detection import features_from_report  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--project-ref", required=True)
    parser.add_argument("--database-url", default=os.environ.get("DATAOPS_DATABASE_URL"))
    args = parser.parse_args()
    if not args.database_url:
        parser.error("Set DATAOPS_DATABASE_URL or pass --database-url")
    engine = create_engine(args.database_url)
    with Session(engine) as session:
        incident_runs = set(session.exec(select(Incident.pipeline_run_id)).all())
        statement = (
            select(PipelineReport, PipelineRun)
            .join(PipelineRun, PipelineRun.id == PipelineReport.pipeline_run_id)
            .where(
                PipelineRun.project_ref == args.project_ref,
                PipelineRun.status == "SUCCESS",
                PipelineReport.report_type == "data-quality",
            )
            .order_by(PipelineReport.received_at)
        )
        exported = 0
        for report, run in session.exec(statement):
            if run.id in incident_runs or not report.payload.get("profile"):
                continue
            print(json.dumps(features_from_report(report.payload), sort_keys=True))
            exported += 1
    print(f"exported {exported} normal batches", file=sys.stderr)


if __name__ == "__main__":
    main()
