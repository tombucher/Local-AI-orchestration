"""
Projets tenus dans des dossiers du Mac : un sous-dossier par projet, avec sa fiche .md.

    Mes projets/                 ← dossier choisi dans Paramètres
    ├── Tickets de veille/
    │   ├── tickets-de-veille.md ← la fiche du projet (lue, et cochée par l'outil)
    │   └── Production/          ← ce que l'outil a produit (code, documents, veilles)
    └── Calendrier de l'Avent/
        └── calendrier.md

Sens des échanges :
- fiche .md → outil : à chaque enregistrement, le projet et ses tâches suivent ;
- outil → fiche .md : seulement la case [x] d'une tâche terminée ;
- outil → Production/ : les fichiers produits, sans jamais écraser un fichier
  retouché à la main (on retient ce qu'on a écrit, voir MANIFESTE).

Le serveur tourne dans Docker : il ne voit que le dossier du Mac partagé avec lui
(PROJECTS_MOUNT, par défaut ~/Documents). Tous les chemins sont vérifiés pour
rester dedans.
"""

import hashlib
import json
import logging
import os
import posixpath
import re
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union
from zoneinfo import ZoneInfo

from sqlalchemy import delete, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.project import Project, ProjectStatus, ProjectType
from app.models.task import Task, TaskStatus, TaskType, task_dependencies
from app.models.task_log import TaskEventType, TaskLog
from app.models.user_settings import UserSettings
from app.models.veille_topic import VeilleScope, VeilleTopic
from app.services.maturity import MaturityService
from app.services.project_export import collect_project_files, safe_path
from app.services.project_markdown import (
    TacheAEcrire, cle_titre, cocher_tache, ecrire_description, ecrire_mots_cles, ecrire_projet,
    ecrire_reponse, lire_projet,
)

logger = logging.getLogger(__name__)

SORTIES = "Production"
MANIFESTE = ".orchestrateur.json"
ARCHIVES = "archives"  # dans Production/ : ce qui était sur le Mac avant une nouvelle version
MAX_TAILLE_FICHE = 512 * 1024
# Déposée par l'outil de compta dans le dossier d'un projet (services/compta.py)
FICHE_COMPTA = re.compile(r"^Compta (\d{4})\.md$")
NOMS_PREFERES = ("projet.md", "README.md", "readme.md")
MAX_FICHIERS_AFFICHES = 200


# ---------------------------------------------------------------- chemins --

def mount() -> Path:
    return Path(settings.PROJECTS_MOUNT)


def mount_available() -> bool:
    return mount().is_dir()


def display_path(rel: str = "") -> str:
    """Chemin tel que Tom le voit sur son Mac."""
    base = (settings.PROJECTS_MOUNT_DISPLAY or str(mount())).rstrip("/")
    return f"{base}/{rel}".rstrip("/") if rel else base


def inside_mount(rel: Optional[str]) -> Path:
    """Chemin absolu d'un dossier relatif au partage, refusé s'il en sort."""
    base = mount().resolve()
    cible = (base / (rel or "").strip("/")).resolve()
    if cible != base and base not in cible.parents:
        raise ValueError("Ce dossier est hors du dossier partagé avec l'outil.")
    return cible


def relative(path: Path) -> str:
    return path.resolve().relative_to(mount().resolve()).as_posix()


def _visible(p: Path) -> bool:
    return not p.name.startswith(".") and p.name != SORTIES


def pick_project_file(dossier: Path) -> Optional[Path]:
    """La fiche du projet : le .md au premier niveau du dossier.

    S'il y en a plusieurs : celui qui porte le nom du dossier, puis projet.md,
    README.md, sinon le premier par ordre alphabétique.
    """
    fiches = sorted(p for p in dossier.glob("*.md")
                    if p.is_file() and _visible(p) and not FICHE_COMPTA.match(p.name))
    if not fiches:
        return None
    for fiche in fiches:
        if fiche.stem.lower() == dossier.name.lower():
            return fiche
    for nom in NOMS_PREFERES:
        if (dossier / nom) in fiches:
            return dossier / nom
    return fiches[0]


def _sous_dossiers(dossier: Path) -> List[Path]:
    try:
        return sorted((p for p in dossier.iterdir() if p.is_dir() and _visible(p)),
                      key=lambda p: p.name.lower())
    except OSError:
        return []


def scan(racine: Path) -> List[Tuple[Path, Optional[str]]]:
    """Fiches des projets d'un dossier de projets, avec leur espace.

    Premier niveau : un dossier qui contient une fiche est un projet (sans
    espace) ; sinon c'est un espace, et ses sous-dossiers sont ses projets.
    Créer un dossier « Perso » suffit donc à créer l'espace Perso.
    """
    if not racine.is_dir():
        return []
    fiches: List[Tuple[Path, Optional[str]]] = []
    for dossier in _sous_dossiers(racine):
        fiche = pick_project_file(dossier)
        if fiche:
            fiches.append((fiche, None))
            continue
        for sous in _sous_dossiers(dossier):
            fiche = pick_project_file(sous)
            if fiche:
                fiches.append((fiche, dossier.name))
    return fiches


def list_spaces(racine: Path) -> List[str]:
    """Les espaces : dossiers du premier niveau qui ne sont pas des projets (même vides)."""
    if not racine.is_dir():
        return []
    return [d.name for d in _sous_dossiers(racine) if pick_project_file(d) is None]


def browse(rel: str = "") -> dict:
    """Sous-dossiers d'un dossier du partage, pour choisir le dossier de projets."""
    dossier = inside_mount(rel)
    if not dossier.is_dir():
        raise ValueError("Dossier introuvable.")
    rel_propre = relative(dossier) if dossier != mount().resolve() else ""
    enfants, fichiers = [], []
    for p in sorted(dossier.iterdir(), key=lambda x: x.name.lower()):
        if p.name.startswith("."):
            continue
        try:
            if p.is_dir():
                enfants.append({"name": p.name, "path": relative(p),
                                "is_project": pick_project_file(p) is not None})
            elif len(fichiers) < MAX_FICHIERS_AFFICHES:
                # Montrés pour se repérer : un dossier sans sous-dossier semblait vide
                fichiers.append({"name": p.name, "is_md": p.suffix.lower() == ".md"})
        except (PermissionError, ValueError, OSError):
            continue
    parent = None
    if rel_propre:
        parent = relative(dossier.parent) if dossier.parent != mount().resolve() else ""
    # Fil d'Ariane : du dossier partagé jusqu'ici, chaque étape cliquable
    etapes = [{"name": Path(display_path()).name or display_path(), "path": ""}]
    cumul = []
    for morceau in (rel_propre.split("/") if rel_propre else []):
        cumul.append(morceau)
        etapes.append({"name": morceau, "path": "/".join(cumul)})
    return {"path": rel_propre, "display": display_path(rel_propre), "parent": parent,
            "breadcrumb": etapes, "dirs": enfants, "files": fichiers}


def _existe(rel: str) -> bool:
    try:
        return inside_mount(rel).exists()
    except ValueError:
        return False


def _empreinte(texte: str) -> str:
    return hashlib.sha256(texte.encode("utf-8")).hexdigest()


# Le README que l'outil met dans le zip d'un projet (project_export._readme).
# Décompressé dans le dossier de projets, il était relu comme une fiche : ses
# « ## Code », « ## Documents et veilles »… devenaient des tâches (15/12).
_SIGNATURE_EXPORT = re.compile(
    r"^Exporté le \d{2}/\d{2}/\d{4} à \d{2}:\d{2} UTC depuis l'Orchestrateur IA\.$", re.M)


def est_export_de_l_outil(texte: str) -> bool:
    return bool(_SIGNATURE_EXPORT.search(texte))


def _couper(texte: Optional[str], limite: int) -> Optional[str]:
    """Texte ramené à la taille de sa colonne, coupé sur un mot et marqué « … »."""
    if not texte or len(texte) <= limite:
        return texte or None
    coupe = texte[:limite - 1]
    espace = coupe.rfind(" ")
    if espace > limite // 2:
        coupe = coupe[:espace]
    return coupe.rstrip() + "…"


def _ecrire_atomique(chemin: Path, contenu: Union[str, bytes]) -> None:
    """Écrit sans jamais laisser un fichier à moitié écrit (éditeur ouvert, iCloud…)."""
    chemin.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=chemin.parent, prefix=".orchestrateur-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(contenu.encode("utf-8") if isinstance(contenu, str) else contenu)
        os.replace(tmp, chemin)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def archiver(sortie: Path, rel: str, contenu: Union[str, bytes]) -> Path:
    """Range `contenu` (la version de `rel` qui était sur le Mac) dans Production/archives/,
    datée : « microtypographie-fr (2026-12-14 10h31).jsx ». Rien ne se perd."""
    dossier, nom = posixpath.split(rel)
    racine, ext = posixpath.splitext(nom)
    quand = datetime.now(ZoneInfo("Europe/Paris")).strftime("%Y-%m-%d %Hh%M")
    base = sortie / ARCHIVES / dossier
    garde, n = base / f"{racine} ({quand}){ext}", 2
    while garde.exists():
        garde, n = base / f"{racine} ({quand}) {n}{ext}", n + 1
    _ecrire_atomique(garde, contenu)
    return garde


# ------------------------------------------------------------ rapport --

@dataclass
class SyncReport:
    created: List[str] = field(default_factory=list)
    updated: List[str] = field(default_factory=list)
    checked: List[str] = field(default_factory=list)       # cases cochées dans les fiches
    exported: List[str] = field(default_factory=list)      # fichiers écrits dans Production/
    kept: List[str] = field(default_factory=list)          # retouchés à la main, non écrasés
    archived: List[str] = field(default_factory=list)      # version du Mac rangée dans Production/archives/
    moved: List[str] = field(default_factory=list)         # dossiers déplacés/renommés, retrouvés
    warnings: List[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return self.__dict__.copy()


# ------------------------------------------------------- fiche → outil --

def est_occurrence(t: Task) -> bool:
    """Tâche créée automatiquement par la récurrence d'une veille."""
    return bool((t.task_metadata or {}).get("occurrence_from_topic"))


def _md_tasks(tasks: List[Task]) -> Dict[str, Task]:
    return {(t.task_metadata or {}).get("md_key"): t for t in tasks
            if (t.task_metadata or {}).get("md_key") and t.status != TaskStatus.CANCELLED}


async def apply_markdown(
    db: AsyncSession, user_id: int, texte: str, *,
    project: Optional[Project] = None, fallback_name: str = "Nouveau projet",
    source_path: Optional[str] = None, report: Optional[SyncReport] = None,
) -> Project:
    """Crée ou met à jour un projet et ses tâches d'après sa fiche .md."""
    report = report or SyncReport()
    fiche = lire_projet(texte)
    nom = (fiche.titre or fallback_name).strip()[:255] or fallback_name
    report.warnings += [f"{nom} — {e}" for e in fiche.erreurs]
    maintenant = datetime.now(timezone.utc)

    if project is None:
        project = Project(user_id=user_id, name=nom, description=fiche.description or None,
                          type=ProjectType.PERSONAL, status=ProjectStatus.ACTIVE,
                          features={"code_gen": True, "veille": True, "git_auto": False},
                          source_path=source_path)
        db.add(project)
        await db.flush()
        report.created.append(nom)
    else:
        project.name = nom
        project.description = fiche.description or None
        report.updated.append(nom)

    existantes = _md_tasks((await db.execute(
        select(Task).where(Task.project_id == project.id)
    )).unique().scalars().all())

    par_cle: Dict[str, Task] = {}
    for t in fiche.taches:
        tache = existantes.pop(t.cle, None)
        if tache is None:
            tache = Task(
                project_id=project.id, title=t.titre[:255], description=t.description or None,
                task_type=t.task_type, priority=t.priorite, due_date=t.echeance,
                # Créée en attente : c'est Tom qui active ses tâches
                status=TaskStatus.COMPLETED if t.fait else TaskStatus.CREATED,
                completed_at=maintenant if t.fait else None,
                task_metadata={**t.metadata, "source": "md", "md_key": t.cle,
                               "md_done": t.fait, "md_checked": t.fait},
            )
            db.add(tache)
            await db.flush()
            db.add(TaskLog(task_id=tache.id, event_type=TaskEventType.CREATED, user_id=user_id,
                           details={"source": "fiche .md", "initial_status": tache.status.value}))
            if t.task_type == TaskType.VEILLE and not t.fait:
                await _lier_veille(db, project.id, tache, t.metadata)
        else:
            meta = dict(tache.task_metadata or {})
            tache.title = t.titre[:255]
            tache.description = t.description or None
            tache.priority = t.priorite
            tache.due_date = t.echeance
            if tache.status == TaskStatus.CREATED:
                tache.task_type = t.task_type
                meta.update(t.metadata)
            # Case cochée à la main dans la fiche → tâche terminée
            if t.fait and not meta.get("md_done") and tache.status not in (
                    TaskStatus.COMPLETED, TaskStatus.GENERATING):
                ancien = tache.status.value
                tache.status = TaskStatus.COMPLETED
                tache.completed_at = maintenant
                db.add(TaskLog(task_id=tache.id, event_type=TaskEventType.STATUS_CHANGED, user_id=user_id,
                               details={"source": "fiche .md", "old_status": ancien, "new_status": "completed"}))
            meta["md_done"] = t.fait
            meta["md_checked"] = meta.get("md_checked") or t.fait
            tache.task_metadata = meta
            # Mots-clés retouchés à la main dans la fiche → le sujet de veille suit
            if tache.veille_topic_id and t.metadata.get("keywords"):
                sujet = await db.get(VeilleTopic, tache.veille_topic_id)
                if sujet is not None and list(sujet.keywords or []) != t.metadata["keywords"]:
                    sujet.keywords = t.metadata["keywords"]
        # « Réponse : » écrite dans la fiche → réponse de la tâche
        if t.reponse and (tache.user_notes or "").strip() != t.reponse:
            tache.user_notes = t.reponse
        par_cle[t.cle] = tache

    # Retirée de la fiche : annulée si rien n'a encore été produit, sinon conservée
    for tache in existantes.values():
        if tache.status in (TaskStatus.CREATED, TaskStatus.READY) and not (
                (tache.generated_code or "").strip() or tache.radar_report):
            tache.status = TaskStatus.CANCELLED
            db.add(TaskLog(task_id=tache.id, event_type=TaskEventType.CANCELLED, user_id=user_id,
                           details={"source": "fiche .md", "reason": "retirée de la fiche"}))
        else:
            tache.task_metadata = {**(tache.task_metadata or {}), "md_removed": True}

    # « après: » → dépendances, entre tâches de la fiche seulement
    await db.flush()
    ids_fiche = [t.id for t in par_cle.values()]
    if ids_fiche:
        await db.execute(delete(task_dependencies).where(
            task_dependencies.c.task_id.in_(ids_fiche),
            task_dependencies.c.depends_on_id.in_(ids_fiche)))
        lignes = [{"task_id": par_cle[t.cle].id, "depends_on_id": par_cle[cle_dep].id}
                  for t in fiche.taches
                  for cle_dep in (cle_titre(a) for a in t.apres)
                  if cle_dep in par_cle and par_cle[cle_dep].id != par_cle[t.cle].id]
        if lignes:
            await db.execute(insert(task_dependencies), lignes)

    project.source_hash = _empreinte(texte)
    await db.flush()
    await MaturityService().update_project_maturity_score(project.id, db)
    return project


async def _lier_veille(db: AsyncSession, project_id: int, tache: Task, metadata: dict) -> None:
    """Comme à la création par l'API : une veille a besoin de son sujet de veille."""
    try:
        scope = VeilleScope(metadata.get("scope", "news"))
    except ValueError:
        scope = VeilleScope.NEWS
    frequence = metadata.get("frequency", "once")
    # description : String(500), la description d'une tâche n'a pas de limite
    topic = VeilleTopic(project_id=project_id, name=tache.title, scope=scope,
                        description=_couper(tache.description,
                                            VeilleTopic.__table__.c.description.type.length),
                        keywords=metadata.get("keywords", []),
                        excluded_keywords=[], scan_frequency=frequence, enabled=True)
    # Pas de date de passage : la récurrence démarre après la première
    # exécution, que l'utilisateur lance lui-même
    db.add(topic)
    await db.flush()
    tache.veille_topic_id = topic.id


# ------------------------------------------------------- outil → fiche --

async def _cocher_les_terminees(db: AsyncSession, project: Project, fiche: Path, report: SyncReport) -> None:
    taches = _md_tasks((await db.execute(
        select(Task).where(Task.project_id == project.id)
    )).unique().scalars().all())
    a_cocher = [t for t in taches.values()
                if t.status == TaskStatus.COMPLETED and not (t.task_metadata or {}).get("md_checked")]
    if not a_cocher:
        return

    texte = fiche.read_text(encoding="utf-8")  # relu juste avant d'écrire
    modifie = False
    for tache in a_cocher:
        nouveau = cocher_tache(texte, tache.title)
        if nouveau is not None:
            texte, modifie = nouveau, True
            report.checked.append(f"{project.name} — {tache.title}")
        # Cochée une fois pour toutes : si Tom la décoche, on ne recoche pas
        tache.task_metadata = {**(tache.task_metadata or {}), "md_checked": True, "md_done": True}
    if modifie:
        _ecrire_atomique(fiche, texte)
        project.source_hash = _empreinte(texte)


async def reporter_dans_la_fiche(
    db: AsyncSession, project: Project, *,
    reponses: Optional[Dict[str, Optional[str]]] = None,
    mots_cles: Optional[Dict[str, List[str]]] = None,
    description: Optional[str] = None,
) -> bool:
    """Retouche chirurgicale de la fiche : « Réponse : », « mots-clés: », description.

    Comme pour les cases cochées : on ne réécrit pas toute la fiche (elle peut
    avoir été retouchée à la main), on ne touche que les lignes concernées,
    et l'empreinte est mise à jour pour que la synchronisation ne relise pas
    notre propre écriture comme une modification de l'utilisateur.
    """
    if not project.source_path:
        return False
    try:
        fiche = inside_mount(project.source_path)
    except ValueError:
        return False
    if not fiche.is_file():
        return False
    texte = fiche.read_text(encoding="utf-8")
    nouveau = texte
    for titre, reponse in (reponses or {}).items():
        resultat = ecrire_reponse(nouveau, titre, reponse or "")
        if resultat is not None:
            nouveau = resultat
    for titre, mots in (mots_cles or {}).items():
        resultat = ecrire_mots_cles(nouveau, titre, mots)
        if resultat is not None:
            nouveau = resultat
    if description is not None:
        resultat = ecrire_description(nouveau, description)
        if resultat is not None:
            nouveau = resultat
    if nouveau == texte:
        return False
    _ecrire_atomique(fiche, nouveau)
    project.source_hash = _empreinte(nouveau)
    return True


# --------------------------------------------------- outil → Production --

SOURCE_DU_PDF = "#source"   # dans le manifeste : le texte dont ce PDF est tiré
VERSION_DU_PDF = "1"        # à changer quand la mise en page change


async def _exporter_les_pdf(db: AsyncSession, project: Project, sortie: Path, fichiers: list, manifeste: dict,
                            archives: List[str]) -> Tuple[List[str], bool]:
    """Les documents demandés en PDF (mise_en_page.py), à côté de leur .md, refaits quand
    le texte change. Un PDF qu'il a signé ou annoté sur son Mac n'est jamais perdu."""
    demandes = {t.id for t in (await db.execute(select(Task).where(Task.project_id == project.id))).unique().scalars()
                if (t.task_metadata or {}).get("pdf")}
    ecrits, gardes, change = [], set(), False

    def intact(rel: str, cible: Path) -> bool:
        return hashlib.sha256(cible.read_bytes()).hexdigest() == manifeste.get(rel)

    for f in fichiers:
        if f.task_id not in demandes or not f.path.endswith(".md"):
            continue
        from app.services.mise_en_page import fabriquer   # import circulaire sinon
        rel = f"{safe_path(f.path)[:-3]}.pdf"
        gardes.add(rel)
        cible, source = sortie / rel, f"{VERSION_DU_PDF}:{_empreinte(f.content)}"
        if cible.exists() and manifeste.get(rel + SOURCE_DU_PDF) == source:
            continue
        octets = await fabriquer(f.content)
        if octets is None:
            continue
        if cible.exists() and not intact(rel, cible):
            garde = archiver(sortie, rel, cible.read_bytes())
            archives.append(f"{SORTIES}/{garde.relative_to(sortie).as_posix()}")
        _ecrire_atomique(cible, octets)
        manifeste[rel], manifeste[rel + SOURCE_DU_PDF] = hashlib.sha256(octets).hexdigest(), source
        ecrits.append(f"{SORTIES}/{rel}")
        change = True
    # Renuméroté ou annulé : l'ancien PDF s'enlève (il se refait), sauf s'il y a touché
    for cle in [k for k in manifeste if k.endswith(SOURCE_DU_PDF) and k[:-len(SOURCE_DU_PDF)] not in gardes]:
        rel = cle[:-len(SOURCE_DU_PDF)]
        if (sortie / rel).exists() and intact(rel, sortie / rel):
            (sortie / rel).unlink()
        manifeste.pop(cle)
        manifeste.pop(rel, None)
        change = True
    return ecrits, change


async def _exporter(db: AsyncSession, project: Project, dossier: Path, report: SyncReport) -> None:
    fichiers = (await collect_project_files(db, project)).all
    if not fichiers:
        return
    sortie = dossier / SORTIES
    chemin_manifeste = sortie / MANIFESTE
    try:
        manifeste = json.loads(chemin_manifeste.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        manifeste = {}

    change = False
    ecrits, archives = [], []
    for f in fichiers:
        rel = safe_path(f.path)
        if not rel:
            continue
        cible = (sortie / rel).resolve()
        if sortie.resolve() not in cible.parents:
            continue
        voulu = _empreinte(f.content)
        if cible.exists():
            texte = cible.read_text(encoding="utf-8", errors="replace")
            actuel = _empreinte(texte)
            if actuel == voulu:
                continue
            if actuel != manifeste.get(rel):
                # Modifié sur le Mac depuis notre dernière écriture. L'outil n'a rien
                # de nouveau : on laisse la retouche. Il a une nouvelle version : celle
                # du Mac part dans archives/ et la nouvelle prend sa place (14/12 : la
                # tâche 635 n'arrivait jamais dans Production, l'ancien script y restait).
                if manifeste.get(rel) == voulu:
                    continue
                garde = archiver(sortie, rel, texte)
                report.archived.append(f"{project.name} — {rel}")
                archives.append(f"{SORTIES}/{garde.relative_to(sortie).as_posix()}")
        _ecrire_atomique(cible, f.content)
        manifeste[rel] = voulu
        manifeste.pop(f"{rel}#signale", None)  # ancien marqueur « retouché, signalé »
        report.exported.append(f"{project.name} — {rel}")
        ecrits.append(f"{SORTIES}/{rel}")
        change = True
    # Ce que l'outil avait écrit et qui n'a plus lieu d'être (14/12 : le numéro devant
    # un document change quand une tâche s'ajoute — « 03-convocation… » devenait
    # « 04-convocation… » et les deux restaient). Intact depuis notre écriture : rangé
    # dans archives/. Retouché sur le Mac : on n'y touche pas.
    actuels = {safe_path(f.path) for f in fichiers}
    for rel in [k for k in manifeste if "#" not in k and k not in actuels and f"{k}{SOURCE_DU_PDF}" not in manifeste]:
        perime = (sortie / rel).resolve()
        if sortie.resolve() not in perime.parents:
            continue
        if not perime.exists():
            manifeste.pop(rel)
            change = True
            continue
        texte = perime.read_text(encoding="utf-8", errors="replace")
        if _empreinte(texte) != manifeste[rel]:
            continue
        garde = archiver(sortie, rel, texte)
        perime.unlink()
        manifeste.pop(rel)
        report.archived.append(f"{project.name} — {rel}")
        archives.append(f"{SORTIES}/{garde.relative_to(sortie).as_posix()}")
        change = True
    pdf_ecrits, pdf_change = await _exporter_les_pdf(db, project, sortie, fichiers, manifeste, archives)
    ecrits += pdf_ecrits
    change = change or pdf_change
    if archives and not ecrits:
        from app.services.boite_projets import noter
        noter(project, "l'outil", "a rangé dans archives des fichiers remplacés", archives)
    if ecrits:
        from app.services.boite_projets import noter  # import circulaire sinon
        if archives:
            noter(project, "l'outil", "a rangé dans archives", archives)
        noter(project, "l'outil", "a écrit sur ton Mac", ecrits)
    if change:
        _ecrire_atomique(chemin_manifeste, json.dumps(manifeste, ensure_ascii=False, indent=1))


# ------------------------------------------------------------- cycle --

async def user_root(db: AsyncSession, user_id: int) -> Optional[Path]:
    reglages = (await db.execute(
        select(UserSettings).where(UserSettings.user_id == user_id))).scalars().first()
    if not reglages or not reglages.projects_folder or not mount_available():
        return None
    try:
        return inside_mount(reglages.projects_folder)
    except ValueError:
        return None


async def sync_user(db: AsyncSession, user_id: int) -> SyncReport:
    """Un passage complet : fiches → outil, cases cochées, Production/."""
    report = SyncReport()
    racine = await user_root(db, user_id)
    if racine is None:
        return report

    fiches = scan(racine)
    # Projets dont la fiche a disparu de son chemin : déplacés ou renommés dans
    # le Finder (changement d'espace…). On les retrouve plutôt que d'en créer un double.
    presentes = {relative(f) for f, _ in fiches}
    orphelins = [p for p in (await db.execute(select(Project).where(
        Project.user_id == user_id, Project.source_path.isnot(None)))).scalars().all()
        if p.source_path not in presentes and not _existe(p.source_path)]

    for fiche, espace in fiches:
        rel = relative(fiche)
        try:
            if fiche.stat().st_size > MAX_TAILLE_FICHE:
                report.warnings.append(f"{rel} : fiche trop volumineuse, ignorée.")
                continue
            texte = fiche.read_text(encoding="utf-8", errors="replace")
            if est_export_de_l_outil(texte):
                report.warnings.append(
                    f"{rel} : README d'un zip exporté par l'outil, pas une fiche de projet — ignoré.")
                continue
            empreinte = _empreinte(texte)
            projet = (await db.execute(select(Project).where(
                Project.user_id == user_id, Project.source_path == rel))).scalars().first()
            if projet is None:
                projet = next((p for p in orphelins if p.source_hash == empreinte), None) or next(
                    (p for p in orphelins if Path(p.source_path).parent.name == fiche.parent.name), None)
                if projet is not None:
                    orphelins.remove(projet)
                    report.moved.append(f"{projet.name} → {rel}")
                    projet.source_path = rel
            if projet is None or projet.source_hash != empreinte:
                projet = await apply_markdown(db, user_id, texte, project=projet,
                                              fallback_name=fiche.parent.name,
                                              source_path=rel, report=report)
            if projet.space != espace:
                projet.space = espace
            await _cocher_les_terminees(db, projet, fiche, report)
            await _exporter(db, projet, fiche.parent, report)
            await db.commit()
            # Fichier ajouté ou modifié dans le dossier : le résumé du projet sera revu
            from app.services.project_summary import fichiers_recents, noter_dossier
            noter_dossier(projet.id, fichiers_recents(fiche.parent, {fiche}))
        except Exception as e:
            await db.rollback()
            logger.error(f"📁 Synchronisation de {rel} en échec : {e}", exc_info=True)
            report.warnings.append(f"{rel} : {e}")
    return report


def _nom_de_dossier(nom: str) -> str:
    """Nom de dossier sûr sur macOS, lisible (accents et espaces conservés)."""
    propre = re.sub(r'[/\\:*?"<>|\x00-\x1f]', "-", nom).strip(" .")
    return propre[:80] or "Nouveau projet"


async def import_markdown_file(db: AsyncSession, user_id: int, filename: str, texte: str) -> Project:
    """Fiche déposée dans l'outil.

    Avec un dossier de projets : elle y devient un dossier-projet, puis se
    synchronise comme les autres. Sans : le projet est créé directement.
    """
    fiche = lire_projet(texte)
    nom = (fiche.titre or Path(filename).stem or "Nouveau projet").strip()
    racine = await user_root(db, user_id)
    if racine is None:
        projet = await apply_markdown(db, user_id, texte, fallback_name=nom)
        await db.commit()
        return projet

    base = _nom_de_dossier(nom)
    dossier, n = racine / base, 2
    while dossier.exists():  # ne jamais écrire dans un dossier existant
        dossier, n = racine / f"{base} {n}", n + 1
    nom_fiche = _nom_de_dossier(Path(filename).stem or base) + ".md"
    _ecrire_atomique(dossier / nom_fiche, texte)
    rel = relative(dossier / nom_fiche)
    projet = await apply_markdown(db, user_id, texte, fallback_name=nom, source_path=rel)
    await db.commit()
    return projet


# --------------------------------------------- outil → fiche, sur demande --

class FicheModifiee(Exception):
    """La fiche a changé sur le disque depuis la dernière synchronisation."""


class SansDossier(Exception):
    """Aucun dossier de projets n'est choisi."""


async def write_project_markdown(db: AsyncSession, user_id: int, project: Project,
                                 force: bool = False) -> dict:
    """Écrit (ou réécrit) la fiche d'un projet d'après ce qui est dans l'outil.

    Sans fiche : crée son dossier dans le dossier de projets. Avec fiche :
    la remplace — sauf si elle a été modifiée depuis la dernière
    synchronisation (FicheModifiee), pour ne pas perdre ce qui y a été écrit.
    """
    racine = await user_root(db, user_id)
    if racine is None and not project.source_path:
        raise SansDossier("Choisis d'abord un dossier de projets dans Paramètres.")

    # Les occurrences d'une veille (créées par le planificateur) restent hors
    # de la fiche : celle-ci décrit le plan, la ligne « type: veille » y suffit,
    # et leurs résultats sont dans Production/. Les y écrire empilait des blocs
    # « Veille — … (3) (2) » à chaque occurrence.
    taches = [t for t in (await db.execute(
        select(Task).where(Task.project_id == project.id).order_by(Task.id)
    )).unique().scalars().all()
        if t.status != TaskStatus.CANCELLED and not est_occurrence(t)]

    # Titres uniques : c'est par eux que fiche et tâches se retrouvent
    vus: Dict[str, int] = {}
    for t in taches:
        cle = cle_titre(t.title)
        if cle in vus:
            vus[cle] += 1
            t.title = f"{t.title} ({vus[cle]})"[:255]
        else:
            vus[cle] = 1

    ids = {t.id: t for t in taches}
    deps: Dict[int, List[str]] = {}
    for tache_id, dep_id in (await db.execute(
        select(task_dependencies.c.task_id, task_dependencies.c.depends_on_id)
        .where(task_dependencies.c.task_id.in_(list(ids)))
    )).all():
        if dep_id in ids:
            deps.setdefault(tache_id, []).append(ids[dep_id].title)

    sujets = {v.id: v for v in (await db.execute(
        select(VeilleTopic).where(VeilleTopic.project_id == project.id))).scalars().all()}

    a_ecrire = []
    for t in taches:
        meta = t.task_metadata or {}
        # Le sujet de veille fait foi : ses mots-clés évoluent (affinage, réponses),
        # ceux copiés dans la tâche à sa création non
        mots = (sujets[t.veille_topic_id].keywords if t.veille_topic_id in sujets else None) \
            or meta.get("keywords") or []
        if t.veille_topic_id in sujets and "scope" not in meta:
            meta = {**meta, "scope": sujets[t.veille_topic_id].scope.value}
        a_ecrire.append(TacheAEcrire(
            titre=t.title, fait=t.status == TaskStatus.COMPLETED, task_type=t.task_type,
            metadata=meta, description=t.description or "", echeance=t.due_date,
            apres=deps.get(t.id, []), priorite=t.priority,
            mots_cles=[m for m in mots if isinstance(m, str)] if t.task_type in (
                TaskType.VEILLE, TaskType.FUNDING_SEARCH) else [],
            reponse=t.user_notes or "",
        ))
    texte = ecrire_projet(project.name, project.description, a_ecrire)

    creation = not project.source_path
    if creation:
        base = _nom_de_dossier(project.name)
        parent = racine / _nom_de_dossier(project.space) if project.space else racine
        dossier, n = parent / base, 2
        while dossier.exists():  # ne jamais écrire dans un dossier existant
            dossier, n = parent / f"{base} {n}", n + 1
        fiche = dossier / f"{base}.md"
    else:
        fiche = inside_mount(project.source_path)
        if fiche.exists() and not force:
            actuel = fiche.read_text(encoding="utf-8", errors="replace")
            if _empreinte(actuel) != project.source_hash:
                raise FicheModifiee(
                    "La fiche a été modifiée depuis la dernière synchronisation : "
                    "la réécrire effacerait ces changements.")

    _ecrire_atomique(fiche, texte)

    for t in taches:
        fait = t.status == TaskStatus.COMPLETED
        meta = {k: v for k, v in (t.task_metadata or {}).items() if k != "md_removed"}
        t.task_metadata = {**meta, "source": "md", "md_key": cle_titre(t.title),
                           "md_done": fait, "md_checked": fait}
    project.source_path = relative(fiche)
    project.source_hash = _empreinte(texte)

    rapport = SyncReport()
    await _exporter(db, project, fiche.parent, rapport)
    await db.commit()
    return {"created": creation, "path": project.source_path,
            "display": display_path(project.source_path), "exported": len(rapport.exported)}
