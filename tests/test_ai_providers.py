import json
from importlib import import_module

import httpx
import pytest
from pydantic import ValidationError

from dataops_control_plane.api.schemas import RCAOutput
from dataops_control_plane.config import Settings
from dataops_control_plane.main import create_app
from dataops_control_plane.services.elasticsearch_knowledge import ElasticsearchKnowledgeStore
from dataops_control_plane.services.rca_agent import LLMResponseInvalid, LLMUnavailable
from dataops_control_plane.services.retrieval import EmbeddingUnavailable


def settings(**values) -> Settings:
    return Settings(_env_file=None, **values)


def factories():
    return import_module("dataops_control_plane.services.ai_providers")


@pytest.mark.parametrize("provider", ["openai", "openai_compatible", "voyage"])
def test_embedding_batch_preserves_input_order_and_configured_base_path(provider) -> None:
    """An API may return indexed vectors out of order; URL prefixes must survive."""
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": 1, "embedding": [0.3, 0.4]},
                    {"index": 0, "embedding": [0.1, 0.2]},
                ],
                "model": "custom-embedding",
                "usage": {"total_tokens": 4},
            },
        )

    config = settings(
        embedding_provider=provider,
        embedding_url="https://embedding.test/proxy/v1",
        embedding_model="custom-embedding",
        embedding_dimensions=2,
        embedding_api_key="embedding-test-secret",
    )
    embedder = factories().create_embedding_provider(
        config,
        transport=httpx.MockTransport(handler),
    )
    try:
        assert embedder.embed(["first", "second"], input_type="query") == [
            [0.1, 0.2],
            [0.3, 0.4],
        ]
        assert embedder.embed([]) == []
        assert len(requests) == 1
        request = requests[0]
        assert request.url.path == "/proxy/v1/embeddings"
        assert request.headers["Authorization"] == "Bearer embedding-test-secret"
        body = json.loads(request.content)
        assert body["model"] == "custom-embedding"
        assert body["input"] == ["first", "second"]
        if provider == "voyage":
            assert body["input_type"] == "query"
            assert body["output_dimension"] == 2
            assert body["truncation"] is False
        else:
            assert body["dimensions"] == 2
            assert body["encoding_format"] == "float"
    finally:
        embedder.close()


@pytest.mark.parametrize(
    "role,task",
    [
        ("document", "RETRIEVAL_DOCUMENT"),
        ("query", "RETRIEVAL_QUERY"),
    ],
)
def test_gemini_embedding_uses_retrieval_task_and_keeps_api_key_out_of_url(role, task) -> None:
    def handler(request):
        assert request.url.path == "/v1beta/models/gemini-embedding-001:batchEmbedContents"
        assert request.url.query == b""
        assert request.headers["x-goog-api-key"] == "gemini-test-secret"
        body = json.loads(request.content)
        assert body["requests"] == [
            {
                "model": "models/gemini-embedding-001",
                "content": {"parts": [{"text": "schema drift"}]},
                "taskType": task,
                "outputDimensionality": 2,
            }
        ]
        return httpx.Response(200, json={"embeddings": [{"values": [0.5, 0.6]}]})

    embedder = factories().create_embedding_provider(
        settings(
            embedding_provider="gemini",
            embedding_model="models/gemini-embedding-001",
            embedding_dimensions=2,
            embedding_api_key="gemini-test-secret",
        ),
        transport=httpx.MockTransport(handler),
    )
    try:
        assert embedder.embed(["schema drift"], input_type=role) == [[0.5, 0.6]]
    finally:
        embedder.close()


def test_gemini_embedding_2_uses_task_prompt_instead_of_unsupported_task_field() -> None:
    def handler(request):
        body = json.loads(request.content)["requests"][0]
        assert "taskType" not in body
        assert body["content"]["parts"][0]["text"].endswith("query: schema drift")
        return httpx.Response(200, json={"embeddings": [{"values": [0.5, 0.6]}]})

    embedder = factories().create_embedding_provider(
        settings(
            embedding_provider="gemini",
            embedding_model="gemini-embedding-2",
            embedding_dimensions=2,
            embedding_api_key="gemini-test-secret",
        ),
        transport=httpx.MockTransport(handler),
    )
    try:
        assert embedder.embed(["schema drift"], input_type="query") == [[0.5, 0.6]]
    finally:
        embedder.close()


@pytest.mark.parametrize(
    "data",
    [
        [{"index": 0, "embedding": [0.1]}],
        [{"index": 0, "embedding": [True, 0.2]}],
        [{"index": 0, "embedding": ["0.1", 0.2]}],
        [{"index": 0, "embedding": [0.1, 0.2]}, {"index": 0, "embedding": [0.3, 0.4]}],
        [{"index": 2, "embedding": [0.1, 0.2]}],
        [],
    ],
)
def test_embedding_provider_rejects_bad_dimensions_values_and_batch_indices(data) -> None:
    embedder = factories().create_embedding_provider(
        settings(
            embedding_provider="openai",
            embedding_dimensions=2,
            embedding_api_key="test-key",
        ),
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"data": data})),
    )
    try:
        with pytest.raises(EmbeddingUnavailable):
            embedder.embed(["document"])
    finally:
        embedder.close()


def test_fixed_dimension_embedding_models_can_omit_dimension_request_parameter() -> None:
    def handler(request):
        assert "dimensions" not in json.loads(request.content)
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.1, 0.2]}]})

    embedder = factories().create_embedding_provider(
        settings(
            embedding_provider="openai_compatible",
            embedding_url="https://local.test/v1",
            embedding_model="fixed-model",
            embedding_dimensions=2,
            embedding_request_dimensions=False,
        ),
        transport=httpx.MockTransport(handler),
    )
    try:
        assert embedder.embed(["document"]) == [[0.1, 0.2]]
    finally:
        embedder.close()


@pytest.mark.parametrize(
    "provider,path",
    [
        ("openai", "/v1/chat/completions"),
        ("openai_compatible", "/v1/chat/completions"),
        ("gemini", "/v1beta/models/custom-llm:generateContent"),
        ("anthropic", "/v1/messages"),
    ],
)
def test_llm_providers_return_rca_payload_metrics_and_strict_transport_schema(
    provider, path
) -> None:
    wire_output = {
        "incident_type": "MISSING_VALUES",
        "root_cause": "Null values exceed the limit",
        "confidence": 0.9,
        "evidence": [{"citation_id": "EVD-TEST-001", "claim": "The null check failed"}],
        "knowledge_document_ids": [],
        "missing_information": [],
        "recommended_action": {
            "type": "QUARANTINE",
            "rationale": "Isolate invalid rows",
            "parameters": '{"partition":"2026-10-02","dry_run":true}',
            "requires_human_approval": True,
        },
    }

    def handler(request):
        assert request.url.path == path
        body = json.loads(request.content)
        if provider in {"openai", "openai_compatible"}:
            assert request.headers["authorization"] == "Bearer llm-test-secret"
            assert body["model"] == "custom-llm"
            assert body["max_completion_tokens"] == 1500
            assert "temperature" not in body
            schema = body["response_format"]["json_schema"]["schema"]
            reply = {
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(wire_output),
                            "refusal": None,
                        },
                    }
                ],
                "usage": {"prompt_tokens": 12, "completion_tokens": 7},
            }
        elif provider == "gemini":
            assert request.headers["x-goog-api-key"] == "llm-test-secret"
            schema = body["generationConfig"]["responseJsonSchema"]
            reply = {
                "candidates": [
                    {
                        "finishReason": "STOP",
                        "content": {
                            "parts": [
                                {"text": "private thinking", "thought": True},
                                {"text": json.dumps(wire_output)},
                            ]
                        },
                    }
                ],
                "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 7},
            }
        else:
            assert request.headers["x-api-key"] == "llm-test-secret"
            assert request.headers["anthropic-version"] == "2023-06-01"
            schema = body["output_config"]["format"]["schema"]
            reply = {
                "stop_reason": "end_turn",
                "content": [{"type": "text", "text": json.dumps(wire_output)}],
                "usage": {"input_tokens": 12, "output_tokens": 7},
            }
        assert schema["additionalProperties"] is False
        assert set(schema["required"]) == set(schema["properties"])
        assert (
            schema["$defs"]["RCARecommendedAction"]["properties"]["parameters"]["type"] == "string"
        )
        assert "JsonValue" not in schema["$defs"]
        return httpx.Response(200, json=reply)

    kwargs = {"llm_url": "https://llm.test/v1"} if provider == "openai_compatible" else {}
    llm = factories().create_rca_client(
        settings(
            llm_provider=provider,
            llm_model="custom-llm",
            llm_api_key="llm-test-secret",
            llm_max_output_tokens=1500,
            **kwargs,
        ),
        transport=httpx.MockTransport(handler),
    )
    original = RCAOutput.model_json_schema()
    snapshot = json.dumps(original, sort_keys=True)
    try:
        result = llm.generate(system_prompt="policy", user_prompt="evidence", schema=original)
        output = RCAOutput.model_validate(result.payload)
        assert output.recommended_action.parameters == {"partition": "2026-10-02", "dry_run": True}
        assert result.prompt_tokens == 12
        assert result.completion_tokens == 7
        assert result.duration_ms >= 0
        assert llm.model_name == f"{provider}/custom-llm"
        assert json.dumps(original, sort_keys=True) == snapshot
    finally:
        llm.close()


@pytest.mark.parametrize(
    "reply",
    [
        {
            "choices": [
                {"finish_reason": "length", "message": {"content": '{"root_cause":"partial"}'}}
            ]
        },
        {
            "choices": [
                {"finish_reason": "stop", "message": {"refusal": "blocked", "content": None}}
            ]
        },
        {"choices": [{"finish_reason": "stop", "message": {"content": "not JSON"}}]},
        {"choices": []},
        {"choices": [{"finish_reason": "stop", "message": {"content": "[]"}}]},
    ],
)
def test_llm_provider_rejects_incomplete_refused_and_invalid_output(reply) -> None:
    llm = factories().create_rca_client(
        settings(llm_provider="openai", llm_api_key="test-key"),
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=reply)),
    )
    try:
        with pytest.raises(LLMResponseInvalid):
            llm.generate(
                system_prompt="policy", user_prompt="incident", schema=RCAOutput.model_json_schema()
            )
    finally:
        llm.close()


def test_compatible_llm_can_use_json_object_mode_and_optional_authentication() -> None:
    def handler(request):
        assert "Authorization" not in request.headers
        body = json.loads(request.content)
        assert body["response_format"] == {"type": "json_object"}
        assert "max_tokens" in body and "max_completion_tokens" not in body
        assert "JSON" in body["messages"][0]["content"]
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": '{"root_cause":"schema drift"}',
                        },
                    }
                ]
            },
        )

    llm = factories().create_rca_client(
        settings(
            llm_provider="openai_compatible",
            llm_url="https://local.test/v1",
            llm_model="local-model",
            llm_response_format="json_object",
            llm_token_limit_parameter="max_tokens",
        ),
        transport=httpx.MockTransport(handler),
    )
    try:
        assert llm.generate(
            system_prompt="policy", user_prompt="incident", schema={"type": "object"}
        ).payload == {
            "root_cause": "schema drift",
        }
    finally:
        llm.close()


@pytest.mark.parametrize("kind", ["embedding", "llm"])
def test_provider_error_body_does_not_expose_keys_or_upstream_details(kind) -> None:
    config = settings(**{f"{kind}_provider": "openai", f"{kind}_api_key": "private-test-key"})
    transport = httpx.MockTransport(
        lambda _: httpx.Response(429, json={"error": "private-test-key /private"})
    )
    provider = (
        factories().create_embedding_provider
        if kind == "embedding"
        else factories().create_rca_client
    )(
        config,
        transport=transport,
    )
    try:
        with pytest.raises(
            EmbeddingUnavailable if kind == "embedding" else LLMUnavailable
        ) as error:
            if kind == "embedding":
                provider.embed(["document"])
            else:
                provider.generate(
                    system_prompt="policy", user_prompt="incident", schema={"type": "object"}
                )
        assert "private-test-key" not in str(error.value)
        assert "/private" not in str(error.value)
        assert "private-test-key" not in repr(config)
    finally:
        provider.close()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"embedding_provider": "unsupported"},
        {"llm_provider": "voyage"},
        {"embedding_provider": "openai"},
        {"llm_provider": "gemini"},
        {"llm_provider": "openai_compatible", "llm_model": "local"},
        {"embedding_dimensions": 0},
        {"llm_max_output_tokens": 0},
    ],
)
def test_invalid_provider_configuration_fails_before_any_network_request(kwargs) -> None:
    with pytest.raises(ValidationError):
        settings(**kwargs)


def test_create_app_selects_cloud_embedding_and_llm_independently(monkeypatch) -> None:
    monkeypatch.setenv("DATAOPS_EMBEDDING_PROVIDER", "voyage")
    monkeypatch.setenv("DATAOPS_EMBEDDING_API_KEY", "embedding-key")
    monkeypatch.setenv("DATAOPS_LLM_PROVIDER", "gemini")
    monkeypatch.setenv("DATAOPS_LLM_API_KEY", "llm-key")
    app = create_app()
    try:
        assert app.state.hybrid_retriever.embedding_model.startswith("voyage/")
        assert app.state.rca_agent._llm_client.model_name.startswith("gemini/")
    finally:
        app.state.log_store.close()
        for source in app.state.evidence_sources:
            source.close()
        app.state.hybrid_retriever.close()
        app.state.rca_agent.close()
        app.state.recovery_executor.close()


def test_embedding_spaces_are_isolated_even_when_vector_dimensions_match() -> None:
    default = ElasticsearchKnowledgeStore.from_settings(settings())
    openai = ElasticsearchKnowledgeStore.from_settings(
        settings(
            embedding_provider="openai",
            embedding_api_key="test-key",
        )
    )
    voyage = ElasticsearchKnowledgeStore.from_settings(
        settings(
            embedding_provider="voyage",
            embedding_api_key="test-key",
        )
    )
    try:
        assert default._index_name == "knowledge-dataops-v1"
        assert len({default._alias_name, openai._alias_name, voyage._alias_name}) == 3
        assert len({default._index_name, openai._index_name, voyage._index_name}) == 3
    finally:
        default.close()
        openai.close()
        voyage.close()


@pytest.mark.parametrize(
    "provider,reply",
    [
        ("openai", {"choices": [None]}),
        ("openai", {"choices": [{"finish_reason": "stop", "message": None}]}),
        ("gemini", {"candidates": [{"finishReason": "MAX_TOKENS"}]}),
        ("gemini", {"candidates": [{"finishReason": "STOP", "content": None}]}),
        ("anthropic", {"stop_reason": "refusal", "content": []}),
        ("anthropic", {"stop_reason": "end_turn", "content": [None]}),
    ],
)
def test_malformed_and_refused_provider_envelopes_are_invalid_output(provider, reply) -> None:
    llm = factories().create_rca_client(
        settings(llm_provider=provider, llm_api_key="test-key"),
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=reply)),
    )
    try:
        with pytest.raises(LLMResponseInvalid):
            llm.generate(system_prompt="policy", user_prompt="incident", schema={"type": "object"})
    finally:
        llm.close()


def test_container_ollama_base_url_does_not_override_cloud_provider_defaults() -> None:
    local = settings(ollama_url="http://host.docker.internal:11434")
    cloud = settings(
        ollama_url="http://host.docker.internal:11434",
        llm_provider="openai",
        llm_api_key="test-key",
    )
    assert local.embedding_url == "http://host.docker.internal:11434"
    assert local.llm_url == "http://host.docker.internal:11434"
    assert cloud.llm_url == "https://api.openai.com/v1"


def test_existing_ollama_configuration_and_output_token_limit_are_preserved() -> None:
    def handler(request):
        assert request.url.path == "/api/chat"
        body = json.loads(request.content)
        assert body["model"] == "qwen3.5:4b"
        assert body["options"]["num_predict"] == 2000
        return httpx.Response(200, json={"message": {"content": '{"root_cause":"schema drift"}'}})

    llm = factories().create_rca_client(
        settings(llm_model="qwen3.5:4b", llm_max_output_tokens=2000),
        transport=httpx.MockTransport(handler),
    )
    try:
        assert llm.model_name == "qwen3.5:4b"
        assert llm.generate(
            system_prompt="policy", user_prompt="incident", schema={"type": "object"}
        ).payload == {
            "root_cause": "schema drift",
        }
    finally:
        llm.close()


def test_deepseek_is_called_in_json_mode_with_its_token_field() -> None:
    """Catches DeepSeek requests using JSON Schema or a token field its chat API rejects."""

    def handler(request):
        assert str(request.url) == "https://api.deepseek.com/chat/completions"
        assert request.headers["Authorization"] == "Bearer deepseek-key"
        body = json.loads(request.content)
        assert body["model"] == "deepseek-chat"
        assert body["response_format"] == {"type": "json_object"}
        assert "max_tokens" in body and "max_completion_tokens" not in body
        message = {"role": "assistant", "content": '{"root_cause": "column renamed"}'}
        return httpx.Response(
            200,
            json={
                "choices": [{"finish_reason": "stop", "message": message}],
                "usage": {"prompt_tokens": 3, "completion_tokens": 2},
            },
        )

    # Compose files always pass the generic JSON Schema default; DeepSeek must ignore it.
    configured = settings(
        llm_provider="deepseek", llm_api_key="deepseek-key", llm_response_format="json_schema"
    )
    client = factories().create_rca_client(configured, transport=httpx.MockTransport(handler))
    try:
        result = client.generate(system_prompt="s", user_prompt="u", schema={"type": "object"})
    finally:
        client.close()
    assert result.payload == {"root_cause": "column renamed"}
    with pytest.raises(ValidationError):
        settings(llm_provider="deepseek")


def test_provider_settings_of_the_first_design_still_configure_the_provider() -> None:
    """Catches installs configured with DATAOPS_DEEPSEEK_* / DATAOPS_GEMINI_* losing their AI."""
    deepseek = settings(
        llm_provider="deepseek",
        llm_url="http://ollama:11434",  # generic Ollama defaults of the VPS compose file
        llm_model="qwen3.5:4b",
        deepseek_api_key="ds-key",
        deepseek_base_url="https://api.deepseek.com",
        deepseek_llm_model="deepseek-reasoner",
    )
    gemini = settings(
        llm_provider="gemini",
        embedding_provider="gemini",
        gemini_api_key="g-key",
        gemini_base_url="https://generativelanguage.googleapis.com",
        gemini_llm_model="gemini-3.5-flash",
        gemini_embedding_model="gemini-embedding-001",
        gemini_embedding_dimensions=768,
    )

    assert (deepseek.llm_url, deepseek.llm_model) == (
        "https://api.deepseek.com",
        "deepseek-reasoner",
    )
    assert deepseek.llm_api_key.get_secret_value() == "ds-key"
    assert gemini.llm_url == "https://generativelanguage.googleapis.com/v1beta"
    assert gemini.embedding_url == gemini.llm_url
    assert (gemini.llm_model, gemini.embedding_model) == (
        "gemini-3.5-flash",
        "gemini-embedding-001",
    )
    assert gemini.embedding_dimensions == 768
    assert gemini.embedding_api_key.get_secret_value() == "g-key"
