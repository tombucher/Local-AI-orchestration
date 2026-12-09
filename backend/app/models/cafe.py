"""Le café : les idées du jour tirées des veilles du café (une ligne par jour)"""
from sqlalchemy import JSON, Column, Date, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.sql import func

from app.core.database import Base


class CafeDuJour(Base):
    __tablename__ = "cafe_du_jour"
    __table_args__ = (UniqueConstraint("user_id", "jour", name="uq_cafe_du_jour_user_jour"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    jour = Column(Date, nullable=False)
    empreinte = Column(String(64), nullable=True)   # trouvailles qui ont servi aux idées
    idees = Column(JSON, nullable=True)
    modele = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
