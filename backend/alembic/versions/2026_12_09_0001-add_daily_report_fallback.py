"""Briefing de secours signalé : le modèle n'a pas rendu de briefing lisible

Revision ID: add_daily_report_fallback
Revises: add_project_description_history
Create Date: 2026-12-09
"""
from alembic import op
import sqlalchemy as sa

revision = 'add_daily_report_fallback'
down_revision = 'add_project_description_history'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('daily_reports', sa.Column('fallback_reason', sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column('daily_reports', 'fallback_reason')
