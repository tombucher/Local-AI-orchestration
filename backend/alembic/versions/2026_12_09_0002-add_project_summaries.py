"""Résumés de projet écrits par le modèle local, et le modèle qui les écrit

Revision ID: add_project_summaries
Revises: add_daily_report_fallback
Create Date: 2026-12-09
"""
from alembic import op
import sqlalchemy as sa

revision = 'add_project_summaries'
down_revision = 'add_daily_report_fallback'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'project_summaries',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('projects.id', ondelete='CASCADE'), nullable=False),
        sa.Column('contenu', sa.JSON(), nullable=True),
        sa.Column('empreinte', sa.String(64), nullable=True),
        sa.Column('modele', sa.String(255), nullable=True),
        sa.Column('duree_s', sa.Integer(), nullable=True),
        sa.Column('erreur', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index('ix_project_summaries_project_id', 'project_summaries', ['project_id'], unique=True)
    op.add_column('user_settings', sa.Column('ollama_model_summary', sa.String(255), nullable=True))


def downgrade() -> None:
    op.drop_column('user_settings', 'ollama_model_summary')
    op.drop_index('ix_project_summaries_project_id', table_name='project_summaries')
    op.drop_table('project_summaries')
