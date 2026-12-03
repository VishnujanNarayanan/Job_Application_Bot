"""ats_postings: job id and first-seen indexes cover sent-on postings only (#201).

Every lookup through them is for postings sent on to the pipeline
(skipped IS NULL, ~11k of ~280k rows); covering every row cost 38 MB of
Neon's 512 MB.

Revision ID: 0021_ats_postings_partial_indexes
Revises: 0020_ats_posting_detail_tries
"""

from alembic import op

revision: str = "0021_ats_postings_partial_indexes"
down_revision: str = "0020_ats_posting_detail_tries"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index("ix_ats_postings_job_id", table_name="ats_postings")
    op.drop_index("ix_ats_postings_first_seen", table_name="ats_postings")
    op.create_index("ix_ats_postings_job_id", "ats_postings", ["job_id"],
                    postgresql_where="skipped IS NULL")
    op.create_index("ix_ats_postings_first_seen", "ats_postings", ["first_seen_at"],
                    postgresql_where="skipped IS NULL")


def downgrade() -> None:
    op.drop_index("ix_ats_postings_job_id", table_name="ats_postings")
    op.drop_index("ix_ats_postings_first_seen", table_name="ats_postings")
    op.create_index("ix_ats_postings_job_id", "ats_postings", ["job_id"])
    op.create_index("ix_ats_postings_first_seen", "ats_postings", ["first_seen_at"])
