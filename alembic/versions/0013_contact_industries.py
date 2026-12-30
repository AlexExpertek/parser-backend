"""Contact industries link

Revision ID: 0013_contact_industries
Revises: 0012_mailing_attachments
Create Date: 2026-12-29
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0013_contact_industries"
down_revision: str | None = "0012_mailing_attachments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "contact_industries",
        sa.Column("contact_id", sa.Integer(), nullable=False),
        sa.Column("industry_id", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["contact_id"], ["contacts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["industry_id"], ["industries.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("contact_id", "industry_id"),
    )
    op.create_index(
        "ix_contact_industries_industry_id",
        "contact_industries",
        ["industry_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_contact_industries_industry_id", table_name="contact_industries")
    op.drop_table("contact_industries")
