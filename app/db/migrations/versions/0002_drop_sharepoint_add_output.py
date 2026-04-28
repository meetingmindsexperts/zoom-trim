"""drop sharepoint columns; add output_path/output_bytes/host_email/fetch_batch_id

Revision ID: 0002_output
Revises: 0001_init
Create Date: 2026-04-28
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_output"
down_revision: str | Sequence[str] | None = "0001_init"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("jobs") as batch:
        batch.drop_column("graph_drive_id")
        batch.drop_column("graph_item_id")
        batch.drop_column("graph_web_url")

        batch.add_column(sa.Column("output_path", sa.Text, nullable=True))
        batch.add_column(sa.Column("output_bytes", sa.BigInteger, nullable=True))
        batch.add_column(sa.Column("host_email", sa.Text, nullable=True))
        batch.add_column(sa.Column("fetch_batch_id", sa.Text, nullable=True))

    op.create_index("idx_jobs_fetch_batch", "jobs", ["fetch_batch_id"])


def downgrade() -> None:
    op.drop_index("idx_jobs_fetch_batch", table_name="jobs")

    with op.batch_alter_table("jobs") as batch:
        batch.drop_column("fetch_batch_id")
        batch.drop_column("host_email")
        batch.drop_column("output_bytes")
        batch.drop_column("output_path")

        batch.add_column(sa.Column("graph_drive_id", sa.Text, nullable=True))
        batch.add_column(sa.Column("graph_item_id", sa.Text, nullable=True))
        batch.add_column(sa.Column("graph_web_url", sa.Text, nullable=True))
