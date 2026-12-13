"""La boîte Projets : ce que l'IA a lu ou écrit dans les fichiers d'un projet

Revision ID: add_project_file_journal
Revises: add_assistant_fil
Create Date: 2026-12-13
"""
from alembic import op
import sqlalchemy as sa

revision = "add_project_file_journal"
down_revision = "add_assistant_fil"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("file_journal", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("projects", "file_journal")
