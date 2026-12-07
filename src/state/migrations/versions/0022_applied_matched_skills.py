"""applied: the matched skills and the skills the resume puts forward (#174).

Next to gap_skills, so the dashboard and later analysis can show why a job
matched. Nullable: rows built before this have neither.

Revision ID: 0022_applied_matched_skills
Revises: 0021_ats_postings_partial_idx
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0022_applied_matched_skills"
down_revision: str = "0021_ats_postings_partial_idx"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("applied", sa.Column("matched_skills", postgresql.JSONB(), nullable=True))
    op.add_column("applied", sa.Column("resume_skills", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("applied", "resume_skills")
    op.drop_column("applied", "matched_skills")
