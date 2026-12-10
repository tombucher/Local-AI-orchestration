"""L'assistant en conversation : le fil de la journée

Revision ID: add_assistant_fil
Revises: add_assistant
Create Date: 2026-12-10
"""
from alembic import op
import sqlalchemy as sa

revision = "add_assistant_fil"
down_revision = "add_assistant"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("assistant_journees", sa.Column("fil", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("assistant_journees", "fil")
