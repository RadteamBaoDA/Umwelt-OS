"""Chat/tool keyword retrieval can exclude RAG-off sources; the owner Search page never does."""

import inspect
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from modules.search import public, routes
from modules.search.schemas import SearchRequest

_WORKSPACE = uuid4()


class _Scalars:
    def all(self) -> list[Any]:
        return []


class _Recorder:
    """Capture the statement `_lexical_ids` executes instead of talking to a database."""

    statement: Any = None

    async def scalars(self, statement: Any) -> _Scalars:
        self.statement = statement
        return _Scalars()


async def _sql(**kwargs: Any) -> str:
    recorder = _Recorder()
    await public._lexical_ids(
        recorder,  # type: ignore[arg-type]
        SearchRequest(query="alpha", mode="lexical"),
        workspace_id=_WORKSPACE,
        **kwargs,
    )
    return str(
        recorder.statement.compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )


@pytest.mark.asyncio
async def test_rag_indexed_only_adds_rag_and_skip_embedding_predicates() -> None:
    sql = await _sql(rag_indexed_only=True)
    assert "sources.rag_index_enabled IS true" in sql
    assert "skip_embedding" in sql


@pytest.mark.asyncio
async def test_default_keyword_statement_has_neither_predicate() -> None:
    sql = await _sql()
    assert "rag_index_enabled" not in sql
    assert "skip_embedding" not in sql
    assert sql == await _sql(rag_indexed_only=False)


def test_search_routes_never_pass_rag_indexed_only() -> None:
    assert "rag_indexed_only" not in inspect.getsource(routes)
