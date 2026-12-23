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
from app.services import boite_projets
from app.models.task import Task
from app.models.user import User
from app.services import assistant
from app.services import assistant_conversation as conversation
from app.services import cafe, calendrier, compta, reperes
from app.services.controles import points_a_completer
from app.services.documents_a_part import liees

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


class DocumentPrepare(BaseModel):
    """Un document que l'IA rédige ou a rédigé : la conversation montre où il en est"""
    tache_id: int
    titre: str
    statut: str
    points: List[str] = []    # ce qu'il reste à lui demander
    erreurs: List[str] = []   # additions encore fausses, trouvées par le code
    retires: List[str] = []   # explications que ses fichiers ne confirment pas
    a_verifier: List[str] = []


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
    ou_trouver: Optional[str] = None   # où est rangé ce que l'IA a préparé
    documents: List[DocumentPrepare] = []
    a_ecrire: List[str] = []           # avant « Vas-y » : les documents annoncés


class Reprise(BaseModel):
    """« Refaire avec ta réponse » proposé dans la conversation"""
    tache_id: int
    titre: str
    statut: str


class Repere(BaseModel):
    """Un lien vers un projet ou une tâche, avec son état du moment"""
    type: Literal["projet", "tache"]
    id: int
    titre: str
    projet: str
    etat: str
    actif: bool = False   # l'outil y travaille en ce moment


class EnCeMoment(BaseModel):
    """Ce que montre le café en s'ouvrant"""
    en_cours: List[Repere]
    a_voir: List[Repere]
    propositions: List[Repere]


class Message(BaseModel):
    role: Literal["tom", "assistant"]
    texte: str
    at: Optional[str] = None
    proposition: Optional[Proposition] = None
    action: Optional[Proposition] = None
    refaire: Optional[Reprise] = None
    liens: List[Repere] = []


async def _reprise(db: AsyncSession, m: dict) -> Optional[Reprise]:
    from app.models.task import Task
    if not m.get("refaire_id"):
        return None
    tache = await db.get(Task, m["refaire_id"])
    if tache is None:
        return None
    return Reprise(tache_id=tache.id, titre=m.get("refaire_titre") or tache.title, statut=tache.status.value)

class CreneauAInscrire(BaseModel):
    jour: str
    date: Optional[str] = None
    debut: str
    fin: str
    quoi: str


class Calendrier(BaseModel):
    etat: str   # inactif, injoignable, a_demander, refuse, autorise
    a_inscrire: List[CreneauAInscrire] = []


class Aujourdhui(BaseModel):
    journee: Optional[Journee]
    proposition: Optional[Proposition]
    acceptee: Optional[Proposition]
    bilan_a_faire: Optional[Proposition]
    fin: Optional[str]
    correction: float
    modele_disponible: bool
    fil: List[Message] = []
    ouverture: str = conversation.OUVERTURE
    calendrier: Calendrier = Calendrier(etat="inactif")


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


async def _documents(db: AsyncSession, tache_id: Optional[int]) -> List[DocumentPrepare]:
    tache = await db.get(Task, tache_id) if tache_id else None
    if tache is None:
        return []
    return [DocumentPrepare(tache_id=t.id, titre=t.title.replace("Préparé par l'assistant : ", ""), statut=t.status.value,
                            points=points_a_completer(t.generated_code), erreurs=(t.task_metadata or {}).get("controles") or [],
                            retires=(t.task_metadata or {}).get("retires") or [],
                            a_verifier=(t.task_metadata or {}).get("a_verifier") or [])
            for t in [tache, *await liees(db, tache)]]


async def _proposition(db: AsyncSession, p: Optional[PropositionAssistant], facteur: float,
                       a_ecrire: Optional[List[dict]] = None) -> Optional[Proposition]:
    if p is None:
        return None
    projet = await db.get(Project, p.project_id)
    return Proposition(
        id=p.id, project_id=p.project_id, projet=projet.name if projet else "", espace=projet.space if projet else None,
        raison=p.raison, geste=p.geste, duree=p.duree, duree_corrigee_min=assistant.duree_corrigee(p.duree, facteur),
        qui=p.qui, tache_id=p.tache_id, ia_peut_preparer=p.ia_peut_preparer, source=p.source,
        reponse=p.reponse, tache_preparee_id=p.tache_preparee_id, bilan=p.bilan,
        ou_trouver=await boite_projets.ou_trouver(db, projet, p.tache_preparee_id)
        if projet is not None and p.tache_preparee_id else None,
        documents=await _documents(db, p.tache_preparee_id),
        a_ecrire=[d["titre"] for d in a_ecrire or []],
    )


async def _aujourdhui(db: AsyncSession, user_id: int) -> Aujourdhui:
    facteur = await assistant.correction(db, user_id)
    journee = await assistant.journee_du_jour(db, user_id)
    bilan = await assistant.bilan_a_faire(db, user_id)
    disponible = await assistant.modele_joignable()
    etat = await calendrier.etat()
    a_inscrire = [CreneauAInscrire(**{k: c.get(k) for k in ("jour", "date", "debut", "fin", "quoi")})
                  for c in ((journee.analyse or {}).get("a_inscrire") or [] if journee else [])]
    agenda = Calendrier(etat=etat, a_inscrire=a_inscrire if etat == "autorise" else [])
    ouverture = conversation.OUVERTURE
    if etat == "autorise" and (journee is None or not journee.fil):
        jour = cafe.maintenant_paris().date()
        ouverture = conversation.ouverture(await calendrier.evenements_du_jour(jour), jour)
    if journee is None:
        return Aujourdhui(journee=None, proposition=None, acceptee=None, fin=None, correction=facteur,
                          bilan_a_faire=await _proposition(db, bilan, facteur), modele_disponible=disponible,
                          ouverture=ouverture, calendrier=agenda)
    fil = []
    for m in journee.fil or []:
        fil.append(Message(
            role=m["role"], texte=m["texte"], at=m.get("at"),
            proposition=await _proposition(db, await db.get(PropositionAssistant, m["proposition_id"]), facteur)
            if m.get("proposition_id") else None,
            action=await _proposition(db, await db.get(PropositionAssistant, m["action_id"]), facteur, m.get("documents"))
            if m.get("action_id") else None,
            refaire=await _reprise(db, m),
            liens=await reperes.decrire(db, user_id, m.get("liens") or []),
        ))
    return Aujourdhui(
        journee=_journee(journee),
        proposition=await _proposition(db, await assistant.en_attente(db, journee), facteur),
        acceptee=await _proposition(db, await assistant.acceptee_du_jour(db, journee), facteur),
        bilan_a_faire=await _proposition(db, bilan, facteur),
        fin=await assistant.fin_du_jour(db, journee),
        correction=facteur,
        modele_disponible=disponible,
        fil=fil,
        ouverture=ouverture,
        calendrier=agenda,
    )


@router.get("/aujourdhui", response_model=Aujourdhui)
async def aujourdhui(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await _aujourdhui(db, current_user.id)


@router.get("/reperes", response_model=EnCeMoment)
async def en_ce_moment(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Où l'outil travaille, ce qu'il y a à voir, ce qu'il propose : sans modèle, donc immédiat."""
    moment = await reperes.en_ce_moment(db, current_user.id)
    return EnCeMoment(en_cours=await reperes.decrire(db, current_user.id, moment["en_cours"]),
                      a_voir=[*await reperes.decrire(db, current_user.id, moment["a_voir"]),
                              *await compta.a_voir(db, current_user.id)],
                      propositions=await reperes.suggestions(db, current_user.id))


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
        journee.analyse = {**(journee.analyse or {}), "temps_corrige": entree.temps_libre_min}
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


class EntreeParler(BaseModel):
    texte: str = Field(default="", max_length=2000)
    reponse: Optional[Literal["oui", "autre_chose", "pas_en_ce_moment", "pas_aujourdhui", "sans_suite"]] = None
    proposition_id: Optional[int] = None


@router.post("/parler", response_model=Aujourdhui)
async def parler(entree: EntreeParler, current_user: User = Depends(get_current_user),
                 db: AsyncSession = Depends(get_db)):
    """Un tour de conversation : ce qu'il écrit, ou le bouton cliqué sous une proposition."""
    try:
        journee = await conversation.parler(db, current_user.id, entree.texte, entree.reponse, entree.proposition_id)
        a_lancer = getattr(journee, "a_lancer", None)
    except LookupError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e))
    except ValueError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e))
    except RuntimeError as e:
        await db.rollback()
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e))
    except Exception as e:
        await db.rollback()   # rien d'enregistré à moitié : il renverra son message
        logger.warning(f"🧭 Conversation : modèle injoignable ({str(e)[:160]})")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            "Le modèle local ne répond pas (Ollama est-il lancé ?). Ton message n'est pas perdu : renvoie-le.")
    await db.commit()
    if a_lancer:
        from app.api.v1.tasks import generate_task_code
        await generate_task_code(a_lancer, current_user, db)
    return await _aujourdhui(db, current_user.id)


class EntreeRevenir(BaseModel):
    index: int = Field(ge=0)
    at: Optional[str] = None   # l'heure du message : garde-fou si le fil a bougé entre-temps


@router.post("/revenir", response_model=Aujourdhui)
async def revenir(entree: EntreeRevenir, current_user: User = Depends(get_current_user),
                  db: AsyncSession = Depends(get_db)):
    """Efface un de ses messages et tout ce qui suit : la conversation reprend là."""
    try:
        await conversation.revenir(db, current_user.id, entree.index, entree.at)
    except LookupError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e))
    await db.commit()
    return await _aujourdhui(db, current_user.id)


@router.post("/calendrier/inscrire", response_model=Aujourdhui)
async def inscrire(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """« Inscrire » : ce qu'il a raconté va dans le calendrier « Atelier » du Mac."""
    try:
        await conversation.inscrire_au_calendrier(db, current_user.id)
    except LookupError:
        raise HTTPException(status.HTTP_409_CONFLICT, "Rien à inscrire")
    except RuntimeError as e:
        await db.rollback()
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e))
    await db.commit()
    return await _aujourdhui(db, current_user.id)


@router.post("/calendrier/ignorer", response_model=Aujourdhui)
async def ne_pas_inscrire(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    try:
        await conversation.ne_pas_inscrire(db, current_user.id)
    except LookupError:
        raise HTTPException(status.HTTP_409_CONFLICT, "Pas de journée")
    await db.commit()
    return await _aujourdhui(db, current_user.id)


@router.post("/propositions/{proposition_id}/lancer", response_model=Preparation)
async def lancer(proposition_id: int, current_user: User = Depends(get_current_user),
                 db: AsyncSession = Depends(get_db)):
    """« Vas-y » sous une action de l'IA ; l'interface lance ensuite la génération."""
    try:
        tache = await conversation.lancer_action(db, current_user.id, proposition_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Proposition introuvable")
    except (PermissionError, ValueError) as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e))
    await db.commit()
    return Preparation(tache_id=tache.id, titre=tache.title, statut=tache.status.value)
