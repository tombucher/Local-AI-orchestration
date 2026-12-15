"""
Résumé de projet écrit par le modèle local (lot 1 de l'assistant du matin).

L'assistant choisira demain un projet pour Tom à partir de ces résumés : ils
doivent être justes. Un projet par appel, réponse contrainte par un schéma JSON
puis revalidée ici. Le modèle n'invente rien : ce que les sources ne disent pas
va dans « ce qui manque », et la question la plus utile sert à le combler.

Sources : le carnet du projet (`build_project_memory`), ses tâches ouvertes, sa
fiche .md et les fichiers de son dossier modifiés récemment. Leur empreinte dit
quand le résumé est à refaire. Refait seulement quand le projet change (voir
« À la modification ») : plus de passage sur tous les projets toutes les 15 min.
"""

import asyncio
import hashlib
import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Literal, Optional, Set

from ollama import Client
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.project import Project, ProjectStatus
from app.models.project_document import ProjectDocument
from app.models.project_summary import ProjectSummary
from app.models.task import Task, TaskStatus, task_dependencies
from app.models.user_settings import UserSettings
from app.services.model_registry import (
    llm_limits, log_llm_call, messages_tokens, resolve_model, think_kwargs,
)
from app.services.project_memory import build_project_memory

logger = logging.getLogger(__name__)

# Projets résumés : ceux sur lesquels on travaille (ni archivés, ni en pause,
# ni encore en idéation)
STATUTS_RESUMES = (ProjectStatus.ACTIVE, ProjectStatus.PLANNING)

DUREES = ("15 min", "1 h", "demi-journée")
MAX_FICHE = 8000
MAX_FICHIERS_RECENTS = 12
PROFONDEUR_DOSSIER = 3
SORTIE = 1500
# Après un échec, on attend avant de réessayer de lui-même (Ollama éteint…)
PAUSE_APRES_ECHEC_S = 3600

ETATS_FERMES = (TaskStatus.COMPLETED, TaskStatus.CANCELLED)


class ResumeProjet(BaseModel):
    """Le résumé tel que le modèle doit le rendre (schéma imposé à Ollama)."""

    etat: str = Field(description="Où en est le projet, en une ou deux phrases")
    blocage: Optional[str] = Field(None, description="Ce qui bloque, ou null si rien ne bloque")
    prochain_geste: str = Field(description="Le prochain geste concret, faisable en une séance")
    tache_id: Optional[int] = Field(None, description="Id de la tâche ouverte concernée, ou null")
    duree: Literal["15 min", "1 h", "demi-journée"] = Field(description="Durée du prochain geste seulement")
    qui: Literal["toi", "ia"] = Field(description="« ia » si le modèle local peut faire ce geste, sinon « toi »")
    ia_peut_preparer: Optional[str] = Field(None, description="Ce que l'IA peut préparer pour aider, ou null")
    manques: List[str] = Field(default_factory=list, description="Ce qui manque dans la fiche pour avancer")
    question: Optional[str] = Field(None, description="LA question la plus utile, réponse en une phrase, ou null")

    @field_validator("etat", "prochain_geste")
    @classmethod
    def _non_vide(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("champ vide")
        return v

    @field_validator("blocage", "ia_peut_preparer", "question")
    @classmethod
    def _vide_vers_null(cls, v: Optional[str]) -> Optional[str]:
        v = (v or "").strip()
        return None if not v or v.lower() in ("null", "aucun", "aucune", "rien", "néant") else v

    @field_validator("manques")
    @classmethod
    def _manques(cls, v: List[str]) -> List[str]:
        return [m.strip() for m in v if m and m.strip()][:6]


SCHEMA = ResumeProjet.model_json_schema()


# ------------------------------------------------------------------ sources --

def _fiche(project: Project) -> Optional[Path]:
    from app.services.project_folders import inside_mount
    if not project.source_path:
        return None
    try:
        chemin = inside_mount(project.source_path)
    except ValueError:
        return None
    return chemin if chemin.is_file() else None


def fichiers_recents(dossier: Path, exclus: Set[Path]) -> List[str]:
    """Les fichiers du dossier modifiés le plus récemment, avec leur date.

    Indice d'activité que la base ignore : Tom travaille aussi hors de l'outil.
    Le dossier Production/ (écrit par l'outil) et les fichiers cachés sont ignorés.
    """
    from app.services.project_folders import SORTIES
    trouves = []
    # os.walk sans descendre dans Production/ ni les dossiers cachés : la synchro
    # appelle ceci toutes les 30 s pour chaque projet (voir noter_dossier)
    for racine, dossiers, fichiers in os.walk(dossier):
        rel = Path(racine).relative_to(dossier).parts
        dossiers[:] = [d for d in dossiers if not d.startswith(".")
                       and not (not rel and d == SORTIES) and len(rel) + 1 < PROFONDEUR_DOSSIER]
        for nom in fichiers:
            chemin = Path(racine) / nom
            if nom.startswith(".") or chemin in exclus or not chemin.is_file():
                continue
            try:
                trouves.append((chemin.stat().st_mtime, "/".join(rel + (nom,))))
            except OSError:
                continue
    trouves.sort(reverse=True)
    return [f"{nom} — modifié le {datetime.fromtimestamp(t):%d/%m/%Y}"
            for t, nom in trouves[:MAX_FICHIERS_RECENTS]]


async def _taches_ouvertes(db: AsyncSession, project: Project) -> List[Task]:
    return list((await db.execute(
        select(Task).where(Task.project_id == project.id, Task.status.notin_(ETATS_FERMES)).order_by(Task.id)
    )).unique().scalars().all())


async def sources_du_projet(db: AsyncSession, project: Project) -> str:
    """Tout ce que le modèle sait du projet, en texte. Stable d'un jour à l'autre
    si rien ne change (pas de date du jour ici) : son empreinte sert de repère."""
    memoire = await build_project_memory(db, project)
    parties = ["### Carnet du projet", memoire.brief]

    ouvertes = await _taches_ouvertes(db, project)
    terminees = (await db.execute(
        select(Task.completed_at).where(Task.project_id == project.id, Task.status == TaskStatus.COMPLETED)
        .order_by(Task.completed_at.desc()).limit(1)
    )).scalar()
    lignes = ["", "### Tâches ouvertes"]
    if ouvertes:
        ids = [t.id for t in ouvertes]
        bloquantes: Dict[int, List[int]] = {}
        for tache_id, dep_id, dep_statut in (await db.execute(
            select(task_dependencies.c.task_id, task_dependencies.c.depends_on_id, Task.status)
            .join(Task, Task.id == task_dependencies.c.depends_on_id)
            .where(task_dependencies.c.task_id.in_(ids))
            .order_by(task_dependencies.c.task_id, task_dependencies.c.depends_on_id)
        )).all():
            if dep_statut not in ETATS_FERMES:
                bloquantes.setdefault(tache_id, []).append(dep_id)
        for t in ouvertes:
            details = [t.status.value.lower(), t.priority.value, t.task_type.value]
            if t.due_date:
                details.append(f"échéance {t.due_date:%d/%m/%Y}")
            if t.id in bloquantes:
                details.append("attend les tâches " + ", ".join(f"#{i}" for i in bloquantes[t.id]))
            lignes.append(f"- #{t.id} {t.title} ({', '.join(details)})")
            if t.description:
                resume_tache = re.sub(r"\s+", " ", t.description).strip()[:300]
                lignes.append(f"  {resume_tache}")
    else:
        lignes.append("Aucune.")
    if terminees:
        lignes.append(f"Dernière tâche terminée le {terminees:%d/%m/%Y}.")
    parties.append("\n".join(lignes))

    fiche = _fiche(project)
    if fiche is not None:
        texte = fiche.read_text(encoding="utf-8", errors="replace")
        coupe = "\n… (suite coupée)" if len(texte) > MAX_FICHE else ""
        parties += ["", f"### Fiche {fiche.name}", texte[:MAX_FICHE] + coupe]
        recents = fichiers_recents(fiche.parent, {fiche})
        parties += ["", "### Fichiers du dossier, les plus récents d'abord"]
        parties.append("\n".join(f"- {r}" for r in recents) if recents else "Aucun autre fichier.")
    else:
        parties += ["", "### Fiche", "Ce projet n'a pas de fiche .md."]
    return "\n".join(parties)


# À augmenter quand la consigne ou le schéma change : tous les résumés sont refaits
VERSION_CONSIGNE = 2


def empreinte(sources: str) -> str:
    return hashlib.sha256(f"v{VERSION_CONSIGNE}\n{sources}".encode("utf-8")).hexdigest()


# ------------------------------------------------------------------- modèle --

def prompt_resume(project: Project, sources: str, aujourd_hui: datetime) -> str:
    return f"""Tu tiens le carnet d'un atelier. Résume le projet « {project.name} » pour la personne qui y travaille, à partir des SOURCES ci-dessous et d'elles seules. Nous sommes le {aujourd_hui:%d/%m/%Y}.

SOURCES
{sources}

CE QUE TU RENDS (JSON, en français, phrases courtes et concrètes) :
- etat : où en est le projet, en une ou deux phrases (ce qui est fait, ce qui reste).
- blocage : ce qui empêche d'avancer (tâche qui en attend une autre, décision non prise, information manquante), ou null.
- prochain_geste : UN geste concret, faisable en une séance, qui fait avancer le projet. Pas « continuer le projet ».
- tache_id : le numéro de la tâche ouverte que ce geste fait avancer (un des #numéros listés), ou null.
- duree : la durée de CE geste, pas de toute la tâche : "15 min", "1 h" ou "demi-journée".
- qui : "ia" si le modèle local peut faire ce geste lui-même (écrire du code, un texte, une recherche, une veille) ; "toi" s'il faut une personne (décider, fabriquer, contacter, tester en vrai).
- ia_peut_preparer : ce que l'IA peut préparer pour aider ce geste (un brouillon, une recherche, un plan), ou null.
- manques : les informations absentes des sources dont on aurait besoin pour avancer. Tout ce que la fiche marque « À préciser », « À compléter » ou « à définir » y figure.
- question : LA question la plus utile pour combler un manque : UNE seule chose demandée, à laquelle on répond en une phrase. Pas « Qui rédige le bulletin, et à quelle fréquence paraît-il ? » mais « Qui rédige le bulletin aujourd'hui ? ». null si rien ne manque.

RÈGLES :
- N'invente rien : chaque fait vient des sources. Une information absente va dans « manques », jamais dans un autre champ.
- Si le projet est en sommeil (rien de récent), dis-le dans etat et propose un geste de reprise simple.
- Tutoie la personne. Pas de titre ni de commentaire hors du JSON."""


def _decoder(contenu: str) -> dict:
    contenu = re.sub(r"<think>.*?</think>", "", contenu or "", flags=re.DOTALL).strip()
    contenu = re.sub(r"^```(?:json)?\s*|\s*```$", "", contenu)
    try:
        return json.loads(contenu)
    except json.JSONDecodeError:
        debut, fin = contenu.find("{"), contenu.rfind("}")
        if debut >= 0 and fin > debut:
            return json.loads(contenu[debut:fin + 1])
        raise


async def modele_des_resumes(db: AsyncSession, user_id: int) -> str:
    """Le réglage « Résumés » de l'utilisateur, sinon son modèle d'analyse."""
    reglages = (await db.execute(
        select(UserSettings).where(UserSettings.user_id == user_id)
    )).scalar_one_or_none()
    prefere = None
    if reglages is not None:
        prefere = reglages.ollama_model_summary or reglages.ollama_model_analysis
    return resolve_model(prefere, "résumé de projet")


async def resumer(project: Project, sources: str, model: str, client: Optional[Client] = None) -> ResumeProjet:
    """Un appel au modèle, réponse contrainte par le schéma ; une seconde chance
    si la réponse ne le respecte pas."""
    client = client or Client(host=settings.OLLAMA_HOST)
    messages = [{"role": "user", "content": prompt_resume(project, sources, datetime.now())}]
    derniere_erreur: Optional[Exception] = None
    for essai in range(2):
        options = {"temperature": 0.2, **llm_limits(model, messages_tokens(messages), SORTIE)}
        reponse = await asyncio.to_thread(
            client.chat, model=model, messages=messages, format=SCHEMA, options=options, **think_kwargs(model)
        )
        if log_llm_call(f"résumé projet {project.id}", model, options, reponse) == "length":
            logger.warning(f"✂️ Résumé du projet {project.id} coupé par la limite de longueur")
        contenu = reponse["message"].get("content") or ""
        try:
            return ResumeProjet.model_validate(_decoder(contenu))
        except (ValueError, ValidationError) as e:
            derniere_erreur = e
            logger.warning(f"Résumé du projet {project.id} illisible (essai {essai + 1}) : {str(e)[:200]}")
    raise ValueError(f"réponse du modèle hors schéma : {str(derniere_erreur)[:300]}")


def verifier(resume: ResumeProjet, ouvertes: List[Task]) -> ResumeProjet:
    """Ce que le code peut vérifier : la tâche citée existe et est ouverte."""
    if resume.tache_id is not None and resume.tache_id not in {t.id for t in ouvertes}:
        resume = resume.model_copy(update={"tache_id": None})
    return resume


# --------------------------------------------------------------- stockage --

_en_cours: Set[int] = set()


def en_cours(project_id: int) -> bool:
    return project_id in _en_cours


async def resume_de(db: AsyncSession, project_id: int) -> Optional[ProjectSummary]:
    return (await db.execute(
        select(ProjectSummary).where(ProjectSummary.project_id == project_id)
    )).scalar_one_or_none()


async def rafraichir(db: AsyncSession, project: Project, force: bool = False,
                     client: Optional[Client] = None) -> Optional[ProjectSummary]:
    """Refait le résumé si ses sources ont changé (ou si `force`).

    Renvoie la ligne mise à jour, ou None si le résumé était déjà à jour.
    Un échec est enregistré dans `erreur` ; le résumé précédent reste.
    """
    sources = await sources_du_projet(db, project)
    signe = empreinte(sources)
    ligne = await resume_de(db, project.id)
    if ligne is not None and not force and ligne.empreinte == signe and ligne.contenu:
        return None
    if ligne is None:
        ligne = ProjectSummary(project_id=project.id)
        db.add(ligne)

    model = await modele_des_resumes(db, project.user_id)
    _en_cours.add(project.id)
    debut = time.monotonic()
    try:
        resume = verifier(await resumer(project, sources, model, client), await _taches_ouvertes(db, project))
        ligne.contenu = resume.model_dump()
        ligne.empreinte = signe
        ligne.erreur = None
        logger.info(f"📝 Résumé du projet {project.id} ({project.name}) écrit par {model}")
    except Exception as e:
        # Empreinte laissée telle quelle : le planificateur réessaiera, après une pause
        ligne.erreur = str(e)[:500] or e.__class__.__name__
        logger.error(f"❌ Résumé du projet {project.id} impossible : {ligne.erreur}")
    finally:
        _en_cours.discard(project.id)
    ligne.modele = model
    ligne.duree_s = int(time.monotonic() - debut)
    ligne.updated_at = datetime.now(timezone.utc)
    await db.commit()
    return ligne


async def projets_a_resumer(db: AsyncSession, user_id: Optional[int] = None) -> List[Project]:
    """Projets en cours, ceux sans résumé d'abord, puis les plus anciens."""
    requete = select(Project).where(Project.status.in_(STATUTS_RESUMES))
    if user_id is not None:
        requete = requete.where(Project.user_id == user_id)
    from app.services.cafe import est_projet_du_cafe
    projets = [p for p in (await db.execute(requete.order_by(Project.id))).unique().scalars().all()
               if not est_projet_du_cafe(p)]
    lignes = {l.project_id: l for l in (await db.execute(
        select(ProjectSummary).where(ProjectSummary.project_id.in_([p.id for p in projets]))
    )).scalars().all()}
    maintenant = datetime.now(timezone.utc)

    def a_attendre(p: Project) -> bool:
        ligne = lignes.get(p.id)
        return bool(ligne and ligne.erreur and ligne.updated_at
                    and (maintenant - ligne.updated_at).total_seconds() < PAUSE_APRES_ECHEC_S)

    def ordre(p: Project):
        ligne = lignes.get(p.id)
        return (ligne is not None and ligne.contenu is not None, ligne.updated_at if ligne else maintenant)

    return sorted((p for p in projets if not a_attendre(p)), key=ordre)


# ------------------------------------------------------- à la modification --
# 15/12, Tom : « l'outil analyse toutes les 15 min tous les projets, ça va pas du
# tout ». Un résumé n'est plus refait que quand son projet change : création,
# tâche ajoutée, modifiée ou terminée, document ajouté, fiche ou fichiers du
# dossier modifiés. Les enregistrements en base signalent les projets touchés ;
# on attend que ça se calme (une analyse crée dix tâches d'un coup) et qu'aucune
# génération ne tourne, puis l'empreinte dit s'il faut vraiment appeler le modèle.

DELAI_CALME_S = 90
_a_refaire: Dict[int, float] = {}          # projet → dernier changement (monotonic)
_dossiers: Dict[int, List[str]] = {}        # projet → fichiers récents vus par la synchro
_boucle: Optional[asyncio.Task] = None
_reveil: Optional[asyncio.Event] = None
_loop: Optional[asyncio.AbstractEventLoop] = None


def marquer(*project_ids: Optional[int]) -> None:
    """Ces projets ont changé : leur résumé sera revu. Sans effet tant que
    `demarrer` n'a pas été appelé (tests, scripts)."""
    if _loop is None or _reveil is None or _loop.is_closed():
        return
    ids = [pid for pid in project_ids if pid]
    if not ids:
        return
    maintenant = time.monotonic()
    for pid in ids:
        _a_refaire[pid] = maintenant
    _loop.call_soon_threadsafe(_reveil.set)


def noter_dossier(project_id: int, recents: List[str]) -> None:
    """Appelé par la synchro des dossiers : un fichier ajouté ou modifié dans le
    dossier du projet (hors Production/) est une modification du projet."""
    avant = _dossiers.get(project_id)
    _dossiers[project_id] = recents
    if avant is not None and avant != recents:
        marquer(project_id)


def _projets_touches(session: Session) -> Set[int]:
    ids: Set[int] = set()
    for obj in session.new | session.deleted:
        ids.add(_projet_de(obj))
    for obj in session.dirty:
        if session.is_modified(obj, include_collections=False):
            ids.add(_projet_de(obj))
    ids.discard(None)
    return ids


def _projet_de(obj) -> Optional[int]:
    if isinstance(obj, Project):
        return obj.id
    if isinstance(obj, (Task, ProjectDocument)):
        return obj.project_id
    return None


def _apres_ecriture(session: Session, _flush_context) -> None:
    if _loop is not None:
        session.info.setdefault("resumes_a_revoir", set()).update(_projets_touches(session))


def _apres_commit(session: Session) -> None:
    ids = session.info.pop("resumes_a_revoir", None)
    if ids:
        marquer(*ids)


def _apres_annulation(session: Session) -> None:
    session.info.pop("resumes_a_revoir", None)


if not event.contains(Session, "after_flush", _apres_ecriture):
    event.listen(Session, "after_flush", _apres_ecriture)
    event.listen(Session, "after_commit", _apres_commit)
    event.listen(Session, "after_rollback", _apres_annulation)


async def revoir(db: AsyncSession, ids: List[int]) -> int:
    """Revoit le résumé de ces projets ; le modèle n'est appelé que si leurs
    sources ont changé. S'arrête si une génération démarre (les autres attendent)."""
    from app.services.cafe import est_projet_du_cafe
    from app.services.occupation import generation_en_cours

    faits = 0
    for i, pid in enumerate(ids):
        if await generation_en_cours(db):
            for reste in ids[i:]:
                _a_refaire.setdefault(reste, time.monotonic())
            break
        projet = await db.get(Project, pid)
        if (projet is None or projet.status not in STATUTS_RESUMES
                or est_projet_du_cafe(projet) or en_cours(pid)):
            continue
        if await rafraichir(db, projet) is not None:
            faits += 1
    return faits


async def _projets_sans_resume(db: AsyncSession) -> List[int]:
    return [p.id for p in await projets_a_resumer(db) if await resume_de(db, p.id) is None]


async def _tourner() -> None:
    from app.core.database import AsyncSessionLocal
    from app.services.occupation import generation_en_cours

    # Au démarrage : seulement les projets qui n'ont pas encore de résumé
    try:
        async with AsyncSessionLocal() as db:
            marquer(*await _projets_sans_resume(db))
    except Exception as e:
        logger.error(f"❌ Résumés de projet (démarrage) : {e}", exc_info=True)

    while True:
        await _reveil.wait()
        _reveil.clear()
        while _a_refaire:
            reste = DELAI_CALME_S - (time.monotonic() - max(_a_refaire.values()))
            if reste > 0:
                await asyncio.sleep(reste)
                continue
            try:
                async with AsyncSessionLocal() as db:
                    if await generation_en_cours(db):
                        await asyncio.sleep(DELAI_CALME_S)
                        continue
                    ids = sorted(_a_refaire)
                    _a_refaire.clear()
                    faits = await revoir(db, ids)
                if faits:
                    logger.info(f"📝 {faits} résumé(s) de projet refait(s) après modification")
            except Exception as e:
                logger.error(f"❌ Résumés de projet : {e}", exc_info=True)
                await asyncio.sleep(DELAI_CALME_S)


def demarrer() -> None:
    """Lancé avec le planificateur : les résumés suivent les modifications."""
    global _boucle, _reveil, _loop
    if _boucle is not None and not _boucle.done():
        return
    _loop = asyncio.get_running_loop()
    _reveil = asyncio.Event()
    _boucle = _loop.create_task(_tourner())


def arreter() -> None:
    global _boucle, _loop, _reveil
    if _boucle is not None:
        _boucle.cancel()
    _boucle = _loop = _reveil = None
    _a_refaire.clear()
    _dossiers.clear()
