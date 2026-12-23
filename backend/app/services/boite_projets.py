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

import html
import io
import json
import logging
import re
import unicodedata
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.project import Project, ProjectStatus
from app.services import project_folders as pf
from app.services.pages_web import lire_les_pages
from app.services.project_export import collect_project_files

logger = logging.getLogger(__name__)

BUDGET = 22000            # caractères de fichiers donnés au modèle (~6 000 jetons)
PAR_FICHIER = 5000        # un fichier long est coupé
LIGNES_DE_CODE = 60       # d'un fichier de code : l'en-tête, où sont l'usage et l'installation
MAX_LUS_SUR_DISQUE = 40
MAX_TAILLE_LUE = 200 * 1024
TEXTES = {".md", ".txt", ".markdown", ".csv", ".json", ".jsx", ".js", ".ts", ".py", ".html", ".css", ".yml", ".yaml"}
DOCUMENTS = {".md", ".txt", ".markdown", ".pdf", ".docx"}
PDF = ".pdf"
DOCX = ".docx"   # 16/12 : les contrats du projet CPIE, en Word
MAX_TAILLE_PDF = 30 * 1024 * 1024
MAX_PAGES_PDF = 80
PAR_FICHIER_DEJA_LA = 20000   # un document déposé qui semble être celui demandé : lu plus longuement
MAX_JOURNAL = 40
# Un fichier que la tâche nomme est donné en entier. 40 000 coupait le script de
# Tom (41 Ko, 1 162 lignes ; ~49 Ko numéroté) à la ligne 980 : la tâche en a conclu
# « fichier tronqué, pas de point d'entrée » — faux (13/12)
MAX_FICHIER_CITE = 120000
VIDES = {
    "projet", "projets", "pour", "avec", "dans", "sans", "mon", "mes", "les", "des", "une", "sur", "est",
    "faire", "fait", "nouveau", "nouvelle", "petit", "petite", "grand", "comment", "quoi", "tous", "tout",
    # 23/12 : « où nous en sommes » ouvrait le dossier du bulletin « Par Cheux Nous »
    "nous", "vous", "elle", "elles", "leur", "leurs", "notre", "votre", "cette", "cela", "ceux", "celle", "toute",
    "toutes", "mais", "donc", "alors", "ainsi", "plus", "moins", "tres", "bien", "vraiment", "encore", "deja",
    "aussi", "comme", "quand", "point", "sommes", "suis", "etre", "sont", "etait", "sera", "serait", "avoir",
    "avons", "avez", "peux", "peut", "veux", "voudrais", "souhaite", "souhaiterais", "souhaiterai", "dois", "doit",
    "faut", "aujourd", "demain", "matin", "soir", "journee", "semaine", "chose", "choses", "entre", "vers", "chez",
    "apres", "avant", "depuis", "pendant", "situation", "souviens",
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


def _sujets(texte: str) -> set:
    """Les mots d'un texte ; « AG » et « assemblée générale » sont le même sujet."""
    mots = set(_mots(texte))
    if re.search(r"\bAG\b", texte or "") or re.search(r"\bassemblee\s+generale\b", _sans_accents(texte or "")):
        mots |= {"ag:assemblee", "ag:generale"}
    return mots - {"assemblee", "generale"}


async def projet_par_le_contenu(db: AsyncSession, texte: str, projets: Sequence[Project]) -> List[Project]:
    """Le projet dont il parle sans le nommer (23/12 : « faire le point sur mon
    assemblée générale » ne citait pas « Administratif », et le café répondait sans
    avoir ouvert le dossier). Au moins deux mots de sa phrase, rares chez ses autres
    projets, dans la description ou les tâches d'un seul ; sinon rien."""
    from app.models.task import Task
    dits = _sujets(texte)
    if not dits or not projets:
        return []
    corpus = {p.id: _sujets(f"{p.name} {p.description or ''}") for p in projets}
    for pid, titre, description in (await db.execute(
            select(Task.project_id, Task.title, Task.description).where(Task.project_id.in_(list(corpus))))).all():
        corpus[pid] |= _sujets(f"{titre} {description or ''}")
    rares = {m for m in dits if 0 < sum(1 for c in corpus.values() if m in c) <= 2}
    scores = sorted(((len(rares & corpus[p.id]), p) for p in projets), key=lambda sp: -sp[0])
    if scores[0][0] < 2 or (len(scores) > 1 and scores[1][0] == scores[0][0]):
        return []
    return [scores[0][1]]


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


def _ecrits_par_l_outil(dossier: Path) -> set:
    """Les fichiers de Production/ que l'outil a écrits (son manifeste)."""
    try:
        return set(json.loads((dossier / pf.SORTIES / pf.MANIFESTE).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return set()


def _fichiers_sur_le_disque(dossier: Path) -> List[Path]:
    """Ce qu'il a lui-même mis dans le dossier du projet. Production/ vient surtout
    de l'outil, mais il y dépose aussi ses documents (15/12 : les PDF de l'AG dans
    Production/documents, jamais lus) : on y prend ce que l'outil n'a pas écrit,
    hors archives/."""
    trouves = []
    outil = _ecrits_par_l_outil(dossier)
    for chemin in sorted(dossier.rglob("*")):
        rel = chemin.relative_to(dossier)
        if any(part.startswith(".") for part in rel.parts):
            continue
        if rel.parts[0] == pf.SORTIES:
            dans_sorties = Path(*rel.parts[1:]).as_posix() if len(rel.parts) > 1 else ""
            if not dans_sorties or dans_sorties in outil or dans_sorties.split("/")[0] == pf.ARCHIVES:
                continue
        if chemin.is_file():
            trouves.append(chemin)
        if len(trouves) >= MAX_LUS_SUR_DISQUE:
            break
    return trouves


_PDF_LUS: dict = {}
# Les ligatures « ti » mal codées de certains PDF (« prestaOons », « ma4ères », 15/12 ;
# « LocaGons », « subvenNons », 23/12)
_LIGATURE_TI = re.compile(r"(?<=[a-zàâçéèêëîïôûù])[O43NG](?=[a-zàâçéèêëîïôûù])")


_MONTANT_SEUL = re.compile(r"^\s*-?\d[\d\s\u00a0\u202f]*(?:,\d+)?\s*€?\s*$")
_POSTE_DE_DROITE = re.compile(r"^\s*7\d\s*-")


def _page_de_comptes(page) -> Optional[str]:
    """Un compte ou un budget en deux colonnes (charges à gauche, produits à droite) :
    chaque colonne à la suite. None si ce n'en est pas un.

    23/12 : lues ligne à ligne, les colonnes se mélangeaient (« 618 - Documentation
    (Détailler...) 4 000 € » : ces 4 000 € sont ceux de la Région), et l'outil
    demandait quel organisme avait versé la ligne « Documentation »."""
    morceaux = []   # (texte, x, y)

    def visiter(texte, cm, tm, police, taille):
        if texte and texte.strip():
            morceaux.append((texte.strip("\n"), tm[4] * cm[0] + tm[5] * cm[2] + cm[4],
                             tm[4] * cm[1] + tm[5] * cm[3] + cm[5]))
    entier = page.extract_text(visitor_text=visiter) or ""
    if not ("CHARGES" in entier and "PRODUITS" in entier):
        return None
    haut = next((y for t, _, y in morceaux if t.strip().startswith("CHARGES")), None)
    droite = [x for t, x, _ in morceaux if _POSTE_DE_DROITE.match(t)]
    gauche = [x for t, x, _ in morceaux if re.match(r"^\s*6\d\s*-", t)]
    if haut is None or len(droite) < 3 or len(gauche) < 3 or min(droite) - max(gauche) < 20:
        return None   # colonnes soudées par le PDF : on garde la lecture ordinaire
    limite = min(droite) - 2
    bas = min((y for t, _, y in morceaux if t.strip().startswith("TOTAL DES")), default=None)

    def lignes(choisis):
        rangs: List[List] = []
        for t, x, y in choisis:
            rang = next((r for r in rangs if abs(r[0] - y) <= 4), None)
            if rang is None:
                rangs.append([y, t])
                continue
            colle = " " if (_MONTANT_SEUL.match(t) and len(t.strip()) > 1) or "€" in rang[1][-2:] or re.match(r"^\d{2,4} -", t) else ""
            rang[1] += colle + t
        return [r[1].strip() for r in sorted(rangs, key=lambda r: -r[0]) if r[1].strip()]

    corps = [(t, x, y) for t, x, y in morceaux if y <= haut + 4 and (bas is None or y >= bas - 4)]
    avant = lignes([m for m in morceaux if m[2] > haut + 4])
    apres = lignes([m for m in morceaux if bas is not None and m[2] < bas - 4])
    return "\n".join([*avant, "", "COLONNE DES CHARGES", *lignes([m for m in corps if m[1] < limite]),
                      "", "COLONNE DES PRODUITS", *lignes([m for m in corps if m[1] >= limite]), "", *apres])


def _pdf_en_texte(source) -> Optional[str]:
    """Le texte d'un PDF (chemin ou flux d'octets). None si illisible ou sans texte."""
    try:
        import pypdf
        logging.getLogger("pypdf").setLevel(logging.ERROR)
        lecteur = pypdf.PdfReader(source)
        pages = [(_page_de_comptes(p) or p.extract_text() or "") for p in lecteur.pages[:MAX_PAGES_PDF]]
        brut = unicodedata.normalize("NFKC", "\n".join(pages))
        brut = _LIGATURE_TI.sub("ti", brut)
        brut = re.sub(r"[ \t]+", " ", brut)
        brut = re.sub(r"\n\s*\n+", "\n\n", brut).strip()
        if len(brut) < 20:   # en dessous : un scan, sans texte
            return None
        if len(lecteur.pages) > MAX_PAGES_PDF:
            brut += f"\n[… {len(lecteur.pages) - MAX_PAGES_PDF} pages de plus non lues]"
        return brut
    except Exception as e:   # PDF abîmé, chiffré…
        logger.warning(f"📦 PDF illisible : {str(e)[:120]}")
        return None


def _docx_en_texte(source) -> Optional[str]:
    """Le texte d'un document Word (.docx : un zip dont word/document.xml porte le
    texte), paragraphe par paragraphe, cellules de tableau comprises. Sans dépendance."""
    try:
        with zipfile.ZipFile(source) as archive:
            xml = archive.read("word/document.xml").decode("utf-8", errors="replace")
    except Exception as e:   # pas un .docx, fichier abîmé
        logger.warning(f"📦 Word illisible : {str(e)[:120]}")
        return None
    paragraphes = []
    for bloc in re.split(r"</w:p>", xml):
        bloc = re.sub(r"<w:tab/>", "\t", bloc)
        bloc = re.sub(r"<w:br/>", "\n", bloc)
        morceaux = re.findall(r"<w:t(?:\s[^>]*)?>([^<]*)</w:t>|(\t|\n)", bloc)
        ligne = "".join(t or sep for t, sep in morceaux).strip()
        if ligne:
            paragraphes.append(html.unescape(ligne))
    texte = "\n".join(paragraphes).strip()
    return texte or None


def texte_d_octets(nom: str, octets: bytes) -> Optional[str]:
    """Le texte d'un PDF ou d'un Word téléversé (None si illisible)."""
    suffixe = Path(nom).suffix.lower()
    if suffixe == PDF:
        return _pdf_en_texte(io.BytesIO(octets))
    if suffixe == DOCX:
        return _docx_en_texte(io.BytesIO(octets))
    return None


def texte_d_un_pdf(chemin: Path) -> Optional[str]:
    """Le texte d'un PDF ou d'un Word du dossier, mis en cache tant que le fichier
    ne change pas. None si illisible ou sans texte (un scan)."""
    try:
        etat = chemin.stat()
    except OSError:
        return None
    cle = (str(chemin), etat.st_mtime, etat.st_size)
    if cle in _PDF_LUS:
        return _PDF_LUS[cle]
    texte = None
    if etat.st_size <= MAX_TAILLE_PDF:
        lire = _docx_en_texte if chemin.suffix.lower() == DOCX else _pdf_en_texte
        texte = lire(str(chemin))
    _PDF_LUS[cle] = texte
    return texte


def lire_fichier(chemin: Path) -> Optional[str]:
    """Le texte d'un fichier déposé : texte brut, ou texte d'un PDF ou d'un Word."""
    suffixe = chemin.suffix.lower()
    if suffixe in (PDF, DOCX):
        return texte_d_un_pdf(chemin)
    if suffixe in TEXTES and chemin.stat().st_size <= MAX_TAILLE_LUE:
        try:
            return chemin.read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            logger.warning(f"📦 {chemin} illisible : {e}")
    return None


def _cles(texte: str) -> List[str]:
    """Les mots qui comptent, années courtes comprises (« Budget prévisionnel 26 »)."""
    return [m for m in re.findall(r"[a-z0-9]+", _sans_accents(texte))
            if (m.isdigit() and len(m) >= 2) or (len(m) >= 4 and m not in VIDES)]


def _meme_mot(m: str, contenu: set) -> bool:
    if m.isdigit():   # « 25 » = « 2025 »
        return any(c.isdigit() and (c == m or (len(m) == 2 and len(c) == 4 and c.endswith(m))
                                    or (len(c) == 2 and len(m) == 4 and m.endswith(c))) for c in contenu)
    return m in contenu or (len(m) >= 6 and any(c.startswith(m[:6]) for c in contenu if len(c) >= 6))


_MORCEAUX = re.compile(r"[.;:!?\n—–()\[\]*]|,\s|\s-\s")
# « en calquant la structure du rapport d'activité 2024 existant » : une source, pas la demande
_SOURCE = re.compile(r"\b(existante?s?|exemples?|modeles?|calqu\w*|inspir\w*|a partir|base sur|"
                     r"comme reference|precedente?s?|ancienne?s?)\b")


def semble_etre(demande: str, nom: str) -> bool:
    """Le fichier déposé porte le nom de ce qui est demandé (« rapport activites
    2025.pdf » quand on demande le rapport d'activité 2025). Morceau de phrase par
    morceau de phrase : ses années y sont toutes, ses autres mots aussi (un seul
    peut manquer s'il en a trois ou plus : « Budget prévisionnel 26 Composer »), et
    le morceau ne le présente pas comme une source (« existant », « modèle »…)."""
    cles = _cles(Path(nom.split(" (")[0]).stem)
    if len(cles) < 2:
        return False
    annees = [m for m in cles if m.isdigit()]
    mots = [m for m in cles if not m.isdigit()]
    for morceau in _MORCEAUX.split(demande or ""):
        if _SOURCE.search(_sans_accents(morceau)):
            continue
        contenu = set(_cles(morceau))
        manquants = sum(1 for m in mots if not _meme_mot(m, contenu))
        if all(_meme_mot(a, contenu) for a in annees) and manquants <= (1 if len(cles) >= 3 else 0) \
                and len(cles) - manquants >= 2:
            return True
    return False


def deja_la(demande: str, deposes: Sequence[Tuple[str, str]]) -> List[str]:
    """Les documents qu'il a déjà déposés et qui semblent être ce qu'il demande."""
    return [n.split(" (")[0] for n, _ in deposes if _est_document(n) and semble_etre(demande, n)]


def note_deja_la(noms: Sequence[str]) -> str:
    if not noms:
        return ""
    # 15/12 : « travaille à partir de ce qu'il a déjà, mets-le au format demandé »
    # lui a fait recopier tout le rapport d'activité 2025 déposé en PDF — Tom :
    # « il ne s'est pas rendu compte que le compte rendu 2025 existait déjà ».
    un = len(noms) == 1
    liste = ", ".join(f"`{n}`" for n in noms)
    return (f"ATTENTION — DÉJÀ LÀ : Tom a déjà déposé {liste} dans le dossier du projet, et "
            f"{'il semble' if un else 'ils semblent'} correspondre à ce qu'il demande "
            f"({'son' if un else 'leur'} contenu est plus bas ; un PDF déposé est en général la version "
            "finie, mise en page). La demande a pu être écrite avant qu'il le dépose : le canevas ou la "
            "trame demandés alors n'ont plus lieu d'être. Donc :\n"
            "1. Commence ta réponse en le lui disant, une phrase par fichier, avec son nom : ce document est "
            "déjà fait.\n"
            f"2. NE {'LE' if un else 'LES'} RÉÉCRIS PAS et ne {'le' if un else 'les'} recopie pas : ni "
            "canevas, ni trame, ni nouvelle version. Seule exception : sa demande ou ses remarques disent "
            "en toutes lettres de le refaire, de le corriger ou de le mettre à jour — pars alors de ce "
            "fichier et dis ce que tu as changé.\n"
            "3. Consacre ta réponse à ce qui manque vraiment : reprends un par un les points demandés (ou "
            "l'ordre du jour), dis pour chacun s'il est déjà couvert et par quel fichier, et ne produis "
            "que ce qui ne l'est pas.")


def fichiers_deposes(projet: Project) -> Tuple[Optional[str], List[dict]]:
    """Pour l'onglet Documents : le dossier du projet (en mots pour lui) et ce qu'il y a
    déposé, avec ce que l'outil en lit (16/12 : ses PDF et ses contrats Word étaient
    dans le dossier, l'onglet Documents restait vide)."""
    dossier = dossier_du_projet(projet)
    if dossier is None:
        return None, []
    fiche = Path(projet.source_path or "").name
    fichiers = []
    for chemin in _fichiers_sur_le_disque(dossier):
        rel = chemin.relative_to(dossier).as_posix()
        if rel == fiche:
            continue   # la fiche du projet elle-même
        lisible = chemin.suffix.lower() in DOCUMENTS or chemin.suffix.lower() in TEXTES
        texte = lire_fichier(chemin) if lisible else None
        fichiers.append({"chemin": rel, "taille": chemin.stat().st_size,
                         "lu": texte is not None, "caracteres": len(texte or "")})
    return pf.display_path(pf.relative(dossier)), fichiers


def _deposes(projet: Project) -> Tuple[List[str], List[Tuple[str, str]]]:
    """Ce qu'il a déposé dans le dossier du projet : (liste lisible, [(nom, texte)])."""
    dossier = dossier_du_projet(projet)
    liste, textes = [], []
    if dossier is None:
        return liste, textes
    for chemin in _fichiers_sur_le_disque(dossier):
        rel = chemin.relative_to(dossier).as_posix()
        texte = lire_fichier(chemin)
        illisible = " — sans texte lisible (un scan ?)" if chemin.suffix.lower() in (PDF, DOCX) and texte is None else ""
        liste.append(f"- {rel} ({_taille(chemin.stat().st_size)}){illisible}")
        if texte is not None:
            textes.append((f"{rel} (sur son Mac)", texte))
    return liste, textes


def _est_document(nom: str) -> bool:
    # « rapport activites 2025.pdf (sur son Mac) » : le nom peut contenir des espaces
    return Path(nom.split(" (")[0]).suffix.lower() in DOCUMENTS


def _remplir(ordre: List[Tuple[str, str]], budget: int,
             longs: Iterable[str] = ()) -> Tuple[List[str], List[str]]:
    lus, contenus, reste, longs = [], [], budget, set(longs)
    for nom, texte in ordre:
        if reste < 400:
            break
        long = nom.split(" (")[0] in longs
        extrait = _coupe(texte, PAR_FICHIER_DEJA_LA if long else min(PAR_FICHIER, reste))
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
    # Ce qu'il a déposé avant les brouillons de l'outil (23/12) ; stable : sinon l'ordre du projet
    ordre = sorted([(n, t) for n, t in a_lire if _est_document(n)], key=lambda nt: -_pertinence(question, *nt))
    ordre += sorted([(f"{f.path} (écrit par l'outil)", f.content) for f in produits.documents],
                    key=lambda nt: -_pertinence(question, *nt))
    ordre += [(n, t) for n, t in a_lire if not _est_document(n) and (n, t) not in cites]
    ordre += [(f.path + f" (les {LIGNES_DE_CODE} premières lignes)",
               "\n".join(f.content.splitlines()[:LIGNES_DE_CODE])) for f in produits.code
              if f.path not in noms_cites]
    presents = deja_la(question, a_lire) if question else []
    if presents:
        ordre = ([nt for nt in ordre if nt[0].split(" (")[0] in presents]
                 + [nt for nt in ordre if nt[0].split(" (")[0] not in presents])
        lignes.append("\n" + note_deja_la(presents))
    lus, contenus = _remplir(ordre, max(budget, 4000), presents)
    if contenus:
        lignes.append("\nCONTENU DES FICHIERS :")
        lignes += contenus
    pages, lues = await lire_les_pages(question)
    if pages:
        lignes.append("\n" + pages)
    return "\n".join(lignes), lus_cites + lus + lues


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


def textes_deposes(projet: Project) -> str:
    """Tous les documents qu'il a déposés dans le dossier, en entier : pour vérifier un
    texte, c'est le code qui cherche dedans, la longueur ne compte pas."""
    return "\n\n".join(t for n, t in _deposes(projet)[1] if _est_document(n))


async def fichiers_pour_une_tache(db: AsyncSession, task, projet: Project, avec_code: bool = True,
                                  budget: int = 24000, deja: Iterable[str] = ()) -> Tuple[str, List[str]]:
    """Les fichiers du projet pour une tâche qui s'exécute (« il faut que tout lise
    tout », 13/12) : documents des autres tâches, ce qu'il a déposé dans le dossier,
    et l'en-tête du code (sauf pour une tâche de code, qui a déjà tout le code par
    le plan de fichiers). Ni sa propre production ni celle de ses dépendances, déjà
    transmises par ailleurs ; les plus proches de la tâche d'abord."""
    from app.services.project_workspace import _dependency_ids
    exclues = set(await _dependency_ids(db, task.id)) | {task.id}
    produits = await collect_project_files(db, projet)
    from app.services.compta import d_une_autre_annee
    objet = " ".join(filter(None, (task.title, task.description, task.llm_prompt, task.user_notes)))
    deposes = [(n, t) for n, t in _deposes(projet)[1] if not d_une_autre_annee(n.split(" (sur son Mac)")[0], objet)]
    # Ses documents d'abord : ils font foi. Les textes de l'outil ensuite, présentés
    # comme des brouillons (23/12 : un budget faux écrit la veille par l'outil avait
    # autant de poids que le PDF des comptes).
    documents = [(f"{f.path} (écrit par l'outil)", f.content) for f in produits.documents
                 if f.task_id not in exclues and (avec_code or f.kind != "veille")]
    ordre = sorted([(n, t) for n, t in deposes if _est_document(n)], key=lambda nt: -_pertinence(objet, *nt))
    ordre += sorted(documents, key=lambda nt: -_pertinence(objet, *nt))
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
    # 15/12 : « écris le rapport d'activité 2025 » alors qu'il l'a déposé — le dire,
    # et le lire en premier, plus longuement
    presents = [n for n in deja_la(objet, deposes) if n not in noms_cites]
    if presents:
        ordre = ([nt for nt in ordre if nt[0].split(" (")[0] in presents]
                 + [nt for nt in ordre if nt[0].split(" (")[0] not in presents])
    lus, contenus = _remplir(ordre, budget + PAR_FICHIER_DEJA_LA * len(presents), presents)
    contenus, lus = entiers + contenus, lus_cites + lus
    pages, lues = await lire_les_pages(objet)
    if not contenus:
        return pages, lues
    return (((pages + "\n\n") if pages else "") + "## Les fichiers du projet\n"
            + (note_deja_la(presents) + "\n\n" if presents else "")
            + "Ce que les autres tâches ont produit et ce qu'il a déposé dans le dossier du projet. "
            "Ils font foi pour ce qui est déjà décidé (règles, noms, structure, choix techniques) : "
            "reste cohérent avec eux. S'ils se contredisent, « sur son Mac » (déposé par lui) l'emporte "
            "sur « écrit par l'outil » (un brouillon, qui peut contenir des erreurs), et ce qu'il dit "
            "l'emporte sur tout. Un fichier que ta tâche nomme est donné en entier : c'est sa "
            "version actuelle, travaille sur son contenu exact, ne dis jamais qu'il te manque.\n\n"
            + "\n\n".join(contenus)), lus + lues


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
