"""L'assistant : la journée décrite par l'utilisateur, les propositions et leurs réponses

Revision ID: add_assistant
Revises: add_cafe
Create Date: 2026-12-10
"""
from alembic import op
import sqlalchemy as sa

revision = "add_assistant"
down_revision = "add_cafe"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "assistant_journees",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("jour", sa.Date(), nullable=False),
        sa.Column("horizon", sa.String(20), nullable=False, server_default="jour"),
        sa.Column("texte", sa.Text(), nullable=True),
        sa.Column("analyse", sa.JSON(), nullable=True),
        sa.Column("temps_libre_min", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("envie", sa.Text(), nullable=True),
        sa.Column("contraintes", sa.JSON(), nullable=True),
        sa.Column("file", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("user_id", "jour", name="uq_assistant_journee_user_jour"),
    )
    op.create_index("ix_assistant_journees_user_id", "assistant_journees", ["user_id"])
    op.create_table(
        "assistant_propositions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("journee_id", sa.Integer(), sa.ForeignKey("assistant_journees.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("raison", sa.Text(), nullable=True),
        sa.Column("geste", sa.Text(), nullable=True),
        sa.Column("duree", sa.String(20), nullable=True),
        sa.Column("qui", sa.String(10), nullable=True),
        sa.Column("tache_id", sa.Integer(), sa.ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True),
        sa.Column("ia_peut_preparer", sa.Text(), nullable=True),
        sa.Column("source", sa.String(20), nullable=False, server_default="modele"),
        sa.Column("reponse", sa.String(30), nullable=True),
        sa.Column("reponse_texte", sa.Text(), nullable=True),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tache_preparee_id", sa.Integer(), sa.ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True),
        sa.Column("bilan", sa.String(20), nullable=True),
        sa.Column("duree_reelle_min", sa.Integer(), nullable=True),
        sa.Column("bilan_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_assistant_propositions_user_id", "assistant_propositions", ["user_id"])
    op.create_index("ix_assistant_propositions_project_id", "assistant_propositions", ["project_id"])


def downgrade() -> None:
    op.drop_table("assistant_propositions")
    op.drop_table("assistant_journees")
