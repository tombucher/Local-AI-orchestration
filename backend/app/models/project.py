import enum
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    Column, Date, Integer, String, Text, DateTime, Enum as SQLEnum,
    ForeignKey, JSON
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.core.database import Base

class ProjectType(str, enum.Enum):
    """Types de projets possibles"""
    PROFESSIONAL = "professional"
    PERSONAL = "personal"
    RESEARCH = "research"

class ProjectStatus(str, enum.Enum):
    """Statuts possibles d'un projet"""
    IDEATION = "IDEATION"      
    PLANNING = "PLANNING"       
    ACTIVE = "ACTIVE"           
    ARCHIVED = "ARCHIVED"
    PAUSED = "PAUSED"     # en pause : reprend seul à resume_on si une date est donnée
    DORMANT = "DORMANT"   # en sommeil : mis de côté sans date, pour le long terme

class Project(Base):
    """
    Modèle pour les projets
    """
    __tablename__ = "projects"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    # Versions précédentes de la description quand une réponse l'a réécrite :
    # [{date, source_task_id, user_notes, previous, mode}], dix au plus
    description_history = Column(JSON, nullable=True)
    type = Column(SQLEnum(ProjectType), nullable=False, index=True)
    status = Column(SQLEnum(ProjectStatus), default=ProjectStatus.IDEATION, nullable=False, index=True)
    
    features = Column(JSON, nullable=False, default={})
    financial_config = Column(JSON, nullable=True)

    ideation_transcript = Column(JSON, nullable=True, default=None)
    ideation_context = Column(JSON, nullable=True, default=None)

    @property
    def est_cafe(self) -> bool:
        """Le contenant du café (cf. services/cafe.MARQUE) : ses veilles sont
        des revues générales, pas celles d'un projet."""
        return isinstance(self.ideation_context, dict) and bool(self.ideation_context.get("cafe"))
    ideation_completed_at = Column(DateTime(timezone=True), nullable=True)

    # Score de maturité du projet (0-100)
    maturity_score = Column(Integer, default=0, nullable=False)

    # Projet tenu dans un dossier du Mac : fiche .md (chemin relatif au dossier
    # de projets de l'utilisateur) et empreinte de la dernière version importée
    source_path = Column(String(1000), nullable=True, index=True)
    source_hash = Column(String(64), nullable=True)
    # La boîte Projets (13/12) : ce que l'IA a lu ou écrit dans les fichiers du
    # projet, le plus récent d'abord ({date, qui, action, fichiers}) ; cf. services/boite_projets
    file_journal = Column(JSON, nullable=True)
    # Espace (Recherche, Pro, Mairie…) : le dossier qui contient le dossier du
    # projet ; choisi à la main pour un projet sans fiche. None = sans espace.
    space = Column(String(120), nullable=True, index=True)

    # Ordre de priorité choisi par l'utilisateur (1 = le plus important) ;
    # None = pas encore rangé, placé après les autres
    priority_rank = Column(Integer, nullable=True, index=True)
    # Projet en pause : date à laquelle il redevient actif tout seul
    resume_on = Column(Date, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
    
    user = relationship("User", back_populates="projects")
    tasks = relationship("Task", back_populates="project", cascade="all, delete-orphan")
    time_entries = relationship("TimeEntry", back_populates="project", cascade="all, delete-orphan")
    veille_topics = relationship("VeilleTopic", back_populates="project", cascade="all, delete-orphan")
    ideation_messages = relationship("IdeationMessage", back_populates="project", cascade="all, delete-orphan")

    def __repr__(self) -> str:
        return f"<Project(id={self.id}, name='{self.name}', type={self.type}, status={self.status})>"
