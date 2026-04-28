"""init: jobs, audit_log, users

Revision ID: 0001_init
Revises:
Create Date: 2026-04-28
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_init"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute('CREATE EXTENSION IF NOT EXISTS "pgcrypto"')

    op.create_table(
        "users",
        sa.Column("id", sa.dialects.postgresql.UUID(as_uuid=True),
                  server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column("email", sa.Text, nullable=False, unique=True),
        sa.Column("display_name", sa.Text, nullable=True),
        sa.Column("entra_oid", sa.Text, nullable=True, unique=True),
        sa.Column("roles", sa.dialects.postgresql.JSONB, nullable=False, server_default="[]"),
        sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
    )

    op.create_table(
        "jobs",
        sa.Column("id", sa.dialects.postgresql.UUID(as_uuid=True),
                  server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column("recording_uuid", sa.Text, nullable=False, unique=True),
        sa.Column("meeting_id", sa.Text, nullable=False),
        sa.Column("meeting_topic", sa.Text, nullable=True),
        sa.Column("entity", sa.Text, nullable=True),
        sa.Column("status", sa.Text, nullable=False, server_default="pending"),
        sa.Column("error_code", sa.Text, nullable=True),
        sa.Column("error_detail", sa.Text, nullable=True),
        sa.Column("source_event", sa.dialects.postgresql.JSONB, nullable=False),
        sa.Column("scratch_path", sa.Text, nullable=True),
        sa.Column("input_duration_s", sa.Float, nullable=True),
        sa.Column("output_duration_s", sa.Float, nullable=True),
        sa.Column("trim_ratio", sa.Float, nullable=True),
        sa.Column("graph_drive_id", sa.Text, nullable=True),
        sa.Column("graph_item_id", sa.Text, nullable=True),
        sa.Column("graph_web_url", sa.Text, nullable=True),
        sa.Column("notified", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("last_heartbeat", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("correlation_id", sa.Text, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
    )
    op.create_index("idx_jobs_status", "jobs", ["status"])
    op.create_index("idx_jobs_created", "jobs", [sa.text("created_at DESC")])

    op.create_table(
        "audit_log",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("ts", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("principal_id", sa.dialects.postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("principal_email", sa.Text, nullable=True),
        sa.Column("action", sa.Text, nullable=False),
        sa.Column("resource_type", sa.Text, nullable=False),
        sa.Column("resource_id", sa.Text, nullable=True),
        sa.Column("before_state", sa.dialects.postgresql.JSONB, nullable=True),
        sa.Column("after_state", sa.dialects.postgresql.JSONB, nullable=True),
        sa.Column("ip", sa.Text, nullable=True),
        sa.Column("user_agent", sa.Text, nullable=True),
        sa.Column("correlation_id", sa.Text, nullable=True),
    )
    op.create_index("idx_audit_ts", "audit_log", [sa.text("ts DESC")])
    op.create_index("idx_audit_principal", "audit_log", ["principal_email"])

    # §7.5: append-only at DB layer. Worker role is granted INSERT only.
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'zoom_trim_worker') THEN
                CREATE ROLE zoom_trim_worker NOLOGIN;
            END IF;
        END$$;
        """
    )
    op.execute("REVOKE UPDATE, DELETE ON audit_log FROM zoom_trim_worker")
    op.execute("GRANT INSERT, SELECT ON audit_log TO zoom_trim_worker")


def downgrade() -> None:
    op.drop_index("idx_audit_principal", table_name="audit_log")
    op.drop_index("idx_audit_ts", table_name="audit_log")
    op.drop_table("audit_log")
    op.drop_index("idx_jobs_created", table_name="jobs")
    op.drop_index("idx_jobs_status", table_name="jobs")
    op.drop_table("jobs")
    op.drop_table("users")
