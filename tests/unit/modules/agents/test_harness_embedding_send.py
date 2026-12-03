"""Agent ``authorize_embedding_send`` with search serving a previous index generation."""

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from core.model_gateway.schemas import (
    AIExecutionConfig,
    ModelDefaults,
    ModelMapping,
    PrivacySettings,
    RequestPolicy,
)
from modules.agents._harness import context as harness_context
from modules.agents.harness import HarnessContext

_WS = uuid4()
_MAPPING = ModelMapping(model="new-model", provider_id="new", destination="remote", dimensions=1024)


def _config(consent: list[str]) -> AIExecutionConfig:
    return AIExecutionConfig(
        workspace_id=_WS,
        actor_user_id=1,
        membership_revision=1,
        access_configuration_revision=1,
        configuration_revision=5,
        gateway_identity="a" * 64,
        endpoint_destination_id="dest-new",
        gateway_base_url="http://new",
        gateway_api_key="k",
        gateway_credential_configured=True,
        defaults=ModelDefaults(embedding=_MAPPING),
        privacy=PrivacySettings(allow_remote_embeddings=True, embedding_destinations=consent),
        request_timeout_seconds=5,
        web_search_provider="none",
        web_search_endpoint=None,
        web_search_api_key="",
    )


def _context(monkeypatch: pytest.MonkeyPatch, live: AIExecutionConfig) -> Any:
    context = HarnessContext.__new__(HarnessContext)
    context.scope = SimpleNamespace(workspace_id=_WS, membership_revision=1)  # type: ignore[assignment]
    context.owner_id = 1
    context.multi_workspace_enabled = False
    context.session_factory = None  # type: ignore[assignment]

    async def noop() -> None:
        return None

    async def read(_role: str | None = None) -> AIExecutionConfig:
        return live

    context._run_snapshot = noop  # type: ignore[method-assign]
    context.remaining_active = lambda: 10.0  # type: ignore[method-assign]
    context.read_gateway_config = read  # type: ignore[method-assign]
    context.owner_principal = lambda _s, _d: object()  # type: ignore[method-assign]

    async def fences(*_a: Any, **_k: Any) -> bool:
        return True

    monkeypatch.setattr(harness_context, "revalidate_native_output_fences", fences)
    return context


def _policy(config: AIExecutionConfig) -> RequestPolicy:
    return RequestPolicy(
        workspace_id=_WS,
        actor_user_id=1,
        membership_revision=1,
        gateway_identity=config.gateway_identity,
        embeddings_allowed=True,
        configuration_revision=5,
    )


async def test_hook_checks_current_provider_while_previous_generation_serves(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Search passes the CURRENT authority even in previous mode; consent for it is required."""
    live = _config(["dest-old"])  # old provider consented, current provider not
    context = _context(monkeypatch, live)
    with pytest.raises(PermissionError):
        await context.authorize_embedding_send({}, live, _MAPPING, _policy(live), {})


async def test_hook_allows_when_current_provider_is_consented(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    live = _config(["dest-new", "dest-old"])
    context = _context(monkeypatch, live)
    await context.authorize_embedding_send({}, live, _MAPPING, _policy(live), {})
