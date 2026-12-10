from fastapi import APIRouter, HTTPException, status
from sqlmodel import Session, select

from dataops_control_plane.api.dependencies import (
    AgentPrincipal,
    HybridRetrieverDep,
    OperatorPrincipalDep,
    SessionDep,
)
from dataops_control_plane.api.schemas import (
    HybridSearchFusionRead,
    HybridSearchItemRead,
    HybridSearchRequest,
    HybridSearchResponse,
    KnowledgeDocumentCreate,
    KnowledgeDocumentReceipt,
)
from dataops_control_plane.domain.models import Project
from dataops_control_plane.services.retrieval import (
    EmbeddingUnavailable,
    HybridSearchItem,
    KnowledgeFilter,
    KnowledgeIndexResult,
    KnowledgeStoreUnavailable,
)
from dataops_control_plane.services.web_projects import (
    ProjectNotFound,
    WorkspacePermissionDenied,
    require_project_access,
)

router = APIRouter(
    prefix="/api/v1/retrieval",
    tags=["retrieval"],
)


@router.post(
    "/documents",
    status_code=status.HTTP_202_ACCEPTED,
)
def index_knowledge_document(
    request: KnowledgeDocumentCreate,
    principal: OperatorPrincipalDep,
    session: SessionDep,
    retriever: HybridRetrieverDep,
) -> KnowledgeDocumentReceipt:
    _require_knowledge_scope(
        session,
        principal,
        provider=request.provider,
        project_ref=request.project_ref,
        allowed_roles={"OWNER", "OPERATOR"},
    )
    try:
        result = retriever.index_document(
            document_type=request.document_type,
            title=request.title,
            content=request.content,
            source_uri=request.source_uri,
            project_ref=request.project_ref,
            provider=request.provider,
            incident_type=request.incident_type,
            environment=request.environment,
            version=request.version,
            metadata=request.metadata,
        )
    except (EmbeddingUnavailable, KnowledgeStoreUnavailable) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    return _index_receipt(result)


@router.post("/search")
def search_knowledge(
    request: HybridSearchRequest,
    principal: OperatorPrincipalDep,
    session: SessionDep,
    retriever: HybridRetrieverDep,
) -> HybridSearchResponse:
    _require_knowledge_scope(
        session,
        principal,
        provider=request.filters.provider,
        project_ref=request.filters.project_ref,
        allowed_roles=None,
    )
    filters = KnowledgeFilter(
        project_ref=request.filters.project_ref,
        document_types=tuple(request.filters.document_types),
        provider=request.filters.provider,
        incident_type=request.filters.incident_type,
        environment=request.filters.environment,
        created_after=request.filters.created_after,
    )
    try:
        result = retriever.search(request.query, top_k=request.top_k, filters=filters)
    except (EmbeddingUnavailable, KnowledgeStoreUnavailable) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    return HybridSearchResponse(
        query=result.query,
        embedding_model=retriever.embedding_model,
        fusion=HybridSearchFusionRead(
            rank_constant=retriever.rank_constant,
            candidate_limit=result.candidate_limit,
        ),
        redaction_count=result.redaction_count,
        items=[_search_item(item) for item in result.items],
    )


def _require_knowledge_scope(
    session: Session,
    principal: AgentPrincipal,
    *,
    provider: str | None,
    project_ref: str | None,
    allowed_roles: set[str] | None,
) -> None:
    """Web users read and write knowledge only inside a project they belong to.

    Instance-level operator tokens keep access to shared runbooks; a browser session must
    name its project, so it can neither read another workspace's incidents nor inject
    content into their RAG context.
    """
    if principal.authentication_type != "web-session" or principal.user_id is None:
        return
    if project_ref is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="project_ref is required for workspace users",
        )
    statement = select(Project).where(Project.project_ref == project_ref)
    if provider is not None:
        statement = statement.where(Project.provider == provider)
    for project in session.exec(statement).all():
        try:
            require_project_access(
                session,
                project_id=project.id,
                user_id=principal.user_id,
                allowed_roles=allowed_roles,
            )
        except (ProjectNotFound, WorkspacePermissionDenied):
            continue
        return
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")


def _index_receipt(result: KnowledgeIndexResult) -> KnowledgeDocumentReceipt:
    return KnowledgeDocumentReceipt(
        document_id=result.document.document_id,
        document_type=result.document.document_type,
        checksum=result.document.checksum,
        result=result.result,
        embedding_model=result.document.embedding_model,
        redaction_count=result.redaction_count,
    )


def _search_item(item: HybridSearchItem) -> HybridSearchItemRead:
    document = item.document
    return HybridSearchItemRead(
        document_id=document.document_id,
        document_type=document.document_type,
        title=document.title,
        content=document.content,
        source_uri=document.source_uri,
        project_ref=document.project_ref,
        provider=document.provider,
        incident_id=document.incident_id,
        incident_type=document.incident_type,
        environment=document.environment,
        version=document.version,
        metadata=document.metadata,
        rrf_score=item.rrf_score,
        matched_by=list(item.matched_by),
        keyword_rank=item.keyword_rank,
        keyword_score=item.keyword_score,
        vector_rank=item.vector_rank,
        vector_score=item.vector_score,
    )
