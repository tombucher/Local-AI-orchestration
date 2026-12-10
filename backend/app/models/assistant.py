"""L'assistant du matin : la journée décrite, les propositions, les réponses et les bilans"""
from sqlalchemy import JSON, Column, Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.sql import func

from app.core.database import Base


class JourneeAssistant(Base):
    __tablename__ = "assistant_journees"
    __table_args__ = (UniqueConstraint("user_id", "jour", name="uq_assistant_journee_user_jour"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    jour = Column(Date, nullable=False)
    horizon = Column(String(20), nullable=False, default="jour")   # jour, deux_jours, semaine
    texte = Column(Text, nullable=True)            # « ce que j'ai à faire », tel qu'écrit
    analyse = Column(JSON, nullable=True)          # {pris: [...], organisation: "..."}
    temps_libre_min = Column(Integer, nullable=False, default=0)   # corrigeable par l'utilisateur
    envie = Column(Text, nullable=True)
    contraintes = Column(JSON, nullable=True)      # retenues des réponses en texte libre
    file = Column(JSON, nullable=True)             # propositions suivantes, déjà prêtes
    fil = Column(JSON, nullable=True)              # la conversation : [{role, texte, at, proposition_id, action_id}]
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class PropositionAssistant(Base):
    __tablename__ = "assistant_propositions"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    journee_id = Column(Integer, ForeignKey("assistant_journees.id", ondelete="CASCADE"), nullable=False)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    raison = Column(Text, nullable=True)
    geste = Column(Text, nullable=True)
    duree = Column(String(20), nullable=True)      # estimation du résumé : 15 min, 1 h, demi-journée
    qui = Column(String(10), nullable=True)
    tache_id = Column(Integer, ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True)
    ia_peut_preparer = Column(Text, nullable=True)
    source = Column(String(20), nullable=False, default="modele")   # modele ou regle
    reponse = Column(String(30), nullable=True)    # oui, autre_chose, pas_en_ce_moment, pas_aujourdhui
    reponse_texte = Column(Text, nullable=True)
    answered_at = Column(DateTime(timezone=True), nullable=True)
    tache_preparee_id = Column(Integer, ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True)
    bilan = Column(String(20), nullable=True)      # fait, en_partie, pas_fait
    duree_reelle_min = Column(Integer, nullable=True)
    bilan_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
