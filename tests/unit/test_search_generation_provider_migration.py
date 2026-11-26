"""Static checks of revision 0030 (no database): chain, reversible DDL and backfill scope."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
VERSIONS = ROOT / "infrastructure" / "postgres" / "migrations" / "versions"


def _load(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, VERSIONS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


m30 = _load("0030_search_generation_provider")


def _run(monkeypatch: pytest.MonkeyPatch, fn: Any) -> list[str]:
    statements: list[str] = []
    monkeypatch.setattr(m30.op, "execute", statements.append)
    fn()
    return statements


def test_chain_and_revision_id_fit_alembic_version_column() -> None:
    assert m30.down_revision == "0029_translation_live_event"
    assert len(m30.revision) <= 32


def test_upgrade_adds_columns_then_backfills_only_matching_live_generations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sql = _run(monkeypatch, m30.upgrade)
    assert "ADD COLUMN IF NOT EXISTS provider_id" in sql[0]
    assert "ADD COLUMN IF NOT EXISTS requested_dimensions" in sql[1]
    backfill = sql[2]
    assert "status IN ('queued', 'running', 'active')" in backfill
    assert "= g.model_id" in backfill and "IS NOT DISTINCT FROM g.model_version" in backfill


def test_downgrade_drops_both_columns(monkeypatch: pytest.MonkeyPatch) -> None:
    sql = " ".join(_run(monkeypatch, m30.downgrade))
    assert "DROP COLUMN IF EXISTS provider_id" in sql
    assert "DROP COLUMN IF EXISTS requested_dimensions" in sql
