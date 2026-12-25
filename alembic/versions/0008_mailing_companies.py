"""Mailing content type and company snapshots

Revision ID: 0008_mailing_companies
Revises: 0007_mailings
Create Date: 2026-12-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0008_mailing_companies"
down_revision: str | None = "0007_mailings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "mailings",
        sa.Column(
            "content_type",
            sa.String(length=20),
            server_default=sa.text("'products'"),
            nullable=False,
        ),
    )
    op.create_table(
        "mailing_companies",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("mailing_id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=True),
        sa.Column(
            "position",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=500), nullable=False),
        sa.Column("inn", sa.String(length=20), nullable=True),
        sa.Column("website", sa.Text(), nullable=True),
        sa.Column("region", sa.String(length=255), nullable=True),
        sa.Column(
            "emails",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "phones",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["companies.id"],
            name="fk_mailing_companies_company_id_companies",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["mailing_id"],
            ["mailings.id"],
            name="fk_mailing_companies_mailing_id_mailings",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_mailing_companies_mailing_id", "mailing_companies", ["mailing_id"])
    op.create_index("ix_mailing_companies_company_id", "mailing_companies", ["company_id"])


def downgrade() -> None:
    op.drop_index("ix_mailing_companies_company_id", table_name="mailing_companies")
    op.drop_index("ix_mailing_companies_mailing_id", table_name="mailing_companies")
    op.drop_table("mailing_companies")
    op.drop_column("mailings", "content_type")
