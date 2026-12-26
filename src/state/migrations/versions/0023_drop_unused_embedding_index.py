"""all_jobs: drop the similarity index on jd_embedding, which nothing uses.

53 MB of a 550 MB database (2026-12-26), and never read once: no query compares stored
embeddings, the scorer uses the one it has in memory.

Revision ID: 0023_drop_embedding_index
Revises: 0022_applied_matched_skills
"""

from alembic import op

revision: str = "0023_drop_embedding_index"
down_revision: str = "0022_applied_matched_skills"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_all_jobs_embedding")


def downgrade() -> None:
    op.execute("CREATE INDEX IF NOT EXISTS idx_all_jobs_embedding ON all_jobs USING ivfflat (jd_embedding vector_cosine_ops)")
