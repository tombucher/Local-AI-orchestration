"""L'assistant du matin : la journée, UNE proposition, la réponse, le bilan du soir"""
import logging
from datetime import date
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.database import get_db
from app.models.assistant import JourneeAssistant, PropositionAssistant
from app.models.project import Project
from app.models.task import Task
from app.models.user import User
from app.services import assistant

logger = logging.getLogger(__name__)
router = APIRouter()


class Journee(BaseModel):
    id: int
    jour: date
    horizon: str
    texte: Optional[str]
    pris: List[str]
    organisation: str
    temps_libre_min: int
    envie: Optional[str]
    contraintes: List[str]
    lue_par_le_modele: bool   # faux : texte écrit mais modèle indisponible, temps par défaut


class Proposition(BaseModel):
    id: int
    project_id: int
    projet: str
    espace: Optional[str]
    raison: Optional[str]
    geste: Optional[str]
    duree: Optional[str]
    duree_corrigee_min: int
    qui: Optional[str]
    tache_id: Optional[int]
    ia_peut_preparer: Optional[str]
    source: str
    reponse: Optional[str]
    tache_preparee_id: Optional[int]
    bilan: Optional[str]


class Aujourdhui(BaseModel):
    journee: Optional[Journee]
    proposition: Optional[Proposition]
    acceptee: Optional[Proposition]
    bilan_a_faire: Optional[Proposition]
    fin: Optional[str]
    correction: float
    modele_disponible: bool


class EntreeJournee(BaseModel):
    texte: str = Field(default="", max_length=4000)
    horizon: Literal["jour", "deux_jours", "semaine"] = "jour"


class ChangementJournee(BaseModel):
    temps_libre_min: Optional[int] = Field(default=None, ge=0, le=5 * 12 * 60)
    horizon: Optional[Literal["jour", "deux_jours", "semaine"]] = None


class EntreeProposer(BaseModel):
    envie: str = Field(default="", max_length=1000)


class EntreeReponse(BaseModel):
    reponse: Optional[Literal["oui", "autre_chose", "pas_en_ce_moment", "pas_aujourdhui"]] = None
    texte: str = Field(default="", max_length=1000)


class Reponse(BaseModel):
    reponse: str
    contrainte: Optional[str]
    proposition: Optional[Proposition]
    fin: Optional[str]


class EntreeBilan(BaseModel):
    bilan: Literal["fait", "en_partie", "pas_fait"]
    duree_reelle_min: Optional[int] = Field(default=None, ge=0, le=24 * 60)


class Preparation(BaseModel):
    tache_id: int
    titre: str
    statut: str


def _journee(j: JourneeAssistant) -> Journee:
    analyse = j.analyse or {}
    return Journee(id=j.id, jour=j.jour, horizon=j.horizon, texte=j.texte, pris=analyse.get("pris") or [],
                   organisation=analyse.get("organisation") or "", temps_libre_min=j.temps_libre_min,
                   envie=j.envie, contraintes=j.contraintes or [],
                   lue_par_le_modele=not j.texte or analyse.get("mode") == "modele")


async def _proposition(db: AsyncSession, p: Optional[PropositionAssistant], facteur: float) -> Optional[Proposition]:
    if p is None:
        return None
    projet = await db.get(Project, p.project_id)
    return Proposition(
        id=p.id, project_id=p.project_id, projet=projet.name if projet else "", espace=projet.space if projet else None,
        raison=p.raison, geste=p.geste, duree=p.duree, duree_corrigee_min=assistant.duree_corrigee(p.duree, facteur),
        qui=p.qui, tache_id=p.tache_id, ia_peut_preparer=p.ia_peut_preparer, source=p.source,
        reponse=p.reponse, tache_preparee_id=p.tache_preparee_id, bilan=p.bilan,
    )


async def _aujourdhui(db: AsyncSession, user_id: int) -> Aujourdhui:
    facteur = await assistant.correction(db, user_id)
    journee = await assistant.journee_du_jour(db, user_id)
    bilan = await assistant.bilan_a_faire(db, user_id)
    disponible = await assistant.modele_joignable()
    if journee is None:
        return Aujourdhui(journee=None, proposition=None, acceptee=None, fin=None, correction=facteur,
                          bilan_a_faire=await _proposition(db, bilan, facteur), modele_disponible=disponible)
    return Aujourdhui(
        journee=_journee(journee),
        proposition=await _proposition(db, await assistant.en_attente(db, journee), facteur),
        acceptee=await _proposition(db, await assistant.acceptee_du_jour(db, journee), facteur),
        bilan_a_faire=await _proposition(db, bilan, facteur),
        fin=await assistant.fin_du_jour(db, journee),
        correction=facteur,
        modele_disponible=disponible,
    )


@router.get("/aujourdhui", response_model=Aujourdhui)
async def aujourdhui(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await _aujourdhui(db, current_user.id)


@router.post("/journee", response_model=Aujourdhui)
async def ouvrir(entree: EntreeJournee, current_user: User = Depends(get_current_user),
                 db: AsyncSession = Depends(get_db)):
    await assistant.ouvrir_journee(db, current_user.id, entree.texte, entree.horizon)
    await db.commit()
    return await _aujourdhui(db, current_user.id)


@router.patch("/journee", response_model=Aujourdhui)
async def corriger(entree: ChangementJournee, current_user: User = Depends(get_current_user),
                   db: AsyncSession = Depends(get_db)):
    journee = await assistant.journee_du_jour(db, current_user.id)
    if journee is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Pas encore de journée aujourd'hui")
    if entree.horizon is not None:
        journee.horizon = entree.horizon
    if entree.temps_libre_min is not None:
        journee.temps_libre_min = entree.temps_libre_min
    journee.file = None
    await db.commit()
    return await _aujourdhui(db, current_user.id)


@router.post("/proposer", response_model=Aujourdhui)
async def proposer(entree: EntreeProposer, current_user: User = Depends(get_current_user),
                   db: AsyncSession = Depends(get_db)):
    try:
        _, fin = await assistant.proposer(db, current_user.id, entree.envie)
    except LookupError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e))
    await db.commit()
    sortie = await _aujourdhui(db, current_user.id)
    if fin and not sortie.fin:
        sortie.fin = fin
    return sortie


@router.post("/propositions/{proposition_id}/repondre", response_model=Reponse)
async def repondre(proposition_id: int, entree: EntreeReponse, current_user: User = Depends(get_current_user),
                   db: AsyncSession = Depends(get_db)):
    try:
        sortie = await assistant.repondre(db, current_user.id, proposition_id, entree.reponse, entree.texte)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Proposition introuvable")
    except ValueError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e))
    await db.commit()
    facteur = await assistant.correction(db, current_user.id)
    return Reponse(reponse=sortie["reponse"], contrainte=sortie["contrainte"], fin=sortie["fin"],
                   proposition=await _proposition(db, sortie["proposition"], facteur))


@router.post("/propositions/{proposition_id}/preparer", response_model=Preparation)
async def preparer(proposition_id: int, current_user: User = Depends(get_current_user),
                   db: AsyncSession = Depends(get_db)):
    """Prépare la tâche ; l'interface lance ensuite la génération (POST /tasks/{id}/generate)."""
    try:
        tache: Task = await assistant.preparer(db, current_user.id, proposition_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Proposition introuvable")
    except PermissionError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e))
    except ValueError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e))
    await db.commit()
    return Preparation(tache_id=tache.id, titre=tache.title, statut=tache.status.value)


@router.post("/propositions/{proposition_id}/bilan", response_model=Aujourdhui)
async def bilan(proposition_id: int, entree: EntreeBilan, current_user: User = Depends(get_current_user),
                db: AsyncSession = Depends(get_db)):
    try:
        await assistant.faire_le_bilan(db, current_user.id, proposition_id, entree.bilan, entree.duree_reelle_min)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Proposition introuvable")
    except ValueError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e))
    await db.commit()
    return await _aujourdhui(db, current_user.id)
