"""
Résumés de projet (lot 1 de l'assistant du matin) : les relire, en refaire un,
répondre à la question qu'ils posent pour compléter la fiche.
"""
import asyncio
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.database import AsyncSessionLocal, get_db
from app.models.project import Project
from app.models.project_summary import ProjectSummary
from app.models.user import User
from app.services import project_summary as resumes

logger = logging.getLogger(__name__)
router = APIRouter()


class ResumeResponse(BaseModel):
    project_id: int
    project_name: str
    space: Optional[str] = None
    a_une_fiche: bool
    contenu: Optional[Dict[str, Any]] = None
    modele: Optional[str] = None
    duree_s: Optional[int] = None
    erreur: Optional[str] = None
    updated_at: Optional[datetime] = None
    en_cours: bool = False


class PrecisionRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=1000)
    reponse: str = Field(..., min_length=1, max_length=2000)


class PrecisionAppliquer(PrecisionRequest):
    description: str = Field(..., min_length=1, max_length=4000)


async def _projet(db: AsyncSession, project_id: int, user: User) -> Project:
    projet = await db.get(Project, project_id)
    if projet is None or projet.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Projet introuvable")
    return projet


def _reponse(projet: Project, ligne: Optional[ProjectSummary]) -> ResumeResponse:
    return ResumeResponse(
        project_id=projet.id, project_name=projet.name, space=projet.space,
        a_une_fiche=bool(projet.source_path),
        contenu=ligne.contenu if ligne else None,
        modele=ligne.modele if ligne else None,
        duree_s=ligne.duree_s if ligne else None,
        erreur=ligne.erreur if ligne else None,
        updated_at=ligne.updated_at if ligne else None,
        en_cours=resumes.en_cours(projet.id),
    )


@router.get("", response_model=List[ResumeResponse])
async def lister(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Les projets en cours et leur résumé (vide tant que le premier n'est pas écrit)."""
    projets = list((await db.execute(
        select(Project).where(Project.user_id == current_user.id,
                              Project.status.in_(resumes.STATUTS_RESUMES))
    )).unique().scalars().all())
    from app.services.cafe import est_projet_du_cafe
    projets = [p for p in projets if not est_projet_du_cafe(p)]
    projets.sort(key=lambda p: (p.priority_rank is None, p.priority_rank or 0, (p.space or ""), p.name.lower()))
    lignes = {l.project_id: l for l in (await db.execute(
        select(ProjectSummary).where(ProjectSummary.project_id.in_([p.id for p in projets]))
    )).scalars().all()}
    return [_reponse(p, lignes.get(p.id)) for p in projets]


# Tâches lancées en arrière-plan : gardées pour ne pas être ramassées en cours
_taches: set = set()


async def _refaire(project_id: int) -> None:
    try:
        async with AsyncSessionLocal() as db:
            projet = await db.get(Project, project_id)
            if projet is not None:
                await resumes.rafraichir(db, projet, force=True)
    except Exception as e:
        logger.error(f"❌ Résumé du projet {project_id} : {e}", exc_info=True)
    finally:
        resumes._en_cours.discard(project_id)


@router.post("/{project_id}/refaire", response_model=ResumeResponse, status_code=status.HTTP_202_ACCEPTED)
async def refaire(project_id: int, current_user: User = Depends(get_current_user),
                  db: AsyncSession = Depends(get_db)):
    """Refait le résumé tout de suite, en arrière-plan (quelques secondes à une minute)."""
    projet = await _projet(db, project_id, current_user)
    if not resumes.en_cours(projet.id):
        # Marqué « en cours » dès maintenant, pour que la liste relue aussitôt le montre
        resumes._en_cours.add(projet.id)
        tache = asyncio.create_task(_refaire(projet.id))
        _taches.add(tache)
        tache.add_done_callback(_taches.discard)
    return _reponse(projet, await resumes.resume_de(db, projet.id))


@router.post("/{project_id}/precision/proposer")
async def proposer(project_id: int, demande: PrecisionRequest,
                   current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """La description réécrite avec la réponse — rien n'est écrit."""
    from app.services.reponse_vers_projet import proposer_precision
    projet = await _projet(db, project_id, current_user)
    return await proposer_precision(projet, demande.question, demande.reponse)


@router.post("/{project_id}/precision/appliquer")
async def appliquer(project_id: int, demande: PrecisionAppliquer,
                    current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Écrit la description acceptée dans l'outil et dans la fiche .md."""
    from app.services.project_folders import reporter_dans_la_fiche
    from app.services.reponse_vers_projet import appliquer_precision
    projet = await _projet(db, project_id, current_user)
    try:
        resultat = appliquer_precision(projet, demande.description, demande.question, demande.reponse)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e))
    fiche = False
    if not resultat["unchanged"]:
        try:
            fiche = await reporter_dans_la_fiche(db, projet, description=resultat["description"])
        except Exception as e:
            logger.warning(f"Précision non reportée dans la fiche du projet {projet.id} : {e}")
    await db.commit()
    # Le résumé se refera de lui-même (ses sources ont changé) ; on le relance
    # tout de suite pour que la question suivante arrive
    if not resumes.en_cours(projet.id):
        resumes._en_cours.add(projet.id)
        tache = asyncio.create_task(_refaire(projet.id))
        _taches.add(tache)
        tache.add_done_callback(_taches.discard)
    return {**resultat, "fiche_ecrite": fiche}
