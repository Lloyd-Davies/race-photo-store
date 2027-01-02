"""Draft events, hidden photos, resumable storage copies and problem alerts.

Revision ID: 0013
Revises: 0012
"""
from alembic import op
import sqlalchemy as sa

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TYPE eventstatus ADD VALUE IF NOT EXISTS 'DRAFT'")
    op.add_column("photos", sa.Column("is_hidden", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("photos", sa.Column("bibs_edited", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("orders", sa.Column("originals_waiting_since", sa.DateTime(timezone=True)))
    op.add_column("app_settings", sa.Column("alert_email", sa.String()))
    op.add_column("event_asset_migrations", sa.Column("last_photo_id", sa.String()))
    op.add_column("event_asset_migrations", sa.Column("heartbeat_at", sa.DateTime(timezone=True)))
    op.add_column("event_asset_migrations",
                  sa.Column("needs_recheck", sa.Boolean(), nullable=False, server_default=sa.false()))
    # Earlier copies trusted any existing object, so none has been content-checked.
    op.execute("UPDATE event_asset_migrations SET needs_recheck = true WHERE status = 'READY'")
    op.create_table(
        "attention_notices",
        sa.Column("key", sa.String(), primary_key=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("notified_at", sa.DateTime(timezone=True)),
        sa.Column("dismissed_at", sa.DateTime(timezone=True)),
    )


def downgrade():
    op.drop_table("attention_notices")
    for column in ("needs_recheck", "heartbeat_at", "last_photo_id"):
        op.drop_column("event_asset_migrations", column)
    op.drop_column("app_settings", "alert_email")
    op.drop_column("orders", "originals_waiting_since")
    op.drop_column("photos", "bibs_edited")
    op.drop_column("photos", "is_hidden")
    # PostgreSQL cannot drop an enum value; drafts must stay private regardless.
    op.execute("UPDATE events SET status = 'ARCHIVED' WHERE status::text = 'DRAFT'")
