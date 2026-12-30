"""Companies and company search task kind

Revision ID: 0004_companies
Revises: 0003_search_settings
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0004_companies"
down_revision: str | None = "0003_search_settings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "crawl_runs",
        sa.Column(
            "kind",
            sa.String(length=30),
            server_default=sa.text("'crawl'"),
            nullable=False,
        ),
    )

    op.create_table(
        "companies",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("inn", sa.String(length=20), nullable=True),
        sa.Column("ogrn", sa.String(length=20), nullable=True),
        sa.Column("name", sa.String(length=500), nullable=False),
        sa.Column("full_name", sa.String(length=1000), nullable=True),
        sa.Column("status", sa.String(length=120), nullable=True),
        sa.Column("okved_main", sa.String(length=20), nullable=True),
        sa.Column(
            "okved_codes",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("region", sa.String(length=255), nullable=True),
        sa.Column("region_code", sa.String(length=10), nullable=True),
        sa.Column("city", sa.String(length=255), nullable=True),
        sa.Column("address", sa.Text(), nullable=True),
        sa.Column("website", sa.Text(), nullable=True),
        sa.Column("website_domain", sa.String(length=255), nullable=True),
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
            "origins",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("source_id", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["sources.id"],
            name="fk_companies_source_id_sources",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_companies_inn", "companies", ["inn"], unique=True)
    op.create_index("ix_companies_website_domain", "companies", ["website_domain"])
    op.create_index("ix_companies_source_id", "companies", ["source_id"])

    op.create_table(
        "run_companies",
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("matched_okved", sa.String(length=20), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["companies.id"],
            name="fk_run_companies_company_id_companies",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["crawl_runs.id"],
            name="fk_run_companies_run_id_crawl_runs",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("run_id", "company_id"),
    )
    op.create_index("ix_run_companies_company_id", "run_companies", ["company_id"])


def downgrade() -> None:
    op.drop_index("ix_run_companies_company_id", table_name="run_companies")
    op.drop_table("run_companies")
    op.drop_index("ix_companies_source_id", table_name="companies")
    op.drop_index("ix_companies_website_domain", table_name="companies")
    op.drop_index("ix_companies_inn", table_name="companies")
    op.drop_table("companies")
    op.drop_column("crawl_runs", "kind")
