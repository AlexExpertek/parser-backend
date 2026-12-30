"""Drop mailing content_type (mailings can contain both products and companies)

Revision ID: 0009_drop_mailing_content_type
Revises: 0008_mailing_companies
Create Date: 2026-12-25
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0009_drop_mailing_content_type"
down_revision: str | None = "0008_mailing_companies"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_column("mailings", "content_type")


def downgrade() -> None:
    op.add_column(
        "mailings",
        sa.Column(
            "content_type",
            sa.String(length=20),
            server_default=sa.text("'products'"),
            nullable=False,
        ),
    )
