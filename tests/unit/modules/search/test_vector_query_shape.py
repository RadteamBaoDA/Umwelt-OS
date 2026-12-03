"""Compiled-SQL shape of the vector candidate query (must stay servable by the partial HNSW index)."""

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from modules.search import indexing, public
from modules.search.schemas import SearchRequest


class _Session:
    def __init__(self) -> None:
        self.executed: list[str] = []
        self.queries: list[str] = []

    async def execute(self, stmt: Any, *_a: Any) -> None:
        self.executed.append(str(stmt))

    async def scalars(self, stmt: Any, params: Any = None) -> Any:
        self.queries.append(str(stmt))
        self.params = params
        return SimpleNamespace(all=list)


@pytest.mark.asyncio
async def test_vector_query_orders_inner_by_distance_only_and_inlines_generation() -> None:
    gen = SimpleNamespace(id=uuid4(), dimensions=3)
    session = _Session()
    await public._vector_ids(
        session,
        SearchRequest(query="q"),
        gen,
        [0.1, 0.2, 0.3],
        workspace_id=uuid4(),  # type: ignore[arg-type]
    )
    sql = session.queries[0]
    inner = sql[sql.index("FROM search_index_items") :]
    inner_order = inner[inner.index("ORDER BY") : inner.index(") t")]
    assert "chunk_id" not in inner_order
    assert "<=>" in inner_order
    assert f"i.generation_id = '{gen.id}'" in sql
    assert "i.status = 'succeeded'" in sql
    assert sql.rstrip().endswith("ORDER BY t.dist, t.chunk_id")
    assert "generation_id" not in session.params
    assert any("hnsw.iterative_scan = relaxed_order" in s for s in session.executed)
    assert any("hnsw.ef_search" in s for s in session.executed)


@pytest.mark.asyncio
async def test_vector_query_rejects_non_uuid_generation() -> None:
    gen = SimpleNamespace(id="x'; DROP TABLE a;--", dimensions=3)
    with pytest.raises(ValueError):
        await public._vector_ids(
            _Session(),
            SearchRequest(query="q"),
            gen,
            [0.1],
            workspace_id=uuid4(),  # type: ignore[arg-type]
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("dimensions", "cast"),
    [(1536, "vector"), (2000, "vector"), (3072, "halfvec")],
)
async def test_vector_and_halfvec_tiers_use_the_index_cast_and_ef_search_100(
    dimensions: int, cast: str
) -> None:
    gen = SimpleNamespace(id=uuid4(), dimensions=dimensions)
    session = _Session()
    await public._vector_ids(
        session,
        SearchRequest(query="q"),
        gen,
        [0.1, 0.2, 0.3],
        workspace_id=uuid4(),  # type: ignore[arg-type]
    )
    sql = session.queries[0]
    distance = f"i.embedding::{cast}({dimensions}) <=> CAST(:embedding AS {cast}({dimensions}))"
    # Inner select list and inner ORDER BY must both use the index expression.
    assert sql.count(distance) == 2
    assert sql.rstrip().endswith("ORDER BY t.dist, t.chunk_id")
    assert any("hnsw.ef_search = 100" in s for s in session.executed)
    assert "candidates" not in session.params


@pytest.mark.asyncio
async def test_bit_tier_reranks_hamming_candidates_by_exact_cosine() -> None:
    gen = SimpleNamespace(id=uuid4(), dimensions=4096)
    session = _Session()
    await public._vector_ids(
        session,
        SearchRequest(query="q"),
        gen,
        [0.1, 0.2, 0.3],
        workspace_id=uuid4(),  # type: ignore[arg-type]
    )
    sql = session.queries[0]
    assert (
        "ORDER BY binary_quantize(i.embedding)::bit(4096) <~> "
        "binary_quantize(CAST(:embedding AS vector(4096)))"
    ) in sql
    assert "q.embedding::vector(4096) <=> CAST(:embedding AS vector(4096)) AS dist" in sql
    assert f"i.generation_id = '{gen.id}'" in sql
    assert session.params["candidates"] == 2000
    assert session.params["limit"] == 500
    assert sql.rstrip().endswith("ORDER BY t.dist, t.chunk_id")
    assert any("hnsw.ef_search = 1000" in s for s in session.executed)


@pytest.mark.asyncio
@pytest.mark.parametrize("dimensions", [1536, 2000, 3072, 4096])
async def test_query_expression_is_the_index_expression_for_every_tier(dimensions: int) -> None:
    """The planner can use the partial HNSW index only if both sides spell the same expression."""
    generation_id = uuid4()
    gen = SimpleNamespace(id=generation_id, dimensions=dimensions)
    session = _Session()
    await public._vector_ids(
        session,
        SearchRequest(query="q"),
        gen,
        [0.1, 0.2, 0.3],
        workspace_id=uuid4(),  # type: ignore[arg-type]
    )
    tier = indexing.vector_tier(dimensions)
    indexed = indexing.vector_expression(tier, dimensions)
    create = indexing.vector_index_statements(generation_id, dimensions)[1]
    assert f"(({indexed}) " in create
    assert indexing.vector_expression(tier, dimensions, "i.embedding") in session.queries[0]


@pytest.mark.asyncio
async def test_vector_query_requires_rag_enabled_source() -> None:
    gen = SimpleNamespace(id=uuid4(), dimensions=3)
    session = _Session()
    await public._vector_ids(
        session,
        SearchRequest(query="q"),
        gen,
        [0.1, 0.2, 0.3],
        workspace_id=uuid4(),  # type: ignore[arg-type]
    )
    sql = session.queries[0]
    assert "s.rag_index_enabled = true" in sql


@pytest.mark.asyncio
async def test_vector_query_excludes_skip_embedding_sources_but_keeps_unset() -> None:
    gen = SimpleNamespace(id=uuid4(), dimensions=3)
    session = _Session()
    await public._vector_ids(
        session,
        SearchRequest(query="q"),
        gen,
        [0.1, 0.2, 0.3],
        workspace_id=uuid4(),  # type: ignore[arg-type]
    )
    sql = session.queries[0]
    assert "coalesce((s.configuration ->> 'skip_embedding')::boolean, false) = false" in sql
