"""Failed description fetches per posting (#202).

A new posting whose description could not be fetched had its row deleted so
the next poll would see it as new and try again. Nothing counted the tries,
so 300-430 postings a run were retried for ever, and each one made its board
read in full (no 304, no unchanged-list shortcut), which costs requests and
database transfer. ``detail_tries`` counts them; at
``ats_poll.detail_max_tries`` the posting is recorded as skipped
``no_description``. Adding a column with a constant default is a catalog
change only in Postgres 11+, so the 236k-row table is not rewritten.

Revision ID: 0020_ats_posting_detail_tries
Revises: 0019_ats_board_list_fp
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0020_ats_posting_detail_tries"
down_revision: Union[str, None] = "0019_ats_board_list_fp"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("ats_postings", sa.Column("detail_tries", sa.SmallInteger(), nullable=False,
                                            server_default="0"))


def downgrade() -> None:
    op.drop_column("ats_postings", "detail_tries")
