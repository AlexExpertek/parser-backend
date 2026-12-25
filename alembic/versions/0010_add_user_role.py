"""Add user role (admin / superadmin)

Revision ID: 0010_add_user_role
Revises: 0009_drop_mailing_content_type
Create Date: 2026-12-25
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0010_add_user_role"
down_revision: str | None = "0009_drop_mailing_content_type"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "role",
            sa.String(length=20),
            server_default=sa.text("'admin'"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("users", "role")
