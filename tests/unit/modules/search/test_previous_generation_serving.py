"""The active generation keeps serving hybrid search after the embedding settings change."""

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from core.model_gateway.schemas import (
    AIExecutionConfig,
    ModelDefaults,
    ModelMapping,
    PrivacySettings,
    ProviderConfig,
    RequestPolicy,
)
from core.workspaces import public as workspaces
from core.workspaces.schemas import WorkspaceContext
from modules.search import public
from modules.search.schemas import SearchRequest

_WS = uuid4()
_SCOPE = WorkspaceContext(user_id=1, workspace_id=_WS, role="owner", membership_revision=1)
_ID = "a" * 64
_NEW_IDENTITY = "b" * 64


def _config(*, consent: list[str] | None = None, allowed: bool = True) -> AIExecutionConfig:
    """Current settings: embedding moved to provider ``new``; provider ``old`` is still configured."""
    return AIExecutionConfig(
        workspace_id=_WS,
        actor_user_id=1,
        membership_revision=1,
        access_configuration_revision=1,
        configuration_revision=5,
        gateway_identity=_ID,
        embedding_identity=_NEW_IDENTITY,
        endpoint_destination_id="dest-new",
        gateway_base_url="http://new",
        gateway_api_key="k-new",
        gateway_credential_configured=True,
        defaults=ModelDefaults(
            embedding=ModelMapping(
                model="new-model",
                provider_id="new",
                destination="remote",
                dimensions=1024,
                requested_dimensions=1024,
            )
        ),
        privacy=PrivacySettings(
            allow_remote_embeddings=allowed,
            embedding_destinations=consent if consent is not None else ["dest-new", "dest-old"],
        ),
        request_timeout_seconds=5,
        web_search_provider="none",
        web_search_endpoint=None,
        web_search_api_key="",
        providers={
            "new": ProviderConfig(
                kind="custom",
                base_url="http://new",
                api_key="k-new",
                destination_id="dest-new",
                credential_configured=True,
            ),
            "old": ProviderConfig(
                kind="custom",
                base_url="http://old",
                api_key="k-old",
                destination_id="dest-old",
                credential_configured=True,
            ),
        },
    )


def _generation(**over: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "id": uuid4(),
        "dimensions": 512,
        "model_id": "old-model",
        "model_version": None,
        "gateway_identity": _ID,
        "response_model_id": "old-model",
        "provider_id": "old",
        "requested_dimensions": 512,
    }
    return SimpleNamespace(**{**base, **over})


class _Session:
    def __init__(self, generation: Any) -> None:
        self.generation = generation

    async def scalar(self, *_a: Any, **_k: Any) -> Any:
        return self.generation

    async def rollback(self) -> None:
        return None


def _setup(monkeypatch: pytest.MonkeyPatch, config: AIExecutionConfig) -> dict[str, Any]:
    """Patch IO; ``seen`` records the gateway call so tests can assert which mapping was sent."""
    seen: dict[str, Any] = {"calls": 0}

    async def configured(*_a: Any, **_k: Any) -> Any:
        policy = RequestPolicy(
            workspace_id=_WS,
            actor_user_id=1,
            membership_revision=1,
            gateway_identity=_ID,
            embeddings_allowed=config.privacy.allow_remote_embeddings,
            permitted_destinations=frozenset({"dest-new"}),
            embedding_destinations=frozenset(config.privacy.embedding_destinations),
            configuration_revision=5,
        )
        return config, config.defaults.resolve("embedding"), policy

    class _Gateway:
        def __init__(self, recheck: Any) -> None:
            self.recheck = recheck

        async def embed(self, role: str, mapping: Any, policy: Any, _inputs: Any, **_k: Any) -> Any:
            await self.recheck()
            seen["calls"] += 1
            seen["mapping"] = mapping
            seen["policy"] = policy
            return object()

    def gateway(_c: Any, _r: Any, recheck: Any, **kwargs: Any) -> _Gateway:
        seen["gateway_mapping"] = kwargs.get("mapping")
        return _Gateway(recheck)

    async def fence(*_a: Any, **_k: Any) -> int:
        return 1

    async def vector(*_a: Any, **_k: Any) -> list[Any]:
        return ["chunk"]

    monkeypatch.setattr(workspaces, "read_access_fence", fence)
    monkeypatch.setattr(public, "configured_embedding", configured)
    monkeypatch.setattr(public, "gateway", gateway)
    monkeypatch.setattr(public, "embedding_values", lambda _r, dims: ([0.1] * dims, "old-model"))
    monkeypatch.setattr(public, "_vector_ids", vector)
    public._QUERY_VECTOR_CACHE.clear()
    return seen


async def _run(generation: Any) -> tuple[list[Any], str, list[str]]:
    return await public._hybrid_vector_candidates(
        _Session(generation),  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        SearchRequest(query="q", mode="hybrid"),
        destination="remote",  # type: ignore[arg-type]
        source_generation_fences=None,
        offset=0,
        admitted_fence=1,  # type: ignore[arg-type]
        scope=_SCOPE,
        multi_workspace_enabled=False,
        before_embedding_send=None,
        release_during_embed=False,
    )


async def test_old_generation_serves_while_new_builds_with_old_mapping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _setup(monkeypatch, _config())
    ids, mode, warnings = await _run(_generation())
    assert (ids, mode, warnings) == (["chunk"], "hybrid", [])
    sent = seen["mapping"]
    assert (sent.model, sent.provider_id, sent.dimensions, sent.requested_dimensions) == (
        "old-model",
        "old",
        512,
        512,
    )
    assert seen["gateway_mapping"] == sent  # endpoint/key come from the OLD provider
    assert seen["policy"].permitted_destinations == frozenset({"dest-old"})


async def test_switches_to_current_mapping_once_generation_matches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _setup(monkeypatch, _config())
    generation = _generation(
        model_id="new-model", gateway_identity=_NEW_IDENTITY, provider_id="new", dimensions=1024
    )
    ids, mode, _ = await _run(generation)
    assert mode == "hybrid" and ids == ["chunk"]
    assert seen["mapping"].model == "new-model"
    assert seen["gateway_mapping"] is None


async def test_revoked_consent_for_old_provider_falls_back_to_keyword_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _setup(monkeypatch, _config(consent=["dest-new"]))
    ids, mode, warnings = await _run(_generation())
    assert (ids, mode) == ([], "lexical")
    assert warnings == [public.FALLBACK_WARNING, public.PREVIOUS_INDEX_DENIED_WARNING]
    assert seen["calls"] == 0


async def test_embeddings_disallowed_is_keyword_only(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _setup(monkeypatch, _config(allowed=False))
    _, mode, warnings = await _run(_generation())
    assert mode == "lexical" and warnings == [public.FALLBACK_WARNING]
    assert seen["calls"] == 0


async def test_legacy_generation_without_provider_keeps_keyword_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _setup(monkeypatch, _config())
    _, mode, warnings = await _run(_generation(provider_id=None))
    assert mode == "lexical" and warnings == [public.FALLBACK_WARNING]
    assert seen["calls"] == 0


async def test_removed_old_provider_is_denied(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _setup(monkeypatch, _config())
    _, mode, warnings = await _run(_generation(provider_id="gone"))
    assert mode == "lexical" and public.PREVIOUS_INDEX_DENIED_WARNING in warnings
    assert seen["calls"] == 0


async def test_policy_denied_old_provider_is_keyword_only(monkeypatch: pytest.MonkeyPatch) -> None:
    config = _config()
    config.providers["old"] = config.providers["old"].model_copy(update={"policy_denied": True})
    seen = _setup(monkeypatch, config)
    _, mode, warnings = await _run(_generation())
    assert mode == "lexical" and public.PREVIOUS_INDEX_DENIED_WARNING in warnings
    assert seen["calls"] == 0


async def test_consent_revoked_between_precheck_and_send_makes_no_gateway_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The pre-check passes; the recheck inside the gateway sees revoked consent and denies."""
    seen = _setup(monkeypatch, _config())
    revoked = _config(consent=["dest-new"])
    calls = {"n": 0}

    async def configured(*_a: Any, **_k: Any) -> Any:
        calls["n"] += 1
        cfg = _config() if calls["n"] == 1 else revoked
        policy = RequestPolicy(
            workspace_id=_WS,
            actor_user_id=1,
            membership_revision=1,
            gateway_identity=_ID,
            embeddings_allowed=True,
            permitted_destinations=frozenset({"dest-new"}),
            embedding_destinations=frozenset(cfg.privacy.embedding_destinations),
            configuration_revision=5,
        )
        return cfg, cfg.defaults.resolve("embedding"), policy

    monkeypatch.setattr(public, "configured_embedding", configured)
    _, mode, warnings = await _run(_generation())
    assert mode == "lexical" and warnings == [public.FALLBACK_WARNING]
    assert seen["calls"] == 0


async def test_local_old_provider_maps_destination_unknown() -> None:
    from modules.search.indexing import previous_generation_authority

    config = _config()
    config.providers["old"] = config.providers["old"].model_copy(update={"local": True})
    _, mapping, _ = previous_generation_authority(_generation(), config, _policy_for(config))  # type: ignore[arg-type]
    assert mapping.destination == "unknown"
    _, remote, _ = previous_generation_authority(_generation(), _config(), _policy_for(_config()))  # type: ignore[arg-type]
    assert remote.destination == "remote"


def _policy_for(config: AIExecutionConfig) -> RequestPolicy:
    return RequestPolicy(
        workspace_id=_WS,
        actor_user_id=1,
        membership_revision=1,
        gateway_identity=_ID,
        embeddings_allowed=True,
        embedding_destinations=frozenset(config.privacy.embedding_destinations),
        configuration_revision=5,
    )
