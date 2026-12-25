"""Manual industry assignment flags

Revision ID: 0006_industry_manual_flags
Revises: 0005_industries
Create Date: 2026-12-25
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0006_industry_manual_flags"
down_revision: str | None = "0005_industries"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "items",
        sa.Column(
            "industries_manual",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.add_column(
        "item_industries",
        sa.Column(
            "is_manual",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("item_industries", "is_manual")
    op.drop_column("items", "industries_manual")
