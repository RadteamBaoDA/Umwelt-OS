from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, model_validator

Capability = Literal["chat", "streaming", "embeddings", "structured", "tools", "reranking"]
ProviderKind = Literal[
    "openai", "openrouter", "groq", "gemini", "anthropic", "ollama", "lmstudio", "custom"
]
# "background" tags models for entity extraction, timeline, translation and graph work; vision/asr/tts are
# legacy tags still accepted when reading stored provider rows.
# image/video/speech/audio/transcription are OpenRouter output types stored for later features; they serve no role.
ModelType = Literal[
    "llm",
    "embedding",
    "reranker",
    "decision",
    "background",
    "vision",
    "asr",
    "tts",
    "image",
    "video",
    "speech",
    "audio",
    "transcription",
]
ModelRole = Literal["chat", "brief", "background", "embedding", "reranker", "vision"]
MODEL_ROLES: tuple[ModelRole, ...] = (
    "chat",
    "brief",
    "background",
    "embedding",
    "reranker",
    "vision",
)
ReasoningEffort = Literal["off", "low", "medium", "high"]
WebSearchProvider = Literal["none", "tavily", "brave", "searxng", "omniroute"]
LOCAL_PROVIDER_KINDS = frozenset({"ollama", "lmstudio"})
# Single source of truth for hosted vendors: the server fixes their endpoint, clients only supply a key.
HOSTED_PROVIDER_ENDPOINTS: dict[str, str] = {
    "openai": "https://api.openai.com/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "groq": "https://api.groq.com/openai/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    "anthropic": "https://api.anthropic.com/v1",
}
HOSTED_PROVIDER_KINDS = frozenset(HOSTED_PROVIDER_ENDPOINTS)
MAX_PROVIDERS = 8
DEFAULT_PROVIDER_ID = "default"
# Hosted clouds that choose their own output limit (Anthropic's required ``max_tokens`` is set internally by the
# gateway), so the owner never configures ``ModelMapping.max_output_tokens`` for them.
PROVIDER_KINDS_WITHOUT_MAX_TOKENS = frozenset({"anthropic", "openai", "groq"})
ProviderId = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,31}$")]


class RequestPolicy(BaseModel):
    """Immutable request policy bound to an explicitly admitted execution identity.

    Snapshot alone is not authorization: the client's mandatory before_send rechecks
    current account/session, workspace, configuration and resource policy each attempt.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")
    workspace_id: UUID
    actor_user_id: int = Field(gt=0)
    membership_revision: int = Field(gt=0)
    gateway_identity: str = Field(pattern=r"^[0-9a-f]{64}$")
    reasoning_allowed: bool = False
    embeddings_allowed: bool = False
    web_search_allowed: bool = False
    local_only: bool = False
    permitted_destinations: frozenset[str] = frozenset()
    reasoning_destinations: frozenset[str] = frozenset()
    embedding_destinations: frozenset[str] = frozenset()
    web_search_destinations: frozenset[str] = frozenset()
    configuration_revision: int = Field(ge=0)


class ModelMapping(BaseModel):
    """Validated configured model name, optional version, and known remote destination marker."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    model: str = Field(default="", max_length=200)
    version: str | None = Field(default=None, max_length=200)
    destination: Literal["unknown", "remote"] = "unknown"
    provider_id: ProviderId | None = None  # None resolves to the "default" provider
    dimensions: int | None = Field(
        default=None, ge=1, le=4096
    )  # embedding role only; set from the embeddings probe
    # Embedding role only. When set, every embeddings request (indexing and query-time) sends the OpenAI
    # ``dimensions`` param so a model whose native size exceeds the pgvector index limit returns this size.
    requested_dimensions: int | None = Field(default=None, ge=1, le=4096)
    # Chat role only. "off" sends nothing (providers that reject unknown params keep working); otherwise the
    # gateway adds ``reasoning_effort`` to streamed chat requests so request-gated models emit reasoning.
    reasoning_effort: ReasoningEffort = "off"
    # LLM roles only, for providers outside PROVIDER_KINDS_WITHOUT_MAX_TOKENS. None sends no ``max_tokens`` (the
    # provider default applies). The settings save path forces None for hosted kinds; the gateway re-checks.
    max_output_tokens: int | None = Field(default=None, ge=1, le=1_000_000)

    def embed_body_extra(self) -> dict[str, int]:
        """Extra OpenAI embeddings body keys: ``dimensions`` when requested, else empty (pure)."""
        if self.requested_dimensions is None:
            return {}
        return {"dimensions": self.requested_dimensions}


class ModelDefaults(BaseModel):
    """Default model mapping per role; ``None`` leaves the role unconfigured.

    ``background`` falls back to ``brief`` then ``chat`` at resolution time when unset.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")
    chat: ModelMapping | None = None
    brief: ModelMapping | None = None
    background: ModelMapping | None = None
    embedding: ModelMapping | None = None
    reranker: ModelMapping | None = None
    vision: ModelMapping | None = None

    def resolve(self, role: str) -> ModelMapping | None:
        """Mapping that serves ``role``; an unset ``background`` falls back to ``brief`` then ``chat``.

        Unknown roles (e.g. the viz router label) resolve to ``None``.
        """
        if role not in MODEL_ROLES:
            return None
        mapping: ModelMapping | None = getattr(self, role)
        if mapping is None and role == "background":
            mapping = self.brief or self.chat
        return mapping


class PrivacySettings(BaseModel):
    """Owner-controlled remote capability flags and destination allowlists."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    allow_remote_reasoning: bool = False
    allow_remote_embeddings: bool = False
    allow_remote_web_search: bool = False
    allow_widget_remote_media: bool = (
        False  # owner opt-in: widget images/map tiles via the same-origin media proxy
    )
    reasoning_destinations: list[str] = Field(default_factory=list, max_length=8)
    embedding_destinations: list[str] = Field(default_factory=list, max_length=8)
    web_search_destinations: list[str] = Field(default_factory=list, max_length=8)


class ProviderModel(BaseModel):
    """One model id exposed by a provider, tagged with what it is for."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    id: str = Field(min_length=1, max_length=200)
    type: ModelType = "llm"
    # Chat (llm) models that also accept images may serve the `vision` role.
    vision: bool = False


class ProviderUpdate(BaseModel):
    """One provider in a full-replace provider list; the key is write-only."""

    model_config = ConfigDict(extra="forbid")
    id: ProviderId
    kind: ProviderKind
    label: str = Field(default="", max_length=80)
    base_url: AnyHttpUrl | None = None
    credential_action: Literal["unchanged", "replaced", "removed"] = "unchanged"
    api_key: str | None = Field(default=None, max_length=4096, repr=False)
    models: list[ProviderModel] = Field(default_factory=list, max_length=500)


class ProviderRead(BaseModel):
    """Safe provider projection: credential presence only, never the key."""

    id: str
    kind: ProviderKind
    label: str
    base_url: str | None = None
    destination_id: str | None = None
    credential_configured: bool = False
    local: bool = False
    policy_denied: bool = False
    models: list[ProviderModel] = Field(default_factory=list)


class ProviderConfig(BaseModel):
    """Resolved provider inside an execution snapshot; the plaintext key is excluded from repr/serialization."""

    model_config = ConfigDict(frozen=True)
    kind: ProviderKind
    label: str = ""
    base_url: str | None
    api_key: str = Field(default="", repr=False, exclude=True)
    destination_id: str | None
    credential_configured: bool = False
    local: bool = False
    policy_denied: bool = False
    models: tuple[ProviderModel, ...] = ()


class AISettingsUpdate(BaseModel):
    """Validated update payload with expected revision, provider credentials/actions, role defaults, privacy, and timeout bounds."""

    model_config = ConfigDict(extra="forbid")
    # None keeps the stored providers; a list replaces them all.
    providers: list[ProviderUpdate] | None = None
    web_search_provider: WebSearchProvider = "none"
    web_search_endpoint: AnyHttpUrl | None = None
    web_search_credential_action: Literal["unchanged", "replaced", "removed"] = "unchanged"
    web_search_api_key: str | None = Field(default=None, max_length=4096, repr=False)
    defaults: ModelDefaults = Field(default_factory=ModelDefaults)
    privacy: PrivacySettings = Field(default_factory=PrivacySettings)
    request_timeout_seconds: int = Field(default=20, ge=5, le=180)
    expected_revision: int = Field(ge=1)


class ConnectionDraft(BaseModel):
    """Temporary endpoint and credential input for a gateway probe."""

    model_config = ConfigDict(extra="forbid")
    base_url: AnyHttpUrl | None = (
        None  # ignored for hosted kinds; the server derives it from ``kind``
    )
    api_key: str = Field(default="", max_length=4096, repr=False)
    provider_id: ProviderId | None = None  # empty api_key falls back to this stored provider's key
    kind: ProviderKind | None = None  # lets an unsaved local provider (no key) be tried


class DraftProbeRequest(BaseModel):
    """Temporary endpoint/model/capability input for an unpersisted connection probe."""

    model_config = ConfigDict(extra="forbid")
    base_url: AnyHttpUrl | None = (
        None  # ignored for hosted kinds; the server derives it from ``kind``
    )
    api_key: str = Field(default="", max_length=4096, repr=False)
    model: str = Field(min_length=1, max_length=200)
    version: str | None = Field(default=None, max_length=200)
    capability: Capability
    role: ModelRole | None = None
    provider_id: ProviderId | None = None
    kind: ProviderKind | None = None
    # Embeddings only: the vector size the draft probe asks the provider for (verified, not trusted).
    requested_dimensions: int | None = Field(default=None, ge=1, le=4096)


class ConnectionCheck(BaseModel):
    """Connection probe result and discovered model identifiers."""

    connected: bool
    model_ids: list[str]


class WebSearchTarget(BaseModel):
    """A detached search destination with a write-only credential for one egress attempt."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    provider: WebSearchProvider
    endpoint: str | None
    api_key: str = Field(default="", repr=False, exclude=True)
    credential_configured: bool = False


class AIExecutionConfig(BaseModel):
    """Owner-scoped detached execution snapshot; plaintext secrets are excluded from repr/serialization.

    Workspace/actor/membership/access/config revisions and gateway identity bind cache and
    request policy. Frozen scalar configuration is preparation, never current authorization;
    use the fresh locked Settings check and caller's resource fence before each send/publish.
    """

    model_config = ConfigDict(frozen=True)

    @model_validator(mode="before")
    @classmethod
    def _default_model_identity(cls, data: Any) -> Any:
        """Fall back to ``gateway_identity`` when no separate ``model_identity``/``embedding_identity`` is supplied.

        Production (``resolve_ai_config``) always sets both. The fallback only serves hand-built configs and
        errs strict: evidence then invalidates on every config change, i.e. the pre-split behaviour.
        """
        if isinstance(data, dict) and "gateway_identity" in data:
            for key in ("model_identity", "embedding_identity"):
                if key not in data:
                    data = {**data, key: data["gateway_identity"]}
        return data

    workspace_id: UUID
    actor_user_id: int = Field(gt=0)
    membership_revision: int = Field(gt=0)
    access_configuration_revision: int = Field(gt=0)
    configuration_revision: int = Field(ge=1)
    gateway_identity: str = Field(pattern=r"^[0-9a-f]{64}$")
    model_identity: str = Field(pattern=r"^[0-9a-f]{64}$")
    # Fingerprint of only what changes embedding vectors; search generations are keyed on it.
    embedding_identity: str = Field(pattern=r"^[0-9a-f]{64}$")
    endpoint_destination_id: str | None
    endpoint_policy_denied: bool = False
    endpoint_allowed_cidrs: tuple[str, ...] = ()
    allow_public_providers: bool = False
    gateway_base_url: str | None
    gateway_api_key: str = Field(repr=False, exclude=True)
    gateway_kind: ProviderKind = (
        "custom"  # transport selector for ModelGateway (anthropic uses the native Messages API)
    )
    gateway_credential_configured: bool = False
    defaults: ModelDefaults
    privacy: PrivacySettings
    request_timeout_seconds: int
    web_search_provider: str
    web_search_endpoint: str | None
    web_search_api_key: str = Field(repr=False, exclude=True)
    web_search_credential_configured: bool = False
    web_search_fallbacks: tuple[WebSearchTarget, ...] = ()
    system_prompts: dict[str, str] = Field(default_factory=dict)
    providers: dict[str, ProviderConfig] = Field(default_factory=dict)


class CapabilityResult(BaseModel):
    """Capability evidence for exact workspace/actor/membership/model identity/model and expiry; no secrets."""

    workspace_id: UUID
    actor_user_id: int = Field(gt=0)
    membership_revision: int = Field(gt=0)
    role: str
    model: str
    version: str | None = None
    model_identity: str = Field(pattern=r"^[0-9a-f]{64}$")
    # Informational only: capability validity never compares it (web search/prompt/prefs saves bump it).
    configuration_revision: int = Field(ge=1)
    capability: Capability
    result: Literal["supported", "unsupported", "failed"]
    checked_at: str
    expires_at: str | None = None  # legacy; evidence no longer expires


class AISettingsRead(BaseModel):
    """Safe AI settings response exposing credential presence but not credential values."""

    configuration_revision: int
    endpoint_destination_id: str | None = None
    endpoint_policy_denied: bool = False
    providers: list[ProviderRead] = Field(default_factory=list)
    web_search_provider: WebSearchProvider
    web_search_endpoint: AnyHttpUrl | None = None
    web_search_destination_id: str | None = None
    web_search_credential_configured: bool
    defaults: ModelDefaults
    capabilities: list[CapabilityResult]
    privacy: PrivacySettings
    request_timeout_seconds: int


class ProbeRequest(BaseModel):
    """Selects the capability to probe for a configured model mapping.

    ``provider_id`` and ``model`` together select a non-default model configured on a saved provider
    (chat role only); both or neither must be given.
    """

    model_config = ConfigDict(extra="forbid")
    capability: Capability
    provider_id: ProviderId | None = None
    model: str | None = Field(default=None, min_length=1, max_length=200)

    @model_validator(mode="after")
    def _both_or_neither(self) -> "ProbeRequest":
        """Reject a provider without a model (or the reverse) so the probe target is unambiguous."""
        if (self.provider_id is None) != (self.model is None):
            raise ValueError("provider_id and model must be provided together")
        return self


class ModelSettingsRead(BaseModel):
    """Safe model configuration and capability response without returning credential material."""

    defaults: ModelDefaults
    capabilities: list[CapabilityResult]
    credential_configured: bool
