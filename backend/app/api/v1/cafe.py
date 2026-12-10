"""Le café : la revue du matin des veilles du jour, et les veilles du café"""
import logging
import re
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.database import get_db
from app.models.project import Project
from app.models.user import User
from app.models.veille_topic import VeilleScope, VeilleTopic
from app.services import cafe
from app.services.project_summary import STATUTS_RESUMES

logger = logging.getLogger(__name__)
router = APIRouter()

PORTEES = {
    "actualites": VeilleScope.NEWS,
    "visuelle": VeilleScope.VISUAL,
    "financements": VeilleScope.FUNDING,
    "culturelle": VeilleScope.CULTURAL,
}
LIBELLES = {v: k for k, v in PORTEES.items()}


class VeilleCafe(BaseModel):
    id: int
    nom: str
    portee: str
    jour: Optional[int]
    actif: bool
    mots_cles: List[str]
    description: Optional[str]
    prochain_passage: Optional[datetime]
    en_preparation: bool


class ModeleCafe(BaseModel):
    cle: str
    nom: str
    jour: int
    description: str
    actif: bool


class Trouvaille(BaseModel):
    id: int
    titre: str
    url: Optional[str]
    resume: Optional[str]
    image: Optional[str]
    veille: str
    pertinence: float


class TrouvailleDeProjet(Trouvaille):
    project_id: int
    projet: str
    jours_sans_activite: int


class Cafe(BaseModel):
    jour: int
    date: str
    veilles_du_jour: List[VeilleCafe]
    trouvailles: List[Trouvaille]
    pour_tes_projets: List[TrouvailleDeProjet] = []
    veilles: List[VeilleCafe]
    modeles: List[ModeleCafe]


class Idee(BaseModel):
    texte: str
    projet_id: Optional[int]
    projet: Optional[str]


class NouvelleVeille(BaseModel):
    nom: str = Field(min_length=1, max_length=255)
    portee: str = "actualites"
    mots_cles: str = Field(min_length=1, max_length=1000, description="Séparés par des virgules ou des retours à la ligne")
    jour: int = Field(ge=0, le=6)
    description: Optional[str] = Field(default=None, max_length=500)


class ChangementVeille(BaseModel):
    jour: Optional[int] = Field(default=None, ge=0, le=6)
    actif: Optional[bool] = None
    nom: Optional[str] = Field(default=None, max_length=255)
    portee: Optional[str] = None
    mots_cles: Optional[str] = Field(default=None, max_length=1000)
    description: Optional[str] = Field(default=None, max_length=500)


def _portee(libelle: str) -> VeilleScope:
    portee = PORTEES.get(libelle)
    if portee is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Portée inconnue")
    return portee


def _mots_cles(texte: str) -> List[str]:
    return [m for m in re.split(r"[,\n;]", texte) if m.strip()]


def _veille(v: VeilleTopic, preparees: List[int]) -> VeilleCafe:
    return VeilleCafe(
        id=v.id, nom=v.name, portee=LIBELLES.get(v.scope, v.scope.value), jour=v.cafe_jour,
        actif=v.enabled, mots_cles=list(v.keywords or []), description=v.description,
        prochain_passage=v.next_scan if v.enabled else None, en_preparation=v.id in preparees,
    )


def _date_lisible(jour) -> str:
    mois = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
            "septembre", "octobre", "novembre", "décembre"]
    return f"{cafe.JOURS[jour.weekday()]} {jour.day} {mois[jour.month - 1]}"


async def _projets_de_travail(db: AsyncSession, user_id: int) -> List[Project]:
    projets = (await db.execute(
        select(Project).where(Project.user_id == user_id, Project.status.in_(STATUTS_RESUMES))
    )).unique().scalars().all()
    return [p for p in projets if not cafe.est_projet_du_cafe(p)]


@router.get("", response_model=Cafe)
async def lire(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    aujourd_hui = cafe.jour_du_cafe()
    veilles = await cafe.veilles_du_cafe(db, current_user.id)
    preparees = await cafe.en_preparation(db, veilles)
    du_jour = cafe.du_jour(veilles, aujourd_hui)
    noms = {v.id: v.name for v in veilles}
    resultats = await cafe.trouvailles(db, du_jour)
    actifs = {cafe.modele_de(v) for v in veilles if v.enabled}
    des_projets = await cafe.pour_les_projets(db, current_user.id)
    return Cafe(
        pour_tes_projets=[TrouvailleDeProjet(
            id=d["resultat"].id, titre=d["resultat"].title, url=d["resultat"].url,
            resume=d["resultat"].ai_summary or d["resultat"].description,
            image=d["resultat"].thumbnail_url or d["resultat"].image_url, veille="",
            pertinence=d["resultat"].relevance_score, project_id=d["projet"].id, projet=d["projet"].name,
            jours_sans_activite=d["jours_sans_activite"],
        ) for d in des_projets],
        jour=aujourd_hui.weekday(), date=_date_lisible(aujourd_hui),
        veilles_du_jour=[_veille(v, preparees) for v in du_jour],
        trouvailles=[Trouvaille(
            id=r.id, titre=r.title, url=r.url, resume=r.ai_summary or r.description,
            image=r.thumbnail_url or r.image_url, veille=noms.get(r.topic_id, ""), pertinence=r.relevance_score,
        ) for r in resultats],
        veilles=[_veille(v, preparees) for v in veilles],
        modeles=[ModeleCafe(cle=cle, nom=m["nom"], jour=m["jour"], description=m["description"],
                            actif=cle in actifs) for cle, m in cafe.MODELES.items()],
    )


@router.get("/idees", response_model=List[Idee])
async def idees(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """À part : le modèle peut prendre quelques secondes, la revue s'affiche avant."""
    aujourd_hui = cafe.jour_du_cafe()
    veilles = cafe.du_jour(await cafe.veilles_du_cafe(db, current_user.id), aujourd_hui)
    resultats = await cafe.trouvailles(db, veilles)
    des_projets = await cafe.pour_les_projets(db, current_user.id)
    pour = {d["resultat"].id: d["projet"] for d in des_projets}
    projets = await _projets_de_travail(db, current_user.id)
    # Un projet en sommeil dont la veille a trouvé quelque chose peut être nommé
    projets += [p for p in {d["projet"].id: d["projet"] for d in des_projets}.values() if p not in projets]
    noms = {p.id: p.name for p in projets}
    sortie = await cafe.idees_du_jour(db, current_user.id, resultats + [d["resultat"] for d in des_projets],
                                      projets, aujourd_hui, pour=pour)
    return [Idee(texte=i["texte"], projet_id=i.get("projet_id"), projet=noms.get(i.get("projet_id")))
            for i in sortie]


class Ecarter(BaseModel):
    raison: Optional[str] = Field(default=None, max_length=300)


class Preparation(BaseModel):
    tache_id: int
    titre: str
    statut: str


async def _trouvaille_de(db: AsyncSession, user_id: int, resultat_id: int):
    from app.models.veille_result import VeilleResult
    resultat = (await db.execute(
        select(VeilleResult).join(VeilleTopic, VeilleTopic.id == VeilleResult.topic_id)
        .join(Project, Project.id == VeilleTopic.project_id)
        .where(VeilleResult.id == resultat_id, Project.user_id == user_id)
    )).unique().scalar_one_or_none()
    if resultat is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Trouvaille introuvable")
    return resultat


@router.post("/trouvailles/{resultat_id}/ecarter", status_code=status.HTTP_204_NO_CONTENT)
async def ecarter(resultat_id: int, corps: Ecarter, current_user: User = Depends(get_current_user),
                  db: AsyncSession = Depends(get_db)):
    """« Pas utile », avec la raison s'il la donne : la veille la lit au prochain passage."""
    from app.models.veille_result import VeilleResultStatus
    resultat = await _trouvaille_de(db, current_user.id, resultat_id)
    resultat.status = VeilleResultStatus.DISMISSED
    raison = " ".join((corps.raison or "").split())
    if raison:
        resultat.user_notes = raison
    await db.commit()


@router.post("/trouvailles/{resultat_id}/preparer", response_model=Preparation)
async def preparer(resultat_id: int, current_user: User = Depends(get_current_user),
                   db: AsyncSession = Depends(get_db)):
    """« Prépare-moi quelque chose » : l'interface lance ensuite la génération."""
    from app.services import assistant_conversation as conversation
    try:
        tache = await conversation.preparer_depuis_trouvaille(db, current_user.id, resultat_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Trouvaille introuvable")
    except PermissionError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e))
    await db.commit()
    return Preparation(tache_id=tache.id, titre=tache.title, statut=tache.status.value)


@router.post("/modeles/{cle}", response_model=VeilleCafe, status_code=status.HTTP_201_CREATED)
async def activer_modele(cle: str, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    try:
        veille = await cafe.activer_modele(db, current_user.id, cle)
    except KeyError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Veille type inconnue")
    await db.commit()
    return _veille(veille, [])


@router.post("/veilles", response_model=VeilleCafe, status_code=status.HTTP_201_CREATED)
async def creer(entree: NouvelleVeille, current_user: User = Depends(get_current_user),
                db: AsyncSession = Depends(get_db)):
    portee = _portee(entree.portee)
    try:
        veille = await cafe.creer_veille(db, current_user.id, entree.nom, portee, _mots_cles(entree.mots_cles),
                                         entree.jour, description=entree.description)
    except ValueError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e))
    await db.commit()
    return _veille(veille, [])


@router.patch("/veilles/{veille_id}", response_model=VeilleCafe)
async def changer(veille_id: int, entree: ChangementVeille, current_user: User = Depends(get_current_user),
                  db: AsyncSession = Depends(get_db)):
    veille = next((v for v in await cafe.veilles_du_cafe(db, current_user.id) if v.id == veille_id), None)
    if veille is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Veille du café introuvable")
    try:
        cafe.modifier_veille(
            veille, nom=entree.nom, portee=_portee(entree.portee) if entree.portee is not None else None,
            mots_cles=_mots_cles(entree.mots_cles) if entree.mots_cles is not None else None,
            description=entree.description,
        )
    except ValueError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e))
    if entree.jour is not None:
        cafe.changer_jour(veille, entree.jour)
    if entree.actif is not None:
        veille.enabled = entree.actif
        if entree.actif and veille.cafe_jour is not None:
            veille.next_scan = veille.calculate_next_scan()
    await db.commit()
    return _veille(veille, await cafe.en_preparation(db, [veille]))
