"""
Résumé d'un projet écrit par le modèle local (lot 1 de l'assistant du matin).

Un résumé par projet : où ça en est, ce qui bloque, le prochain geste et sa
durée, qui peut le faire, ce que l'IA peut préparer, ce qui manque dans la
fiche et la question la plus utile. Refait quand ses sources ont changé
(`empreinte`) et que la machine est libre.
"""
from datetime import datetime
from typing import Optional

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class ProjectSummary(Base):
    __tablename__ = "project_summaries"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("projects.id", ondelete="CASCADE"), unique=True, nullable=False, index=True
    )
    # Le résumé validé (schéma ResumeProjet) ; None tant qu'aucun n'a abouti
    contenu: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    # Empreinte des sources lues : différente ⇒ le projet a changé, résumé à refaire
    empreinte: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    modele: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    duree_s: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # Dernier échec (le résumé précédent, s'il y en a un, reste affiché)
    erreur: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
