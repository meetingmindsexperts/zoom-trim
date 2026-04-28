"""add original_path/original_bytes for un-trimmed source

Revision ID: 0003_original
Revises: 0002_output
Create Date: 2026-04-28
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_original"
down_revision: str | Sequence[str] | None = "0002_output"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("jobs") as batch:
        batch.add_column(sa.Column("original_path", sa.Text, nullable=True))
        batch.add_column(sa.Column("original_bytes", sa.BigInteger, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("jobs") as batch:
        batch.drop_column("original_bytes")
        batch.drop_column("original_path")
