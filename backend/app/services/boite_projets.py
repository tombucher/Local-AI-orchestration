"""
La boîte Projets (retour de Tom, 13/12) : l'IA locale lit les fichiers du projet
dont il parle, au lieu de répondre « je n'ai pas accès à tes fichiers ».

Les garde-fous ne dépendent pas du modèle :
- le serveur tourne dans Docker et ne voit que le dossier partagé (PROJECTS_MOUNT) ;
  chaque chemin est revérifié pour rester dedans (project_folders.inside_mount) ;
- ici, on ne fait que LIRE ; l'écriture reste celle de Production/ (project_folders._exporter),
  qui n'écrase jamais un fichier retouché à la main et ne supprime rien ;
- rien ne s'exécute : l'IA écrit des scripts, Tom les lance ;
- tout ce qui est lu ou écrit est noté dans le journal du projet (Project.file_journal),
  affiché dans son onglet Production.
"""

import logging
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.project import Project, ProjectStatus
from app.services import project_folders as pf
from app.services.project_export import collect_project_files

logger = logging.getLogger(__name__)

BUDGET = 22000            # caractères de fichiers donnés au modèle (~6 000 jetons)
PAR_FICHIER = 5000        # un fichier long est coupé
LIGNES_DE_CODE = 60       # d'un fichier de code : l'en-tête, où sont l'usage et l'installation
MAX_LUS_SUR_DISQUE = 40
MAX_TAILLE_LUE = 200 * 1024
TEXTES = {".md", ".txt", ".markdown", ".csv", ".json", ".jsx", ".js", ".ts", ".py", ".html", ".css", ".yml", ".yaml"}
DOCUMENTS = {".md", ".txt", ".markdown"}
MAX_JOURNAL = 40
# Un fichier que la tâche nomme est donné en entier. 40 000 coupait le script de
# Tom (41 Ko, 1 162 lignes ; ~49 Ko numéroté) à la ligne 980 : la tâche en a conclu
# « fichier tronqué, pas de point d'entrée » — faux (13/12)
MAX_FICHIER_CITE = 120000
VIDES = {
    "projet", "projets", "pour", "avec", "dans", "sans", "mon", "mes", "les", "des", "une", "sur", "est",
    "faire", "fait", "nouveau", "nouvelle", "petit", "petite", "grand", "comment", "quoi", "tous", "tout",
}


# ------------------------------------------------------- de quel projet il parle --

def _sans_accents(texte: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texte.lower()) if not unicodedata.combining(c))


def _mots(texte: str) -> List[str]:
    return [m for m in re.findall(r"[a-z0-9]+", _sans_accents(texte)) if len(m) >= 4 and m not in VIDES]


def projets_evoques(texte: str, projets: Sequence[Project], maximum: int = 2) -> List[Project]:
    """Les projets dont le nom est cité dans `texte`, le plus net d'abord.

    Un mot du nom vaut d'autant plus qu'il est rare parmi les noms de ses projets
    (« microtypographie » désigne un projet, « script » plusieurs). « micro
    typographie » en deux mots se reconnaît aussi (texte sans espaces).
    """
    dits = set(_mots(texte))
    compact = re.sub(r"[^a-z0-9]", "", _sans_accents(texte))
    noms = {p.id: set(_mots(p.name)) for p in projets}
    frequence = {}
    for mots in noms.values():
        for m in mots:
            frequence[m] = frequence.get(m, 0) + 1
    scores = []
    for p in projets:
        score = sum(1 / frequence[m] for m in noms[p.id]
                    if m in dits or (len(m) >= 8 and m in compact))
        if score >= 1:
            scores.append((score, p))
    scores.sort(key=lambda sp: -sp[0])
    return [p for _, p in scores[:maximum]]


async def projets_de(db: AsyncSession, user_id: int) -> List[Project]:
    projets = (await db.execute(select(Project).where(
        Project.user_id == user_id, Project.status != ProjectStatus.ARCHIVED))).scalars().all()
    return [p for p in projets if not p.est_cafe]


# ------------------------------------------------------------------ où, quoi --

def dossier_du_projet(projet: Project) -> Optional[Path]:
    """Son dossier sur le Mac (vu depuis Docker), s'il en a un."""
    if not projet.source_path or not pf.mount_available():
        return None
    try:
        dossier = pf.inside_mount(projet.source_path).parent
    except ValueError:
        return None
    return dossier if dossier.is_dir() else None


async def emplacement(db: AsyncSession, projet: Project) -> str:
    """Où sont ses fichiers, en mots pour lui."""
    dossier = dossier_du_projet(projet)
    if dossier is not None:
        rel = pf.relative(dossier)
        return (f"Sur son Mac, dans le dossier du projet : {pf.display_path(rel)} ; ce que l'outil a produit "
                f"est recopié dans {pf.display_path(rel + '/' + pf.SORTIES)} (mis à jour tout seul).")
    racine = await pf.user_root(db, projet.user_id)
    ou = (f" ; ils arriveront alors dans {pf.display_path(pf.relative(racine))}/<nom du projet>/{pf.SORTIES}"
          if racine is not None else " (il doit d'abord choisir son dossier de projets dans Paramètres)")
    return ("Pas encore sur son Mac : ils ne sont que dans l'outil, onglet Production du projet, où il peut les "
            "ouvrir et les télécharger un par un ou en .zip. Le lien « Les écrire dans mon dossier de projets », "
            f"dans ce même onglet, les écrit sur son Mac{ou}.")


async def ou_trouver(db: AsyncSession, projet: Project, task_id: int) -> Optional[str]:
    """Où il retrouve ce qu'une tâche a produit, en mots pour lui (14/12 : la convocation
    préparée par le café était introuvable — rangée dans le projet « Le café »)."""
    fichiers = [f for f in (await collect_project_files(db, projet)).all if f.task_id == task_id]
    if not fichiers:
        return None
    dossier = dossier_du_projet(projet)
    if dossier is not None:
        return pf.display_path(f"{pf.relative(dossier)}/{pf.SORTIES}/{fichiers[0].path}")
    return f"projet « {projet.name} », onglet Production"


def _fichiers_sur_le_disque(dossier: Path) -> List[Path]:
    """Ce qu'il a lui-même mis dans le dossier du projet (Production/ vient de l'outil)."""
    trouves = []
    for chemin in sorted(dossier.rglob("*")):
        rel = chemin.relative_to(dossier)
        if any(part.startswith(".") or part == pf.SORTIES for part in rel.parts):
            continue
        if chemin.is_file():
            trouves.append(chemin)
        if len(trouves) >= MAX_LUS_SUR_DISQUE:
            break
    return trouves


def _deposes(projet: Project) -> Tuple[List[str], List[Tuple[str, str]]]:
    """Ce qu'il a déposé dans le dossier du projet : (liste lisible, [(nom, texte)])."""
    dossier = dossier_du_projet(projet)
    liste, textes = [], []
    if dossier is None:
        return liste, textes
    for chemin in _fichiers_sur_le_disque(dossier):
        rel = chemin.relative_to(dossier).as_posix()
        liste.append(f"- {rel} ({_taille(chemin.stat().st_size)})")
        if chemin.suffix.lower() in TEXTES and chemin.stat().st_size <= MAX_TAILLE_LUE:
            try:
                textes.append((f"{rel} (sur son Mac)", chemin.read_text(encoding="utf-8", errors="replace")))
            except OSError as e:
                logger.warning(f"📦 {chemin} illisible : {e}")
    return liste, textes


def _est_document(nom: str) -> bool:
    return Path(nom.split(" ")[0]).suffix.lower() in DOCUMENTS


def _remplir(ordre: List[Tuple[str, str]], budget: int) -> Tuple[List[str], List[str]]:
    lus, contenus, reste = [], [], budget
    for nom, texte in ordre:
        if reste < 400:
            break
        extrait = _coupe(texte, min(PAR_FICHIER, reste))
        contenus.append(f"=== {nom} ===\n{extrait}")
        lus.append(nom.split(" (")[0])
        reste -= len(extrait)
    return lus, contenus


def _coupe(texte: str, limite: int) -> str:
    texte = texte.strip()
    return texte if len(texte) <= limite else texte[:limite].rstrip() + "\n[… la suite est coupée]"


def _taille(n: int) -> str:
    return f"{n} o" if n < 1024 else f"{round(n / 1024)} Ko"


def _pertinence(question: str, nom: str, texte: str) -> int:
    """Combien de mots de sa question le fichier contient : « comment lancer le
    script » doit faire passer le document d'installation avant le référentiel
    (13/12 : coupé par le budget, c'était justement celui qui répondait)."""
    mots = set(_mots(question))
    if not mots:
        return 0
    contenu = set(_mots(nom + " " + texte))
    return sum(1 for m in mots if m in contenu or any(c.startswith(m[:6]) for c in contenu if len(m) >= 6))


async def lire_le_dossier(db: AsyncSession, projet: Project, budget: int = BUDGET,
                          question: str = "") -> Tuple[str, List[str]]:
    """Le dossier du projet tel qu'on le donne au modèle, et la liste des fichiers lus.
    `question` : ce qu'il demande, pour lire d'abord les fichiers qui en parlent."""
    produits = await collect_project_files(db, projet)
    lignes = [f"Où sont ses fichiers : {await emplacement(db, projet)}"]
    if produits.all:
        lignes.append("Fichiers produits par l'outil (onglet Production) :")
        lignes += [f"- {f.path} ({'code' if f.kind == 'code' else 'document'}, {_taille(len(f.content))}) "
                   f"— tâche « {f.task_title} »" for f in produits.all]
    else:
        lignes.append("L'outil n'a encore produit aucun fichier pour ce projet.")

    sur_le_disque, a_lire = _deposes(projet)
    if sur_le_disque:
        lignes.append("Dans le dossier du projet sur son Mac (hors Production) :")
        lignes += sur_le_disque

    # Le code dont il parle (« Ligne : 1066 … microtypographie-fr.jsx ») : les
    # lignes citées, numérotées. 14/12 : le café ne voyait que les 60 premières
    # et lui demandait « montre-moi les lignes 1060 à 1070 ».
    code = [(f.path, f.content) for f in produits.code]
    code += [(n, t) for n, t in a_lire if not _est_document(n)]
    cites = [(n, t) for n, t in code if est_cite(n.split(" (")[0], question)]
    if not cites and len(code) == 1 and _LIGNE_CITEE.search(question or ""):
        cites = code  # « ligne 285 du script » : il n'y en a qu'un
    lus_cites, noms_cites = [], {n for n, _ in cites}
    for nom, texte in cites:
        extrait, total = extrait_cite(texte, question)
        lignes.append(f"\n=== {nom.split(' (')[0]} — les lignes dont il parle, numérotées comme dans le fichier "
                      f"({total} lignes en tout ; sa copie peut différer s'il l'a retouchée) ===\n{extrait}")
        lus_cites.append(nom.split(" (")[0])
        budget -= len(extrait)

    # Les documents d'abord (c'est là qu'on explique), puis l'en-tête du code
    documents = [(f.path, f.content) for f in produits.documents]
    documents += [(n, t) for n, t in a_lire if _est_document(n)]
    ordre = sorted(documents, key=lambda nt: -_pertinence(question, *nt))   # stable : sinon l'ordre du projet
    ordre += [(n, t) for n, t in a_lire if not _est_document(n) and (n, t) not in cites]
    ordre += [(f.path + f" (les {LIGNES_DE_CODE} premières lignes)",
               "\n".join(f.content.splitlines()[:LIGNES_DE_CODE])) for f in produits.code
              if f.path not in noms_cites]
    lus, contenus = _remplir(ordre, max(budget, 4000))
    if contenus:
        lignes.append("\nCONTENU DES FICHIERS :")
        lignes += contenus
    return "\n".join(lignes), lus_cites + lus


# « Ligne : 1066 », « ligne 285 », « lignes 249 à 306 », « l.652 »
_LIGNE_CITEE = re.compile(r"\b(?:lignes?|l\.)\s*(?:n°\s*)?:?\s*(\d{1,5})(?:\s*(?:à|a|-|–|et)\s*(\d{1,5}))?",
                          re.IGNORECASE)
AUTOUR = 40                # lignes montrées de part et d'autre d'une ligne citée
MAX_EXTRAIT_CITE = 16000


def extrait_cite(texte: str, question: str) -> Tuple[str, int]:
    """Les lignes citées (± AUTOUR) et la fin du fichier (le point d'entrée), numérotées.

    Sans numéro de ligne : le début et la fin. Renvoie (extrait, nombre de lignes du fichier)."""
    lignes = texte.splitlines()
    total = len(lignes)
    plages = []
    for m in _LIGNE_CITEE.finditer(question or ""):
        a, b = sorted((int(m.group(1)), int(m.group(2) or m.group(1))))
        if 1 <= a <= total:
            plages.append((max(1, a - AUTOUR), min(total, b + AUTOUR)))
    if not plages:
        plages.append((1, min(total, 2 * AUTOUR)))
    plages.append((max(1, total - 15), total))
    fusion: List[Tuple[int, int]] = []
    for a, b in sorted(plages):
        if fusion and a <= fusion[-1][1] + 1:
            fusion[-1] = (fusion[-1][0], max(b, fusion[-1][1]))
        else:
            fusion.append((a, b))
    morceaux = ["\n".join(f"{i:>4} | {lignes[i - 1]}" for i in range(a, b + 1)) for a, b in fusion]
    extrait = "\n     … (lignes non montrées)\n".join(morceaux)
    if len(extrait) > MAX_EXTRAIT_CITE:
        extrait = extrait[:MAX_EXTRAIT_CITE].rstrip() + "\n     … (coupé pour la place)"
    return extrait, total


def est_cite(chemin: str, texte: str) -> bool:
    """La tâche nomme ce fichier (« Examiner le fichier microtypographie-fr.jsx actuel »)."""
    texte = (texte or "").lower()
    nom = chemin.rsplit("/", 1)[-1].lower()
    return chemin.lower() in texte or (len(nom) >= 5 and "." in nom and nom in texte)


def _numerote(texte: str) -> str:
    return "\n".join(f"{i:>4} | {ligne}" for i, ligne in enumerate(texte.splitlines(), 1))


async def fichiers_pour_une_tache(db: AsyncSession, task, projet: Project, avec_code: bool = True,
                                  budget: int = 10000, deja: Iterable[str] = ()) -> Tuple[str, List[str]]:
    """Les fichiers du projet pour une tâche qui s'exécute (« il faut que tout lise
    tout », 13/12) : documents des autres tâches, ce qu'il a déposé dans le dossier,
    et l'en-tête du code (sauf pour une tâche de code, qui a déjà tout le code par
    le plan de fichiers). Ni sa propre production ni celle de ses dépendances, déjà
    transmises par ailleurs ; les plus proches de la tâche d'abord."""
    from app.services.project_workspace import _dependency_ids
    exclues = set(await _dependency_ids(db, task.id)) | {task.id}
    produits = await collect_project_files(db, projet)
    _, deposes = _deposes(projet)
    objet = " ".join(filter(None, (task.title, task.description, task.llm_prompt)))
    documents = [(f.path, f.content) for f in produits.documents
                 if f.task_id not in exclues and (avec_code or f.kind != "veille")]
    documents += [(n, t) for n, t in deposes if _est_document(n)]
    ordre = sorted(documents, key=lambda nt: -_pertinence(objet, *nt))
    ordre += [(n, t) for n, t in deposes if not _est_document(n)]
    if avec_code:
        ordre += [(f.path + f" (les {LIGNES_DE_CODE} premières lignes)",
                   "\n".join(f.content.splitlines()[:LIGNES_DE_CODE]))
                  for f in produits.code if f.task_id not in exclues]
    # Les fichiers que la tâche nomme : EN ENTIER, d'abord, même produits par une
    # dépendance. 13/12 : « Analyser microtypographie-fr.jsx (erreur ligne 277) »
    # répondait « le fichier source n'a pas été fourni » — il n'en voyait que le début.
    deja = set(deja)
    cites = [(f.path, f.content, f.kind == "code") for f in produits.all
             if est_cite(f.path, objet) and f.path not in deja]
    cites += [(n, t, not _est_document(n)) for n, t in deposes if est_cite(n.split(" (")[0], objet)]
    noms_cites = {n.split(" (")[0] for n, _, _ in cites}
    entiers, lus_cites = [], []
    for nom, texte, code in cites:
        # Numéroté pour qui l'analyse (« ligne 277 ») ; pas pour une tâche de code, qui le réécrit
        corps = _numerote(texte) if code and avec_code else texte.strip()
        if len(corps) > MAX_FICHIER_CITE:
            total = len(texte.splitlines())
            corps = (corps[:MAX_FICHIER_CITE].rstrip() + f"\n[… COUPÉ ICI POUR LA PLACE : le vrai fichier continue, "
                     f"{total} lignes en tout. Ne conclus rien sur ce qui suit (fin, point d'entrée).]")
            entete = f"=== {nom} (nommé par la tâche : version actuelle, début seulement) ==="
        else:
            entete = f"=== {nom} (nommé par la tâche : version actuelle, EN ENTIER) ==="
        entiers.append(entete + "\n" + corps)
        lus_cites.append(nom.split(" (")[0])
    ordre = [(n, t) for n, t in ordre if n.split(" (")[0] not in noms_cites]
    lus, contenus = _remplir(ordre, budget)
    contenus, lus = entiers + contenus, lus_cites + lus
    if not contenus:
        return "", []
    return ("## Les fichiers du projet\n"
            "Ce que les autres tâches ont produit et ce qu'il a déposé dans le dossier du projet. "
            "Ils font foi pour ce qui est déjà décidé (règles, noms, structure, choix techniques) : "
            "reste cohérent avec eux. Un fichier que ta tâche nomme est donné en entier : c'est sa "
            "version actuelle, travaille sur son contenu exact, ne dis jamais qu'il te manque.\n\n"
            + "\n\n".join(contenus)), lus


# ------------------------------------------------------------------- journal --

def noter(projet: Project, qui: str, action: str, fichiers: Iterable[str], now: Optional[datetime] = None) -> None:
    """Ce que l'IA a lu ou écrit, en tête du journal du projet."""
    fichiers = list(dict.fromkeys(fichiers))
    if not fichiers:
        return
    entree = {"date": (now or datetime.now(timezone.utc)).isoformat(), "qui": qui, "action": action,
              "fichiers": fichiers[:30]}
    # Nouvelle liste : SQLAlchemy ne voit pas une modification sur place d'un JSON
    projet.file_journal = [entree, *(projet.file_journal or [])][:MAX_JOURNAL]
