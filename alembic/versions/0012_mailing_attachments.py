"""Mailing attachments

Revision ID: 0012_mailing_attachments
Revises: 0011_contacts
Create Date: 2026-12-28
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0012_mailing_attachments"
down_revision: str | None = "0011_contacts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "mailing_attachments",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("mailing_id", sa.Integer(), nullable=True),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=150), nullable=True),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["mailing_id"], ["mailings.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_mailing_attachments_mailing_id",
        "mailing_attachments",
        ["mailing_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_mailing_attachments_mailing_id", table_name="mailing_attachments")
    op.drop_table("mailing_attachments")
