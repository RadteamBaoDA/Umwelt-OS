"""Record the embedding provider and requested size on each search index generation.

Adds nullable ``search_index_generations.provider_id`` and ``requested_dimensions`` so the previous
active generation can keep answering vector queries while a new one builds: the query must be
embedded through the same provider, model and ``dimensions`` request that built that generation.

Backfill: queued, running and active generations whose model and version still equal the
workspace's saved embedding mapping inherit that mapping's provider (``default`` when unset) and
requested size, because that mapping is the best available evidence of how they were built.
Other rows stay NULL and fall back to keyword-only search if they ever become a stale generation.
Downgrade drops both columns (nothing else depends on them).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0030_search_generation_provider"
down_revision: str | Sequence[str] | None = "0029_translation_live_event"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BACKFILL = """
UPDATE search_index_generations g
SET provider_id = COALESCE(NULLIF(s.defaults -> 'embedding' ->> 'provider_id', ''), 'default'),
    requested_dimensions = NULLIF(s.defaults -> 'embedding' ->> 'requested_dimensions', '')::integer
FROM ai_settings s
WHERE s.workspace_id = g.workspace_id
  AND g.status IN ('queued', 'running', 'active')
  AND s.defaults -> 'embedding' ->> 'model' = g.model_id
  AND (s.defaults -> 'embedding' ->> 'version') IS NOT DISTINCT FROM g.model_version
"""


def upgrade() -> None:
    """Add the two nullable columns, then backfill live generations from the saved mapping."""
    op.execute(
        "ALTER TABLE search_index_generations ADD COLUMN IF NOT EXISTS provider_id VARCHAR(64)"
    )
    op.execute(
        "ALTER TABLE search_index_generations ADD COLUMN IF NOT EXISTS requested_dimensions INTEGER"
    )
    op.execute(_BACKFILL)


def downgrade() -> None:
    """Drop ``provider_id`` and ``requested_dimensions`` (the backfilled values are discarded)."""
    op.execute("ALTER TABLE search_index_generations DROP COLUMN IF EXISTS requested_dimensions")
    op.execute("ALTER TABLE search_index_generations DROP COLUMN IF EXISTS provider_id")
