"""Le café : jour de passage des veilles du café, idées du jour

Revision ID: add_cafe
Revises: add_project_summaries
Create Date: 2026-12-10
"""
from alembic import op
import sqlalchemy as sa

revision = "add_cafe"
down_revision = "add_project_summaries"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 0 = lundi … 6 = dimanche ; NULL = veille hors du café
    op.add_column("veille_topics", sa.Column("cafe_jour", sa.Integer(), nullable=True))
    op.create_table(
        "cafe_du_jour",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("jour", sa.Date(), nullable=False),
        sa.Column("empreinte", sa.String(64), nullable=True),
        sa.Column("idees", sa.JSON(), nullable=True),
        sa.Column("modele", sa.String(255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("user_id", "jour", name="uq_cafe_du_jour_user_jour"),
    )
    op.create_index("ix_cafe_du_jour_user_id", "cafe_du_jour", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_cafe_du_jour_user_id", table_name="cafe_du_jour")
    op.drop_table("cafe_du_jour")
    op.drop_column("veille_topics", "cafe_jour")
