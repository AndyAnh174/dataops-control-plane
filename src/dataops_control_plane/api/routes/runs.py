from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Path, Request, status

from dataops_control_plane.api.dependencies import (
    AgentPrincipalDep,
    SessionDep,
    WebReadUserDep,
    require_agent_run_access,
)
from dataops_control_plane.api.schemas import (
    AnomalyVerdict,
    DataQualityReportCreate,
    DataQualityReportReceipt,
    PipelineRunRead,
)
from dataops_control_plane.domain.models import PipelineRun
from dataops_control_plane.services.anomaly_scoring import score_data_quality_report
from dataops_control_plane.services.data_quality_reports import (
    DataQualityReportTooLarge,
    ingest_data_quality_report,
)
from dataops_control_plane.services.web_projects import ProjectNotFound, require_pipeline_run_access

router = APIRouter(prefix="/api/v1/runs", tags=["runs"])


@router.get("/{run_id}")
def get_pipeline_run(
    run_id: Annotated[UUID, Path(description="Internal pipeline run ID")],
    user: WebReadUserDep,
    session: SessionDep,
) -> PipelineRunRead:
    run = session.get(PipelineRun, run_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pipeline run not found")
    if user is not None:
        try:
            require_pipeline_run_access(session, run=run, user_id=user.id)
        except ProjectNotFound as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return PipelineRunRead.model_validate(run)


@router.post(
    "/{run_id}/reports/data-quality",
    status_code=status.HTTP_202_ACCEPTED,
)
def post_data_quality_report(
    run_id: Annotated[UUID, Path(description="Internal pipeline run ID")],
    report: DataQualityReportCreate,
    principal: AgentPrincipalDep,
    session: SessionDep,
    request: Request,
) -> DataQualityReportReceipt:
    run = session.get(PipelineRun, run_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pipeline run not found")
    require_agent_run_access(principal, run, scope="reports:write")
    try:
        result = ingest_data_quality_report(session, run, report)
    except DataQualityReportTooLarge as exc:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=str(exc),
        ) from exc
    detector = request.app.state.anomaly_models.for_project(run.provider, run.project_ref)
    scored = None
    if detector is not None and not result.duplicate:
        settings = request.app.state.settings
        scored = score_data_quality_report(
            session,
            run,
            result.report,
            detector,
            automation_delay_seconds=settings.automation_start_delay_seconds,
            automation_max_attempts=settings.automation_max_attempts,
        )
    return DataQualityReportReceipt(
        report_id=result.report.id,
        run_id=run.id,
        checksum=result.report.checksum,
        duplicate=result.duplicate,
        anomaly=AnomalyVerdict(
            is_anomaly=scored.payload["is_anomaly"],
            score=scored.payload["score"],
            max_robust_z=scored.payload.get("max_robust_z"),
            triggered_by=scored.payload.get("triggered_by", []),
            model_version=scored.payload["model_version"],
        )
        if scored is not None
        else None,
    )
