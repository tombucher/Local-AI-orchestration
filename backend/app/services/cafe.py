"""Le café : 5 à 10 minutes à l'ouverture de l'ordinateur

Chaque veille du café a SON jour (lundi les appels d'offres, mardi la revue de
presse écologique…) : pas toutes les veilles tous les jours. Elle tourne la
veille au soir, ou au réveil du Mac s'il dormait, pour que la revue soit prête
le matin : quelques trouvailles, une ligne chacune, et 1 à 3 idées pour la
journée qui nourriront la proposition de l'assistant.

Les veilles du café vivent dans un projet « Le café » créé à la première
activation : une veille appartient toujours à un projet, et la description de
celui-ci sert de contexte au tri par pertinence. Ce projet n'est ni résumé ni
proposé : c'est un contenant, pas un projet de travail.
"""
import asyncio
import hashlib
import logging
import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Dict, List, Optional
from zoneinfo import ZoneInfo

from ollama import Client
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.cafe import CafeDuJour
from app.models.project import Project, ProjectStatus, ProjectType
from app.models.task import Task, TaskStatus
from app.models.veille_result import VeilleResult, VeilleResultStatus, VeilleResultType
from app.models.veille_topic import VeilleScope, VeilleTopic
from app.services.model_registry import (
    llm_limits, log_llm_call, messages_tokens, resolve_model, think_kwargs,
)

logger = logging.getLogger(__name__)

PARIS = ZoneInfo("Europe/Paris")
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
HEURE_DU_PASSAGE = time(18, 0)   # la veille au soir, heure de Paris
MAX_TROUVAILLES = 8
FENETRE_JOURS = 6                # trouvailles de la dernière semaine au plus
MAX_IDEES = 3
# Les veilles des projets au café (10/12 : elles travaillaient en silence,
# rien ne remontait le matin, et 16 projets sur 22 dormaient depuis 30 jours)
FENETRE_PROJETS_JOURS = 3
MAX_POUR_PROJETS = 6
PAR_PROJET = 2
PERTINENCE_PROJETS = 60
STATUTS_DES_PROJETS = (ProjectStatus.ACTIVE, ProjectStatus.PLANNING, ProjectStatus.DORMANT)
NOM_PROJET = "Le café"
DESCRIPTION_PROJET = (
    "Revue du matin d'un créateur en art numérique, design graphique et "
    "technologie (studio indépendant, associations culturelles, édition). "
    "Ce qui compte : ce qui peut nourrir un projet en cours, une opportunité "
    "concrète (appel d'offres, appel à projets, date limite), une idée à essayer. "
    "Ce qui ne compte pas : le bruit, les publicités, les généralités."
)

# Les veilles types : un bouton chacune. Le jour proposé se change ensuite.
MODELES: Dict[str, Dict] = {
    "appels_offres": {
        "nom": "Appels d'offres",
        "portee": VeilleScope.NEWS,
        "jour": 0,
        "description": "Marchés publics et consultations en design graphique, "
                       "communication, sites internet et signalétique pour les "
                       "collectivités et le secteur culturel.",
        "mots_cles": [
            "marché public conception graphique", "consultation identité visuelle",
            "marché public création site internet collectivité",
            "appel d'offres affiche", "marché public signalétique",
            "marché public bulletin municipal",
        ],
    },
    "ecologie": {
        "nom": "Revue de presse écologique",
        "portee": VeilleScope.NEWS,
        "jour": 1,
        "description": "Actualité de l'écologie utile à un créateur : numérique "
                       "responsable, low-tech, sobriété, culture et transition.",
        "mots_cles": [
            "numérique responsable actualité", "low-tech", "sobriété numérique",
            "permacomputing", "transition écologique culture", "écoconception web",
        ],
    },
    "tendances_visuelles": {
        "nom": "Tendances visuelles",
        "portee": VeilleScope.VISUAL,
        "jour": 2,
        "description": "Ce qui se fait en ce moment en design graphique : affiches, "
                       "typographie, identités visuelles, creative coding.",
        "mots_cles": [
            "affiche design graphique contemporain", "typographie expérimentale",
            "identité visuelle culturelle", "creative coding",
        ],
    },
}


# ------------------------------------------------------------------ dates --

def maintenant_paris(now: Optional[datetime] = None) -> datetime:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(PARIS)


def jour_du_cafe(now: Optional[datetime] = None) -> date:
    return maintenant_paris(now).date()


def prochain_passage(jour: int, now: Optional[datetime] = None) -> datetime:
    """Prochain passage d'une veille servie le `jour` (0 = lundi) : la veille au
    soir à 18 h, heure de Paris. Renvoyé en UTC naïf, comme le reste du modèle."""
    ici = maintenant_paris(now)
    for decalage in range(0, 9):
        servie = ici.date() + timedelta(days=decalage)
        if servie.weekday() != jour:
            continue
        passage = datetime.combine(servie - timedelta(days=1), HEURE_DU_PASSAGE, tzinfo=PARIS)
        if passage > ici:
            return passage.astimezone(timezone.utc).replace(tzinfo=None)
    raise AssertionError("jour du café introuvable")  # pragma: no cover


# ------------------------------------------------------------ le contenant --

# Marque gardée dans ideation_context : le formulaire du projet réécrit
# `features` en entier, il effacerait une marque posée là
MARQUE = {"cafe": True}


def est_projet_du_cafe(project: Project) -> bool:
    return isinstance(project.ideation_context, dict) and bool(project.ideation_context.get("cafe"))


async def projet_du_cafe(db: AsyncSession, user_id: int, creer: bool = True) -> Optional[Project]:
    projets = (await db.execute(
        select(Project).where(Project.user_id == user_id, Project.name == NOM_PROJET)
    )).unique().scalars().all()
    for p in projets:
        if est_projet_du_cafe(p):
            return p
    if not creer:
        return None
    projet = Project(
        user_id=user_id, name=NOM_PROJET, description=DESCRIPTION_PROJET,
        type=ProjectType.PROFESSIONAL, status=ProjectStatus.ACTIVE,
        features={"code_gen": False, "veille": True, "git_auto": False},
        ideation_context=dict(MARQUE),
    )
    db.add(projet)
    await db.flush()
    logger.info(f"☕ Projet « {NOM_PROJET} » créé pour l'utilisateur {user_id}")
    return projet


async def veilles_du_cafe(db: AsyncSession, user_id: int) -> List[VeilleTopic]:
    projet = await projet_du_cafe(db, user_id, creer=False)
    if projet is None:
        return []
    return list((await db.execute(
        select(VeilleTopic).where(VeilleTopic.project_id == projet.id).order_by(VeilleTopic.cafe_jour, VeilleTopic.id)
    )).scalars().all())


def _verifier_jour(jour: int) -> int:
    if not isinstance(jour, int) or not 0 <= jour <= 6:
        raise ValueError("jour attendu entre 0 (lundi) et 6 (dimanche)")
    return jour


async def creer_veille(db: AsyncSession, user_id: int, nom: str, portee: VeilleScope,
                       mots_cles: List[str], jour: int, description: Optional[str] = None,
                       modele: Optional[str] = None) -> VeilleTopic:
    """Une veille du café, dont le premier passage est lancé tout de suite pour
    voir ce qu'elle ramène ; ensuite, une fois par semaine la veille de son jour."""
    nom, mots_cles = _nom_et_mots_cles(nom, mots_cles)
    projet = await projet_du_cafe(db, user_id)
    veille = VeilleTopic(
        project_id=projet.id, name=nom, scope=portee, description=(description or "")[:500] or None,
        keywords=mots_cles, scan_frequency="weekly", cafe_jour=_verifier_jour(jour), enabled=True,
        next_scan=datetime.utcnow(),
        refinement_history=[{"modele_du_cafe": modele}] if modele else [],
    )
    db.add(veille)
    await db.flush()
    return veille


def _nom_et_mots_cles(nom: str, mots_cles: List[str]):
    nom = (nom or "").strip()[:255]
    mots_cles = [m.strip() for m in mots_cles if m and m.strip()][:12]
    if not nom or not mots_cles:
        raise ValueError("une veille a besoin d'un nom et d'au moins un mot-clé")
    return nom, mots_cles


def modele_de(veille: VeilleTopic) -> Optional[str]:
    """La veille type d'origine : marquée à la création, sinon reconnue à son
    nom. La marque survit à un renommage (sinon le bouton la recréerait)."""
    for entree in veille.refinement_history or []:
        if isinstance(entree, dict) and entree.get("modele_du_cafe") in MODELES:
            return entree["modele_du_cafe"]
    return next((cle for cle, m in MODELES.items() if m["nom"] == veille.name), None)


def modifier_veille(veille: VeilleTopic, nom: Optional[str] = None, portee: Optional[VeilleScope] = None,
                    mots_cles: Optional[List[str]] = None, description: Optional[str] = None) -> None:
    """Nom, portée, mots-clés, description : mêmes règles qu'à la création."""
    if nom is not None or mots_cles is not None:
        veille.name, veille.keywords = _nom_et_mots_cles(
            veille.name if nom is None else nom, veille.keywords or [] if mots_cles is None else mots_cles)
    if portee is not None:
        veille.scope = portee
    if description is not None:
        veille.description = description.strip()[:500] or None


async def activer_modele(db: AsyncSession, user_id: int, cle: str) -> VeilleTopic:
    """Le bouton d'une veille type ; la réactive si elle existe déjà."""
    if cle not in MODELES:
        raise KeyError(cle)
    modele = MODELES[cle]
    for veille in await veilles_du_cafe(db, user_id):
        if modele_de(veille) == cle:
            # Déjà active : un second clic ne doit pas repousser son passage
            if not veille.enabled or veille.cafe_jour is None:
                veille.enabled = True
                if veille.cafe_jour is None:
                    veille.cafe_jour = modele["jour"]
                veille.next_scan = veille.calculate_next_scan()
            return veille
    return await creer_veille(
        db, user_id, modele["nom"], modele["portee"], modele["mots_cles"], modele["jour"],
        description=modele["description"], modele=cle,
    )


def changer_jour(veille: VeilleTopic, jour: int) -> None:
    veille.cafe_jour = _verifier_jour(jour)
    veille.next_scan = veille.calculate_next_scan()


# ------------------------------------------------------------- la revue --

async def en_preparation(db: AsyncSession, veilles: List[VeilleTopic]) -> List[int]:
    """Veilles dont un passage attend ou tourne."""
    if not veilles:
        return []
    return list((await db.execute(
        select(Task.veille_topic_id).where(
            Task.veille_topic_id.in_([v.id for v in veilles]),
            Task.status.in_([TaskStatus.READY, TaskStatus.GENERATING]),
        )
    )).scalars().all())


async def trouvailles(db: AsyncSession, veilles: List[VeilleTopic],
                      now: Optional[datetime] = None) -> List[VeilleResult]:
    """Les meilleures trouvailles de la semaine pour ces veilles, écartées exclues."""
    if not veilles:
        return []
    depuis = (now or datetime.now(timezone.utc)) - timedelta(days=FENETRE_JOURS)
    aujourd_hui = maintenant_paris(now).date()
    return [r for r in (await db.execute(
        select(VeilleResult).where(
            VeilleResult.topic_id.in_([v.id for v in veilles]),
            VeilleResult.found_at >= depuis,
            VeilleResult.status != VeilleResultStatus.DISMISSED,
        ).order_by(VeilleResult.relevance_score.desc(), VeilleResult.found_at.desc()).limit(MAX_TROUVAILLES * 3)
    )).scalars().all() if not perimee(r, aujourd_hui)][:MAX_TROUVAILLES]


# ------------------------------------------------------------ périmées --
# 10/12 : un appel d'offres clos depuis le 16/09 servi au café. La date limite
# n'est presque jamais enregistrée (4 trouvailles sur 499) : on lit aussi les
# dates écrites dans le titre et le résumé.

MOIS = {"janvier": 1, "février": 2, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6, "juillet": 7,
        "août": 8, "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11, "décembre": 12, "decembre": 12}
DATE_CHIFFRES = re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{4}|\d{2})\b")
DATE_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
DATE_LETTRES = re.compile(r"\b(\d{1,2})(?:er)?\s+(" + "|".join(MOIS) + r")\s+(\d{4})\b", re.IGNORECASE)
A_ECHEANCE = re.compile(r"appel|candidature|clôtur|clotur|date limite|avant le|jusqu.au|marché|consultation|subvention|résidence",
                        re.IGNORECASE)
TYPES_A_ECHEANCE = (VeilleResultType.FUNDING_OPPORTUNITY, VeilleResultType.CALL_FOR_PROPOSALS)


def dates_citees(texte: str) -> List[date]:
    sortie = []
    for j, m, a in DATE_CHIFFRES.findall(texte or ""):
        a = int(a) + (2000 if len(a) == 2 else 0)
        try:
            sortie.append(date(a, int(m), int(j)))
        except ValueError:
            pass
    for a, m, j in DATE_ISO.findall(texte or ""):
        try:
            sortie.append(date(int(a), int(m), int(j)))
        except ValueError:
            pass
    for j, mois, a in DATE_LETTRES.findall(texte or ""):
        try:
            sortie.append(date(int(a), MOIS[mois.lower()], int(j)))
        except ValueError:
            pass
    return sortie


def perimee(resultat: VeilleResult, aujourd_hui: date) -> bool:
    """Date limite passée ; ou, pour un appel / une candidature, toutes les
    dates qu'il cite sont passées (un appel d'offres publié en juillet est clos)."""
    if resultat.deadline is not None:
        return resultat.deadline.date() < aujourd_hui
    texte = " ".join(t for t in (resultat.title, resultat.ai_summary, resultat.description) if t)
    if resultat.result_type not in TYPES_A_ECHEANCE and not A_ECHEANCE.search(texte):
        return False
    dates = dates_citees(texte)
    return bool(dates) and max(dates) < aujourd_hui


async def pour_les_projets(db: AsyncSession, user_id: int, now: Optional[datetime] = None) -> List[Dict]:
    """Les nouvelles trouvailles des veilles de ses projets (3 derniers jours),
    2 par projet au plus, 6 en tout, avec depuis quand le projet dort."""
    now = now or datetime.now(timezone.utc)
    lignes = (await db.execute(
        select(VeilleResult, Project)
        .join(VeilleTopic, VeilleTopic.id == VeilleResult.topic_id)
        .join(Project, Project.id == VeilleTopic.project_id)
        .where(
            Project.user_id == user_id, Project.status.in_(STATUTS_DES_PROJETS),
            VeilleTopic.cafe_jour.is_(None),
            VeilleResult.found_at >= now - timedelta(days=FENETRE_PROJETS_JOURS),
            # gardée ou écartée : il a déjà tranché, elle ne revient pas
            VeilleResult.status.in_([VeilleResultStatus.NEW, VeilleResultStatus.READ]),
            VeilleResult.relevance_score >= PERTINENCE_PROJETS,
        )
        .order_by(VeilleResult.relevance_score.desc(), VeilleResult.found_at.desc())
        .limit(80)
    )).unique().all()
    choisis, par_projet = [], {}
    aujourd_hui = maintenant_paris(now).date()
    for resultat, projet in lignes:
        if est_projet_du_cafe(projet) or par_projet.get(projet.id, 0) >= PAR_PROJET or perimee(resultat, aujourd_hui):
            continue
        par_projet[projet.id] = par_projet.get(projet.id, 0) + 1
        choisis.append((resultat, projet))
        if len(choisis) >= MAX_POUR_PROJETS:
            break
    if not choisis:
        return []
    ids = list({p.id for _, p in choisis})
    activite = dict((await db.execute(
        select(Task.project_id, func.max(func.greatest(Task.created_at, func.coalesce(Task.completed_at, Task.created_at))))
        .where(Task.project_id.in_(ids)).group_by(Task.project_id)
    )).all())
    sortie = []
    for resultat, projet in choisis:
        derniere = max(d for d in (activite.get(projet.id), projet.updated_at, projet.created_at) if d is not None)
        sortie.append({"resultat": resultat, "projet": projet,
                       "jours_sans_activite": max(0, (now - derniere).days)})
    return sortie


def du_jour(veilles: List[VeilleTopic], aujourd_hui: date) -> List[VeilleTopic]:
    return [v for v in veilles if v.enabled and v.cafe_jour == aujourd_hui.weekday()]


# --------------------------------------------------------------- les idées --

class Idee(BaseModel):
    texte: str = Field(description="Une idée pour la journée, une phrase, concrète")
    projet_id: Optional[int] = Field(default=None, description="Id du projet qu'elle nourrit, ou null")

    @field_validator("texte")
    @classmethod
    def _court(cls, v: str) -> str:
        v = " ".join((v or "").split())
        if not v:
            raise ValueError("idée vide")
        return v[:300]


class Idees(BaseModel):
    idees: List[Idee] = Field(max_length=MAX_IDEES)

    @field_validator("idees", mode="before")
    @classmethod
    def _au_plus_trois(cls, v):
        return v[:MAX_IDEES] if isinstance(v, list) else v


SCHEMA_IDEES = Idees.model_json_schema()


def empreinte_trouvailles(resultats: List[VeilleResult]) -> str:
    return hashlib.sha256(",".join(str(r.id) for r in resultats).encode()).hexdigest()


def prompt_idees(resultats: List[VeilleResult], projets: List[Project],
                 pour: Optional[Dict[int, Project]] = None) -> str:
    pour = pour or {}
    lignes = [f"- {r.title} — {(r.ai_summary or r.description or '')[:240]}"
              + (f" (trouvé par la veille du projet #{pour[r.id].id} {pour[r.id].name})" if r.id in pour else "")
              for r in resultats]
    liste_projets = [f"- #{p.id} {p.name}" for p in projets]
    return f"""Tu prépares le café du matin d'un créateur (art numérique, design graphique, technologie).

TROUVAILLES DE SA VEILLE :
{chr(10).join(lignes)}

SES PROJETS EN COURS :
{chr(10).join(liste_projets) or "(aucun)"}

Propose de 1 à {MAX_IDEES} idées pour sa journée, tirées des trouvailles :
- chaque idée est une phrase concrète, faisable dans la journée (lire, noter, essayer, répondre à un appel) ;
- si une idée nourrit un de ses projets, donne son id dans projet_id (uniquement un id de la liste), sinon null ;
- une trouvaille de la veille d'un projet est souvent l'occasion de le relancer par un petit geste : profites-en ;
- n'invente rien qui ne soit pas dans les trouvailles ; mieux vaut une seule bonne idée que trois faibles ;
- tutoie-le, en français."""


async def idees_du_jour(db: AsyncSession, user_id: int, resultats: List[VeilleResult],
                        projets: List[Project], aujourd_hui: date,
                        client: Optional[Client] = None, pour: Optional[Dict[int, Project]] = None) -> List[Dict]:
    """1 à 3 idées, écrites une fois par jour et refaites seulement si les
    trouvailles changent. Le modèle rapide suffit : c'est un café, pas un rapport."""
    if not resultats:
        return []
    empreinte = empreinte_trouvailles(resultats)
    ligne = (await db.execute(
        select(CafeDuJour).where(CafeDuJour.user_id == user_id, CafeDuJour.jour == aujourd_hui)
    )).scalar_one_or_none()
    if ligne and ligne.empreinte == empreinte and ligne.idees is not None:
        return ligne.idees

    model = resolve_model(settings.OLLAMA_MODEL_PROMPT, "rapide")
    client = client or Client(host=settings.OLLAMA_HOST)
    messages = [{"role": "user", "content": prompt_idees(resultats, projets, pour)}]
    options = {"temperature": 0.4, **llm_limits(model, messages_tokens(messages), 600)}
    try:
        reponse = await asyncio.to_thread(
            client.chat, model=model, messages=messages, format=SCHEMA_IDEES, options=options, **think_kwargs(model)
        )
        log_llm_call("idées du café", model, options, reponse)
        from app.services.project_summary import _decoder
        idees = Idees.model_validate(_decoder(reponse["message"].get("content") or "")).idees
    except (ValueError, ValidationError, KeyError) as e:
        logger.warning(f"☕ Idées du café illisibles : {str(e)[:200]}")
        return ligne.idees if ligne and ligne.idees else []
    except Exception as e:  # Ollama éteint : le café se sert sans idées
        logger.warning(f"☕ Idées du café indisponibles : {e}")
        return ligne.idees if ligne and ligne.idees else []

    ids = {p.id for p in projets}
    sortie = [{"texte": i.texte, "projet_id": i.projet_id if i.projet_id in ids else None} for i in idees]
    if ligne is None:
        ligne = CafeDuJour(user_id=user_id, jour=aujourd_hui)
        db.add(ligne)
    ligne.empreinte, ligne.idees, ligne.modele = empreinte, sortie, model
    await db.commit()
    return sortie
