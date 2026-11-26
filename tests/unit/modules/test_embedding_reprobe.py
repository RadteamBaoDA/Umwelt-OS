"""Oversized embedding models are re-probed at 1536 dims; a provider ignoring the param is a clear error."""

from typing import Any

import pytest

from core.errors import ValidationFailedError
from core.model_gateway.client import ModelGatewayError
from core.model_gateway.schemas import ModelMapping
from modules.model_gateway.routes import _reprobe_oversized_embedding
from modules.settings._settings.ai_save import _validated_role_mapping

MAPPING = ModelMapping(model="gemini/gemini-embedding-001", destination="remote")


def _resp(n: int) -> dict[str, Any]:
    return {"data": [{"index": 0, "embedding": [0.1] * n}]}


class _Client:
    def __init__(self, reply: int) -> None:
        self.reply = reply
        self.mappings: list[ModelMapping] = []

    async def embed(self, role: str, mapping: ModelMapping, *a: Any, **k: Any) -> Any:
        self.mappings.append(mapping)
        return _resp(self.reply)


@pytest.mark.asyncio
async def test_within_limit_is_not_reprobed() -> None:
    client = _Client(0)
    out, requested = await _reprobe_oversized_embedding(
        client,
        "embedding",
        MAPPING,
        None,
        _resp(1024),  # type: ignore[arg-type]
    )
    assert requested is None and client.mappings == [] and len(out["data"][0]["embedding"]) == 1024


@pytest.mark.asyncio
async def test_oversized_is_reprobed_at_1536_and_reported() -> None:
    client = _Client(1536)
    out, requested = await _reprobe_oversized_embedding(
        client,
        "embedding",
        MAPPING,
        None,
        _resp(3072),  # type: ignore[arg-type]
    )
    assert requested == 1536 and len(out["data"][0]["embedding"]) == 1536
    assert client.mappings[0].requested_dimensions == 1536


@pytest.mark.asyncio
async def test_provider_ignoring_dimensions_is_a_clear_error() -> None:
    with pytest.raises(ModelGatewayError, match="ignored the dimensions request"):
        await _reprobe_oversized_embedding(
            _Client(3072),
            "embedding",
            MAPPING,
            None,
            _resp(3072),  # type: ignore[arg-type]
        )


def test_save_rejects_requested_dimensions_that_differ_from_dimensions() -> None:
    providers: dict[str, dict[str, Any]] = {"default": {"models": []}}
    bad = ModelMapping(model="", dimensions=3072, requested_dimensions=1536)
    with pytest.raises(ValidationFailedError, match="Requested dimensions"):
        _validated_role_mapping("embedding", bad, providers)
