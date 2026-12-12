import logging
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.engine import Engine
from sqlmodel import create_engine
from starlette.staticfiles import StaticFiles

from dataops_control_plane.api.routes.events import router as events_router
from dataops_control_plane.api.routes.incidents import router as incidents_router
from dataops_control_plane.api.routes.logs import router as logs_router
from dataops_control_plane.api.routes.recovery import router as recovery_router
from dataops_control_plane.api.routes.retrieval import router as retrieval_router
from dataops_control_plane.api.routes.runs import router as runs_router
from dataops_control_plane.api.routes.web_auth import router as web_auth_router
from dataops_control_plane.api.routes.web_members import router as web_members_router
from dataops_control_plane.api.routes.web_onboarding import router as web_onboarding_router
from dataops_control_plane.api.routes.web_projects import router as web_projects_router
from dataops_control_plane.api.routes.web_tokens import router as web_tokens_router
from dataops_control_plane.api.routes.web_ui import router as web_ui_router
from dataops_control_plane.config import Settings
from dataops_control_plane.domain.migrations import upgrade_schema
from dataops_control_plane.services.ai_providers import (
    create_decision_client,
    create_embedding_provider,
    create_rca_client,
)
from dataops_control_plane.services.anomaly_detection import (
    AnomalyDetector,
    AnomalyModelUnavailable,
)
from dataops_control_plane.services.anomaly_models import AnomalyModelRegistry
from dataops_control_plane.services.elasticsearch_knowledge import ElasticsearchKnowledgeStore
from dataops_control_plane.services.elasticsearch_logs import ElasticsearchPipelineLogStore
from dataops_control_plane.services.evidence import EvidenceSource
from dataops_control_plane.services.github_evidence import GitHubCommitEvidenceSource
from dataops_control_plane.services.github_recovery import GitHubActionsRecoveryExecutor
from dataops_control_plane.services.incident_automation import AutomationContext, AutomationWorker
from dataops_control_plane.services.jenkins_recovery import JenkinsRecoveryExecutor
from dataops_control_plane.services.pipeline_logs import PipelineLogStore
from dataops_control_plane.services.rca_agent import RCAAgent
from dataops_control_plane.services.recovery_execution import (
    DisabledRecoveryExecutor,
    RecoveryExecutor,
    RecoveryExecutorRegistry,
)
from dataops_control_plane.services.recovery_policy import automation_policy
from dataops_control_plane.services.retrieval import HybridRetriever
from dataops_control_plane.services.webhook_recovery import WebhookRecoveryExecutor

logger = logging.getLogger(__name__)


class HealthResponse(BaseModel):
    status: str
    service: str


def build_recovery_executor(settings: Settings) -> RecoveryExecutor:
    """One executor per CI/CD provider; recovery is routed by the provider of the run."""
    executors: dict[str, RecoveryExecutor] = {}
    if (
        settings.github_recovery_token is not None
        and settings.github_recovery_token.get_secret_value()
    ):
        executors["github"] = GitHubActionsRecoveryExecutor.from_settings(settings)
    if settings.jenkins_url and settings.jenkins_api_token is not None:
        executors["jenkins"] = JenkinsRecoveryExecutor.from_settings(settings)
    webhook = (
        WebhookRecoveryExecutor.from_settings(settings) if settings.recovery_webhook_url else None
    )
    if not executors and webhook is None:
        return DisabledRecoveryExecutor()
    return RecoveryExecutorRegistry(executors, default=webhook)


def create_app(
    engine: Engine | None = None,
    log_store: PipelineLogStore | None = None,
    evidence_sources: Sequence[EvidenceSource] | None = None,
    hybrid_retriever: HybridRetriever | None = None,
    rca_agent: RCAAgent | None = None,
    recovery_executor: RecoveryExecutor | None = None,
    anomaly_detector: AnomalyDetector | None = None,
) -> FastAPI:
    settings = Settings()
    database_engine = engine or create_engine(settings.database_url, pool_pre_ping=True)
    pipeline_log_store = log_store or ElasticsearchPipelineLogStore.from_settings(settings)
    provider_evidence_sources = (
        list(evidence_sources)
        if evidence_sources is not None
        else [GitHubCommitEvidenceSource.from_settings(settings)]
    )
    knowledge_retriever = hybrid_retriever or HybridRetriever(
        ElasticsearchKnowledgeStore.from_settings(settings),
        create_embedding_provider(settings),
    )
    incident_rca_agent = rca_agent or RCAAgent(
        knowledge_retriever,
        create_rca_client(settings),
        prompt_version=settings.rca_prompt_version,
        context_max_chars=settings.rca_context_max_chars,
        decision_client=create_decision_client(settings),
    )
    if recovery_executor is not None:
        incident_recovery_executor = recovery_executor
    else:
        incident_recovery_executor = build_recovery_executor(settings)
    anomaly_models = AnomalyModelRegistry(default=anomaly_detector)
    if anomaly_detector is None and settings.anomaly_model_path:
        try:
            anomaly_models = AnomalyModelRegistry.load(settings.anomaly_model_path)
            logger.info("Anomaly models loaded: %s", ", ".join(anomaly_models.names) or "none")
        except (AnomalyModelUnavailable, OSError):
            logger.warning("Anomaly models not loaded from %s", settings.anomaly_model_path)
    automation_context = AutomationContext(
        log_store=pipeline_log_store,
        evidence_sources=provider_evidence_sources,
        retriever=knowledge_retriever,
        rca_agent=incident_rca_agent,
        recovery_executor=incident_recovery_executor,
        policy=automation_policy(settings),
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        upgrade_schema(database_engine)
        worker = None
        if settings.automation_worker_enabled:
            worker = AutomationWorker(
                database_engine,
                automation_context,
                poll_seconds=settings.automation_poll_seconds,
            )
            worker.start()
        app.state.automation_worker = worker
        try:
            yield
        finally:
            if worker is not None:
                worker.stop()
            close = getattr(pipeline_log_store, "close", None)
            if close is not None:
                close()
            for evidence_source in provider_evidence_sources:
                evidence_source.close()
            incident_rca_agent.close()
            incident_recovery_executor.close()
            knowledge_retriever.close()

    application = FastAPI(
        title="DataOps Control Plane",
        version="0.1.0",
        lifespan=lifespan,
    )
    application.state.engine = database_engine
    application.state.log_store = pipeline_log_store
    application.state.evidence_sources = provider_evidence_sources
    application.state.hybrid_retriever = knowledge_retriever
    application.state.rca_agent = incident_rca_agent
    application.state.recovery_executor = incident_recovery_executor
    application.state.settings = settings
    application.state.automation_context = automation_context
    application.state.automation_worker = None
    application.state.anomaly_models = anomaly_models

    @application.middleware("http")
    async def add_browser_security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; base-uri 'self'; frame-ancestors 'none'; "
            "form-action 'self'; object-src 'none'"
        )
        return response

    web_root = Path(__file__).resolve().parent / "web"
    application.mount("/static", StaticFiles(directory=web_root / "static"), name="static")

    @application.get("/agent/dataops-cli.py", tags=["agent"], response_class=FileResponse)
    def download_cli() -> FileResponse:
        """The CI client, so a pipeline can fetch the version matching this platform."""
        return FileResponse(
            Path(__file__).resolve().parent / "agent" / "dataops_cli.py",
            media_type="text/x-python; charset=utf-8",
            filename="dataops-cli.py",
        )

    @application.get("/health", tags=["system"])
    def health() -> HealthResponse:
        return HealthResponse(status="ok", service="dataops-control-plane")

    application.include_router(events_router)
    application.include_router(incidents_router)
    application.include_router(logs_router)
    application.include_router(recovery_router)
    application.include_router(retrieval_router)
    application.include_router(runs_router)
    application.include_router(web_auth_router)
    application.include_router(web_members_router)
    application.include_router(web_onboarding_router)
    application.include_router(web_projects_router)
    application.include_router(web_tokens_router)
    application.include_router(web_ui_router)
    return application


app = create_app()
