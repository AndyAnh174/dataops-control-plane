"""Versioned, idempotent schema upgrades.

`SQLModel.metadata.create_all` creates missing tables but never changes a table that
already exists. Each step below upgrades a database created by an earlier release and is
recorded in `schema_migrations`, so a step runs once per database. Steps must also be safe
on a fresh database, where `create_all` has already created the current schema.
"""

from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import Connection, Engine, inspect, text
from sqlmodel import Session, SQLModel, select

from dataops_control_plane.domain.models import PipelineRun, Project

Migration = tuple[str, Callable[[Connection], None]]


def _add_pipeline_run_project_id(connection: Connection) -> None:
    columns = {column["name"] for column in inspect(connection).get_columns("pipeline_runs")}
    if "project_id" not in columns:
        column_type = "UUID" if connection.dialect.name == "postgresql" else "CHAR(32)"
        connection.execute(
            text(
                f"ALTER TABLE pipeline_runs ADD COLUMN project_id {column_type} "
                "REFERENCES projects(id)"
            )
        )
        connection.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_pipeline_runs_project_id "
                "ON pipeline_runs (project_id)"
            )
        )
    # Attach existing runs only when exactly one project claims the repository; an
    # ambiguous run stays hidden rather than being handed to the wrong workspace.
    with Session(bind=connection) as session:
        orphan_runs = session.exec(select(PipelineRun).where(PipelineRun.project_id.is_(None)))
        for run in orphan_runs.all():
            candidates = session.exec(
                select(Project.id).where(
                    Project.provider == run.provider,
                    Project.project_ref == run.project_ref,
                )
            ).all()
            if len(candidates) == 1:
                run.project_id = candidates[0]
                session.add(run)
        session.flush()


MIGRATIONS: list[Migration] = [
    ("0001_pipeline_run_project_id", _add_pipeline_run_project_id),
]


def upgrade_schema(engine: Engine) -> list[str]:
    """Create missing tables, then apply pending upgrade steps. Returns applied versions."""
    SQLModel.metadata.create_all(engine)
    applied_now: list[str] = []
    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "version VARCHAR(128) PRIMARY KEY, applied_at VARCHAR(64) NOT NULL)"
            )
        )
        applied = {
            row[0] for row in connection.execute(text("SELECT version FROM schema_migrations"))
        }
        for version, step in MIGRATIONS:
            if version in applied:
                continue
            step(connection)
            connection.execute(
                text("INSERT INTO schema_migrations (version, applied_at) VALUES (:v, :t)"),
                {"v": version, "t": datetime.now(UTC).isoformat()},
            )
            applied_now.append(version)
    return applied_now
