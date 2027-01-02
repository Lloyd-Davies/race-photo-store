"""Remember deleted photos by content so later uploads do not bring them back.

Revision ID: 0014
Revises: 0013
"""
from alembic import op
import sqlalchemy as sa

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "deleted_photos",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("event_id", sa.Integer(), sa.ForeignKey("events.id", ondelete="CASCADE"), nullable=False),
        sa.Column("photo_id", sa.String(), nullable=False),
        sa.Column("proof_sha256", sa.String(64)),
        sa.Column("original_sha256", sa.String(64)),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_deleted_photos_event_id", "deleted_photos", ["event_id"])
    op.add_column("photos", sa.Column(
        "hidden_until_original", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    op.drop_column("photos", "hidden_until_original")
    op.drop_table("deleted_photos")
