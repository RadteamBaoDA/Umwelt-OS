"""Embedding size probe: default to the native size up to 4096, offer reductions, verify requested sizes."""

from typing import Any

import pytest
from fastapi import HTTPException

from core.errors import ValidationFailedError
from core.model_gateway.client import ModelGatewayError
from core.model_gateway.schemas import DraftProbeRequest, ModelMapping
from modules.model_gateway.routes import _draft_mapping, _probe_embedding_dimensions
from modules.settings._settings.ai_save import _validated_role_mapping

MAPPING = ModelMapping(model="gemini/gemini-embedding-001", destination="remote")
OPTIONS_3072 = [256, 512, 768, 1024, 1536, 2000, 3072]


def _resp(n: int) -> dict[str, Any]:
    return {"data": [{"index": 0, "embedding": [0.1] * n}]}


class _Client:
    """Scripted embed client: each call returns the next reply (an int size or an exception)."""

    def __init__(self, *replies: int | Exception) -> None:
        self.replies = list(replies)
        self.mappings: list[ModelMapping] = []

    async def embed(self, role: str, mapping: ModelMapping, *a: Any, **k: Any) -> Any:
        self.mappings.append(mapping)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return _resp(reply)


async def _probe(client: _Client, native: int, mapping: ModelMapping = MAPPING) -> Any:
    return await _probe_embedding_dimensions(
        client,  # type: ignore[arg-type]
        "embedding",
        mapping,
        None,  # type: ignore[arg-type]
        _resp(native),  # type: ignore[arg-type]
    )


@pytest.mark.asyncio
async def test_reducible_native_reports_native_default_and_options() -> None:
    client = _Client(256)
    _, fields = await _probe(client, 3072)
    assert fields["dimensions"] == 3072
    assert fields["native_dimensions"] == 3072
    assert fields["dimension_options"] == OPTIONS_3072
    assert "requested_dimensions" not in fields
    assert client.mappings[0].requested_dimensions == 256


@pytest.mark.asyncio
async def test_fixed_size_model_offers_only_native() -> None:
    client = _Client(1024)
    _, fields = await _probe(client, 1024)
    assert fields["dimensions"] == 1024
    assert fields["dimension_options"] == [1024]


@pytest.mark.asyncio
async def test_reduction_probe_error_does_not_fail_the_probe() -> None:
    client = _Client(ModelGatewayError("unknown parameter dimensions"))
    _, fields = await _probe(client, 3072)
    assert fields["dimensions"] == 3072
    assert fields["dimension_options"] == [3072]


@pytest.mark.asyncio
async def test_native_above_4096_is_requested_at_4096() -> None:
    client = _Client(4096)
    _, fields = await _probe(client, 8192)
    assert fields["dimensions"] == 4096
    assert fields["requested_dimensions"] == 4096
    assert fields["native_dimensions"] == 8192
    assert client.mappings[0].requested_dimensions == 4096
    assert len(client.mappings) == 1


@pytest.mark.asyncio
async def test_native_above_4096_ignored_is_a_clear_error() -> None:
    with pytest.raises(ModelGatewayError, match="ignored the dimensions request"):
        await _probe(_Client(8192), 8192)


@pytest.mark.asyncio
async def test_requested_size_is_verified_without_extra_calls() -> None:
    client = _Client(512)
    mapping = MAPPING.model_copy(update={"requested_dimensions": 512})
    _, fields = await _probe(client, 512, mapping)
    assert fields == {"dimensions": 512, "requested_dimensions": 512}
    assert client.mappings == []


@pytest.mark.asyncio
async def test_requested_size_ignored_is_a_clear_error() -> None:
    mapping = MAPPING.model_copy(update={"requested_dimensions": 512})
    with pytest.raises(ModelGatewayError, match="ignored the dimensions request"):
        await _probe(_Client(3072), 3072, mapping)


def test_draft_requested_dimensions_only_for_embeddings() -> None:
    body = DraftProbeRequest(model="m", capability="chat", requested_dimensions=512)
    with pytest.raises(HTTPException) as exc:
        _draft_mapping(body)
    assert exc.value.status_code == 422


def test_draft_requested_dimensions_reach_the_mapping() -> None:
    body = DraftProbeRequest(model="m", capability="embeddings", requested_dimensions=512)
    assert _draft_mapping(body).requested_dimensions == 512


def test_save_rejects_requested_dimensions_that_differ_from_dimensions() -> None:
    providers: dict[str, dict[str, Any]] = {"default": {"models": []}}
    bad = ModelMapping(model="", dimensions=3072, requested_dimensions=1536)
    with pytest.raises(ValidationFailedError, match="Requested dimensions"):
        _validated_role_mapping("embedding", bad, providers)
