import httpx

from dataops_control_plane.config import Settings
from dataops_control_plane.services.decision_triage import OpenAIDecisionClient
from dataops_control_plane.services.http_embeddings import HTTPEmbeddingProvider
from dataops_control_plane.services.http_rca import HTTPRCAClient
from dataops_control_plane.services.ollama_embeddings import OllamaEmbeddingProvider
from dataops_control_plane.services.ollama_rca import OllamaRCAClient
from dataops_control_plane.services.rca_agent import RCAClient
from dataops_control_plane.services.retrieval import EmbeddingProvider
from dataops_control_plane.services.rules_rca import NoEmbeddingProvider, RuleBasedRCAClient


def _http_client(
    settings: Settings, kind: str, transport: httpx.BaseTransport | None
) -> httpx.Client:
    provider = getattr(settings, f"{kind}_provider")
    api_key = getattr(settings, f"{kind}_api_key")
    headers = {}
    if api_key is not None and api_key.get_secret_value():
        header = {"gemini": "x-goog-api-key", "anthropic": "x-api-key"}.get(
            provider, "Authorization"
        )
        value = api_key.get_secret_value()
        headers[header] = f"Bearer {value}" if header == "Authorization" else value
    if provider == "anthropic":
        headers["anthropic-version"] = "2023-06-01"
    return httpx.Client(
        base_url=getattr(settings, f"{kind}_url").rstrip("/") + "/",
        timeout=getattr(settings, f"{kind}_timeout_seconds"),
        headers=headers,
        transport=transport,
    )


def create_embedding_provider(
    settings: Settings,
    *,
    transport: httpx.BaseTransport | None = None,
) -> EmbeddingProvider:
    if settings.embedding_provider == "none":
        return NoEmbeddingProvider()
    client = _http_client(settings, "embedding", transport)
    if settings.embedding_provider == "ollama":
        return OllamaEmbeddingProvider(
            client,
            model_name=settings.embedding_model,
            dimensions=settings.embedding_dimensions,
        )
    return HTTPEmbeddingProvider(
        client,
        provider=settings.embedding_provider,
        model_name=settings.embedding_model,
        dimensions=settings.embedding_dimensions,
        request_dimensions=settings.embedding_request_dimensions,
    )


def create_rca_client(
    settings: Settings,
    *,
    transport: httpx.BaseTransport | None = None,
) -> RCAClient:
    if settings.llm_provider == "rules":
        return RuleBasedRCAClient()
    client = _http_client(settings, "llm", transport)
    if settings.llm_provider == "ollama":
        return OllamaRCAClient(
            client,
            model_name=settings.llm_model,
            context_tokens=settings.llm_context_tokens,
            max_output_tokens=settings.llm_max_output_tokens,
        )
    return HTTPRCAClient(
        client,
        provider=settings.llm_provider,
        model_name=settings.llm_model,
        max_output_tokens=settings.llm_max_output_tokens,
        response_format=settings.llm_response_format,
        token_limit_parameter=settings.llm_token_limit_parameter,
        reasoning_effort=settings.llm_reasoning_effort,
    )


def create_decision_client(
    settings: Settings,
    *,
    transport: httpx.BaseTransport | None = None,
) -> OpenAIDecisionClient | None:
    if settings.decision_provider == "none":
        return None
    api_key = settings.decision_api_key.get_secret_value() if settings.decision_api_key else ""
    return OpenAIDecisionClient(
        httpx.Client(
            base_url=settings.decision_url.rstrip("/") + "/",
            timeout=settings.decision_timeout_seconds,
            headers={"Authorization": f"Bearer {api_key}"},
            transport=transport,
        ),
        model_name=settings.decision_model,
    )
