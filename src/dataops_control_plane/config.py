import hashlib
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

EMBEDDING_DEFAULTS = {
    "ollama": ("http://localhost:11434", "bge-m3:567m"),
    "openai": ("https://api.openai.com/v1", "text-embedding-3-small"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta", "gemini-embedding-001"),
    "voyage": ("https://api.voyageai.com/v1", "voyage-4-lite"),
}
LLM_DEFAULTS = {
    "ollama": ("http://localhost:11434", "gemma4:e2b"),
    "openai": ("https://api.openai.com/v1", "gpt-4.1-mini"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta", "gemini-3.8-flash"),
    "anthropic": ("https://api.anthropic.com/v1", "claude-sonnet-4-5"),
    # OpenAI-compatible chat API; JSON mode only (see configure_ai_providers).
    "deepseek": ("https://api.deepseek.com", "deepseek-chat"),
}
# Provider-specific names of the first multi-provider design (DATAOPS_DEEPSEEK_*,
# DATAOPS_GEMINI_*). When set they configure that provider and take precedence over the
# generic DATAOPS_LLM_* / DATAOPS_EMBEDDING_* values: (url, model, api key) settings.
LEGACY_PROVIDER_SETTINGS = {
    ("llm", "deepseek"): ("deepseek_base_url", "deepseek_llm_model", "deepseek_api_key"),
    ("llm", "gemini"): ("gemini_base_url", "gemini_llm_model", "gemini_api_key"),
    ("embedding", "gemini"): ("gemini_base_url", "gemini_embedding_model", "gemini_api_key"),
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DATAOPS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    database_url: str = "sqlite:///./dataops.db"
    public_url: str | None = None
    web_session_cookie_name: str = "dataops_session"
    web_session_ttl_hours: int = 12
    web_session_cookie_secure: bool = True
    agent_token: SecretStr | None = None
    elasticsearch_url: str = "http://localhost:9201"
    elasticsearch_api_key: SecretStr | None = None
    elasticsearch_username: str | None = None
    elasticsearch_password: SecretStr | None = None
    elasticsearch_ca_certs: str | None = None
    elasticsearch_verify_certs: bool = True
    elasticsearch_log_retention: str = "30d"
    ollama_url: str = "http://localhost:11434"
    embedding_provider: Literal[
        "ollama", "openai", "gemini", "voyage", "openai_compatible", "none"
    ] = "ollama"
    embedding_url: str = ""
    embedding_model: str = Field(default="", max_length=100)
    embedding_api_key: SecretStr | None = None
    embedding_dimensions: int = Field(default=1024, ge=1, le=4096)
    embedding_request_dimensions: bool = True
    embedding_timeout_seconds: float = Field(default=60.0, gt=0)
    llm_provider: Literal[
        "ollama", "openai", "gemini", "anthropic", "openai_compatible", "deepseek", "rules"
    ] = "ollama"
    llm_url: str = ""
    llm_model: str = Field(default="", max_length=100)
    llm_api_key: SecretStr | None = None
    llm_timeout_seconds: float = Field(default=300.0, gt=0)
    llm_context_tokens: int = 8_192
    llm_max_output_tokens: int = Field(default=1200, ge=1)
    llm_response_format: Literal["json_schema", "json_object"] = "json_schema"
    llm_token_limit_parameter: Literal["max_completion_tokens", "max_tokens"] = (
        "max_completion_tokens"
    )
    # OpenAI reasoning models (e.g. gpt-6-luna): "none" answers without hidden reasoning tokens.
    llm_reasoning_effort: Literal["", "none", "minimal", "low", "medium", "high"] = ""
    # Optional decision model: classifies the incident type with calibrated probabilities
    # (OpenAI /v1/decisions) before the LLM writes the RCA. The LLM still decides; the
    # probabilities are a cited hint, and an unavailable decision model never blocks RCA.
    decision_provider: Literal["none", "openai"] = "none"
    decision_url: str = ""
    decision_model: str = Field(default="", max_length=100)
    decision_api_key: SecretStr | None = None
    decision_timeout_seconds: float = Field(default=30.0, gt=0)
    # Legacy provider-specific settings, see LEGACY_PROVIDER_SETTINGS.
    deepseek_api_key: SecretStr | None = None
    deepseek_base_url: str = ""
    deepseek_llm_model: str = ""
    gemini_api_key: SecretStr | None = None
    gemini_base_url: str = ""
    gemini_llm_model: str = ""
    gemini_embedding_model: str = ""
    gemini_embedding_dimensions: int | None = Field(default=None, ge=1, le=4096)
    rca_prompt_version: str = "rca-v3"
    rca_context_max_chars: int = 16_000
    github_api_url: str = "https://api.github.com"
    github_token: SecretStr | None = None
    github_recovery_token: SecretStr | None = None
    github_recovery_workflow: str = "dataops-recovery.yml"
    github_recovery_timeout_seconds: float = 15.0
    jenkins_url: str = ""
    jenkins_user: str = ""
    jenkins_api_token: SecretStr | None = None
    jenkins_recovery_job: str = "dataops-recovery"
    jenkins_timeout_seconds: float = 15.0
    # Incident automation: a worker turns each new incident into evidence -> RCA -> policy
    # -> (automatic) recovery. Off by default so tests and ad-hoc runs stay deterministic.
    automation_worker_enabled: bool = False
    automation_poll_seconds: float = Field(default=5.0, gt=0)
    automation_start_delay_seconds: float = Field(default=20.0, ge=0)
    automation_max_attempts: int = Field(default=3, ge=1, le=10)
    # When false every mutating action needs human approval (policy tier 3 for all).
    automatic_recovery_enabled: bool = False
    automatic_retry_limit: int = Field(default=2, ge=0, le=5)
    # Data-quality anomaly model: one model directory, or a directory of per-project models
    # named <provider>__<owner>__<repo> plus an optional "default".
    anomaly_model_path: str = ""
    # Provider-neutral recovery: POST a signed JSON request to the CI (any provider without a
    # dedicated executor). The CI performs the action and calls the verification endpoint.
    recovery_webhook_url: str = ""
    recovery_webhook_secret: SecretStr | None = None
    recovery_webhook_timeout_seconds: float = 15.0

    @model_validator(mode="after")
    def ignore_blank_agent_token(self) -> "Settings":
        # An empty instance token would match a request that sends no token at all.
        if self.agent_token is not None and not self.agent_token.get_secret_value().strip():
            self.agent_token = None
        return self

    @model_validator(mode="after")
    def configure_ai_providers(self) -> "Settings":
        self._apply_legacy_provider_settings()
        if self.llm_provider == "deepseek":
            # DeepSeek's chat API offers JSON mode, not JSON Schema, and the classic limit field.
            self.llm_response_format = "json_object"
            self.llm_token_limit_parameter = "max_tokens"
        self._configure_decision_model()
        for kind, defaults in (("embedding", EMBEDDING_DEFAULTS), ("llm", LLM_DEFAULTS)):
            provider = getattr(self, f"{kind}_provider")
            if provider in {"none", "rules"}:  # offline: no endpoint to validate
                continue
            url, model = defaults.get(provider, ("", ""))
            if provider == "ollama":
                url = self.ollama_url
            configured_url = (getattr(self, f"{kind}_url") or url).strip().rstrip("/")
            configured_model = (getattr(self, f"{kind}_model") or model).strip()
            if not configured_url or not configured_model:
                raise ValueError(
                    f"DATAOPS_{kind.upper()}_URL and MODEL are required for {provider}"
                )
            parsed_url = urlsplit(configured_url)
            if (
                parsed_url.scheme not in {"http", "https"}
                or not parsed_url.hostname
                or parsed_url.username is not None
                or parsed_url.password is not None
                or parsed_url.query
                or parsed_url.fragment
            ):
                raise ValueError(
                    f"DATAOPS_{kind.upper()}_URL must be an HTTP(S) base URL without credentials"
                )
            api_key = getattr(self, f"{kind}_api_key")
            if provider not in {"ollama", "openai_compatible"} and (
                api_key is None or not api_key.get_secret_value().strip()
            ):
                raise ValueError(f"DATAOPS_{kind.upper()}_API_KEY is required for {provider}")
            setattr(self, f"{kind}_url", configured_url)
            setattr(self, f"{kind}_model", configured_model)
        return self

    def _configure_decision_model(self) -> None:
        if self.decision_provider == "none":
            return
        self.decision_url = (self.decision_url or "https://api.openai.com/v1").strip().rstrip("/")
        self.decision_model = (self.decision_model or "gpt-6-luna").strip()
        parsed = urlsplit(self.decision_url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("DATAOPS_DECISION_URL must be an HTTP(S) base URL without credentials")
        key = self.decision_api_key
        if (key is None or not key.get_secret_value().strip()) and self.llm_provider == "openai":
            key = self.llm_api_key  # same OpenAI account for both roles
        if key is None or not key.get_secret_value().strip():
            raise ValueError("DATAOPS_DECISION_API_KEY is required for the decision model")
        self.decision_api_key = key

    def _apply_legacy_provider_settings(self) -> None:
        for (kind, provider), fields in LEGACY_PROVIDER_SETTINGS.items():
            if getattr(self, f"{kind}_provider") != provider:
                continue
            url_field, model_field, key_field = fields
            url = getattr(self, url_field).strip()
            if url and provider == "gemini" and not urlsplit(url).path.strip("/"):
                url = url.rstrip("/") + "/v1beta"  # the old setting held the host only
            model = getattr(self, model_field).strip()
            key = getattr(self, key_field)
            if url:
                setattr(self, f"{kind}_url", url)
            if model:
                setattr(self, f"{kind}_model", model)
            if key is not None and key.get_secret_value().strip():
                setattr(self, f"{kind}_api_key", key)
        if self.embedding_provider == "gemini" and self.gemini_embedding_dimensions:
            self.embedding_dimensions = self.gemini_embedding_dimensions

    @property
    def embedding_index_suffix(self) -> str:
        # Retain the original BGE-M3 index for existing Ollama installations.
        if (
            self.embedding_provider == "ollama"
            and self.embedding_model == "bge-m3:567m"
            and self.embedding_dimensions == 1024
        ):
            return ""
        identity = (
            f"{self.embedding_provider}\0{self.embedding_url}\0"
            f"{self.embedding_model}\0{self.embedding_dimensions}"
        )
        return "-" + hashlib.sha256(identity.encode()).hexdigest()[:16]
