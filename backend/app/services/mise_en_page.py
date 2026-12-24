"""
Un document écrit par l'outil, en PDF prêt à imprimer (24/12 : le rapport financier et le
budget d'une AG n'existaient qu'en .md). Tout se passe ici : aucun service extérieur,
aucune image ni adresse du document n'est chargée.

On le demande dans la conversation : « fais le PDF du rapport financier et du budget ».
Le fichier est rangé à côté du .md, et refait quand le document change
(project_folders._exporter_les_pdf).
"""

import asyncio
import html
import logging
import re
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.project import Project
from app.models.task import Task, TaskStatus
from app.services import boite_projets as boite
from app.services import reperes
from app.services.controles import montant, points_a_completer

logger = logging.getLogger(__name__)

POLICES = Path(__file__).resolve().parent.parent / "polices"
TABLE_COURTE = 28   # lignes : en dessous, un tableau ne se coupe pas entre deux pages
_CHIFFRE = re.compile(r"^[−–+-]?\s*\d[\d\s\u00a0\u202f]*(?:,\d+)?\s*%?$")

FEUILLE = """
@font-face { font-family: Texte; src: url("archivo-latin-wght-normal.woff2"); font-weight: 100 900; }
@font-face { font-family: Texte; src: url("archivo-latin-wght-italic.woff2"); font-weight: 100 900; font-style: italic; }
@font-face { font-family: Titre; src: url("fraunces-latin-wght-normal.woff2"); font-weight: 100 900; }
@page { size: A4; margin: 19mm 21mm 20mm;
  @bottom-left { content: string(titre); font: 8pt Texte, "DejaVu Sans"; color: #78716c; }
  @bottom-right { content: counter(page) " / " counter(pages); font: 8pt Texte, "DejaVu Sans"; color: #78716c; } }
html { font: 10pt/1.45 Texte, "DejaVu Sans", sans-serif; color: #1c1917; }
body { margin: 0; }
h1, h2, h3, h4 { font-family: Titre, "DejaVu Serif", serif; font-weight: 600; line-height: 1.2; break-after: avoid; }
h1 { font-size: 23pt; margin: 0 0 4mm; string-set: titre content(); }
h2 { font-size: 14.5pt; margin: 6.5mm 0 2mm; }
h3 { font-size: 11.5pt; margin: 4.5mm 0 1.5mm; }
h4 { font-size: 10pt; margin: 4mm 0 1mm; }
p { margin: 0 0 2.8mm; orphans: 3; widows: 3; }
p.annonce { break-after: avoid; margin-bottom: 1mm; }
ul, ol { margin: 0 0 3mm; padding-left: 5mm; }
li { margin-bottom: .8mm; }
li:first-child { break-after: avoid; }
li:last-child { break-before: avoid; }
li > ul, li > ol { margin: .8mm 0 0; }
hr { border: 0; border-top: .4pt solid #d6cfc3; margin: 5mm 0; }
hr + h2 { margin-top: 0; }
table { width: 100%; border-collapse: collapse; margin: 1.5mm 0 4mm; font-size: 9.5pt; }
th, td { padding: 1.15mm 3mm 1.15mm 0; text-align: left; vertical-align: top; border-bottom: .4pt solid #d6cfc3; }
th { font-weight: 600; font-size: 8.5pt; color: #57534e; border-bottom: .8pt solid #1c1917; }
tr { break-inside: avoid; }
table.court { break-inside: avoid; }
th.n, td.n { text-align: right; white-space: nowrap; padding: 1.15mm 0 1.15mm 3mm; font-variant-numeric: tabular-nums; }
td.detail { padding-left: 5mm; }
blockquote { margin: 0 0 3mm; padding-left: 4mm; border-left: 1.5pt solid #d6cfc3; color: #44403c; }
code, pre { font-family: "DejaVu Sans Mono", monospace; font-size: 8.5pt; }
pre { white-space: pre-wrap; border: .4pt solid #d6cfc3; padding: 3mm; }
a { color: inherit; }
mark { background: #f5d547; }
.fin { break-inside: avoid; }
.fin p { margin-bottom: 1.5mm; }
.signature { min-height: 20mm; }
"""


# ------------------------------------------------------------- mettre en page --

def _espaces(texte: str) -> str:
    """Pas de « 5 697 » en fin de ligne et « € » à la suivante."""
    texte = re.sub(r"(?<=\d)[ \u202f](?=\d{3}(?!\d))", "\u00a0", texte)
    texte = re.sub(r"(?<=[\d%])[ \u202f](?=[€%])|[ \u202f](?=[»;:!?])|(?<=«)[ \u202f]", "\u00a0", texte)
    return re.sub(r"(?<=[−–])[ \u202f](?=\d)", "\u00a0", texte)


def _texte_nu(inline) -> str:
    return "".join(t.content for t in inline.children or [] if t.type in ("text", "code_inline")).strip()


def _aligner(jetons: Sequence) -> None:
    """Une colonne de montants s'aligne à droite, même si le document ne le dit pas."""
    lignes: List[List[Tuple]] = []
    for i, j in enumerate(jetons):
        if j.type == "table_open":
            lignes, table = [], j
        elif j.type == "tr_open":
            lignes.append([])
        elif j.type in ("th_open", "td_open"):
            j.attrs.pop("style", None)
            lignes[-1].append((j, _texte_nu(jetons[i + 1])))
        elif j.type == "table_close" and len(lignes) > 1:
            if len(lignes) <= TABLE_COURTE:
                table.attrSet("class", "court")
            for colonne in range(len(lignes[0])):
                corps = [ligne[colonne] for ligne in lignes[1:] if colonne < len(ligne)]
                pleines = [t for _, t in corps if t]
                if pleines and all(montant(t) is not None or _CHIFFRE.match(t) for t in pleines):
                    for ligne in lignes:
                        if colonne < len(ligne):
                            ligne[colonne][0].attrSet("class", "n")
            for ligne in lignes[1:]:
                if ligne and ligne[0][1].startswith("— "):
                    ligne[0][0].attrSet("class", "detail")


def en_html(document: str) -> str:
    from markdown_it import MarkdownIt
    lecteur = MarkdownIt("commonmark", {"html": False}).enable(["table", "strikethrough"])
    jetons = lecteur.parse(document)
    # « # Titre de la tâche » puis « # Son titre » : un seul titre
    titres = [i for i, j in enumerate(jetons) if j.type == "heading_open" and j.tag == "h1"]
    if titres[:2] == [0, 3]:
        jetons = jetons[3:]
    _aligner(jetons)
    fin = False
    for i, j in enumerate(jetons):
        if j.type == "inline":
            for enfant in j.children or []:
                if enfant.type == "text":
                    enfant.content = _espaces(enfant.content)
            nu, avant = _texte_nu(j), jetons[i - 1]
            if avant.type == "paragraph_open" and not avant.hidden:
                if re.match(r"signature\s*:$", nu, re.IGNORECASE):
                    avant.attrSet("class", "signature")
                elif nu.endswith(":"):
                    avant.attrSet("class", "annonce")
                if not fin and avant.level == 0 and re.match(r"fait (?:à|le)\b", nu, re.IGNORECASE):
                    fin = True
                    avant.meta["fin"] = True

    def paragraphe(tokens, idx, options, env):
        ouvre = "" if tokens[idx].hidden else lecteur.renderer.renderToken(tokens, idx, options, env)
        return ('<div class="fin">' if tokens[idx].meta.get("fin") else "") + ouvre

    def texte(tokens, idx, options, env):
        return re.sub(r"\[À COMPLÉTER[^\]]*\]", lambda m: f"<mark>{m.group(0)}</mark>", html.escape(tokens[idx].content))

    lecteur.renderer.rules["paragraph_open"] = paragraphe
    lecteur.renderer.rules["text"] = texte
    corps = lecteur.renderer.render(jetons, lecteur.options, {}) + ("</div>" if fin else "")
    titre = next((_texte_nu(jetons[i + 1]) for i, j in enumerate(jetons) if j.type == "heading_open"), "Document")
    return (f'<!doctype html><html lang="fr"><head><meta charset="utf-8"><title>{html.escape(titre)}</title></head>'
            f"<body>{corps}</body></html>")


def _que_nos_polices(url: str, *a, **k):
    from weasyprint import default_url_fetcher
    if url in {p.as_uri() for p in POLICES.glob("*.woff2")}:
        return default_url_fetcher(url)
    raise ValueError("adresse extérieure ignorée")


def en_pdf(document: str) -> bytes:
    from weasyprint import CSS, HTML
    base = POLICES.as_uri() + "/"
    from weasyprint.text.fonts import FontConfiguration
    polices = FontConfiguration()
    feuille = CSS(string=FEUILLE, base_url=base, font_config=polices, url_fetcher=_que_nos_polices)
    return HTML(string=en_html(document), base_url=base, url_fetcher=_que_nos_polices).write_pdf(
        stylesheets=[feuille], font_config=polices)


# ------------------------------------------------------------- à sa demande --

_FAIRE = re.compile(r"\b(?:fai[st]\w*|refai\w*|donne\w*|export\w*|converti\w*|cree\w*|gener\w*|sors|sort\w*|pass\w*|transform\w*"
                    r"|met[st]?|mettre|prepar\w*|enregistr\w*|imprim\w*|(?:je )?(?:veux|voudrais)|(?:il )?(?:me )?faut|besoin)\b")
_PAS_UN_EXPORT = re.compile(r"\b(?:depose\w*|lis|lire|lu|resume\w*|remplis?|remplir|recu|envoye|joint|ajoute\w*|comment|pourquoi)\b"
                            r"|\bune? (?!pdf\b)")
_CELUI_LA = re.compile(r"\b(?:ce|cet|cette|ces|le|les|l|la) (?:document|documents|texte|fichier|fichiers)\b|\b(?:le|les) en pdf\b|\bmoi ca\b|\bca en pdf\b")
_A_OTER = {"faire", "fais", "fait", "imprimer", "imprime", "imprimable", "version", "format", "pret", "prets", "prete",
           "exporte", "exporter", "convertis", "convertir", "genere", "generer", "transforme", "passe", "mettre", "donne",
           "prepare", "enregistre", "voudrais", "besoin", "aussi", "rediges", "document", "documents", "fichier", "fichiers"}
MAX_DEMANDE = 200


def demande_un_pdf(texte: str) -> bool:
    """« Fais le PDF du rapport » ; pas « lis le PDF que j'ai déposé » ni « écris un rapport en PDF »."""
    plat = reperes._plat(texte)
    return bool(len(texte) <= MAX_DEMANDE and re.search(r"\bpdfs?\b", plat) and _FAIRE.search(plat)
                and not _PAS_UN_EXPORT.search(plat))


def _exportable(t: Task) -> bool:
    from app.services.project_export import TEXT_TYPES
    return (t.task_type in TEXT_TYPES and t.status in (TaskStatus.COMPLETED, TaskStatus.MANUAL_REVIEW)
            and bool((t.generated_code or "").strip()))


async def _documents_voulus(db: AsyncSession, user_id: int, texte: str, fil: Sequence[Dict]) -> Tuple[List[Task], List[str]]:
    """(les documents, ce qu'on n'a pas trouvé) : chaque partie de « A, B et C » en désigne un."""
    voulus, absents = [], []
    for partie in re.split(r",|;|\bet\b|\bpuis\b|\bainsi que\b", texte):
        mots = [m for m in boite._mots(partie) if m not in _A_OTER and m not in reperes._OUTILS]
        if not mots:
            continue
        _, taches = await reperes.chercher(db, user_id, " ".join(mots))
        tache = next((t for t in taches if _exportable(t)), None)
        if tache is None:
            absents.append(" ".join(mots))
        elif tache not in voulus:
            voulus.append(tache)
    if not voulus and not absents and _CELUI_LA.search(reperes._plat(texte)):
        _, taches = await reperes._dont_on_parlait(db, user_id, fil)
        voulus = [t for t in taches if _exportable(t)][:1]
    return voulus, absents


async def repondre(db: AsyncSession, user_id: int, texte: str, fil: Sequence[Dict] = ()) -> Optional[Tuple[str, List[Dict]]]:
    if not demande_un_pdf(texte):
        return None
    voulus, absents = await _documents_voulus(db, user_id, texte, fil)
    if not voulus:
        return None
    from app.services import project_folders as pf
    lignes, a_completer = [], []
    for tache in voulus:
        projet = await db.get(Project, tache.project_id)
        dossier = boite.dossier_du_projet(projet)
        titre = reperes.titre_de(tache)
        if dossier is None:
            lignes.append(f"- **{titre}** : pas possible, le projet « {projet.name} » n'a pas de dossier sur ton Mac où le ranger")
            continue
        tache.task_metadata = {**(tache.task_metadata or {}), "pdf": True}
        await db.flush()
        await pf._exporter(db, projet, dossier, pf.SyncReport())
        chemin = chemin_du_pdf(await boite.ou_trouver(db, projet, tache.id))
        if chemin and (dossier / pf.SORTIES / "documents" / chemin.rsplit("/", 1)[-1]).exists():
            lignes.append(f"- **{titre}** : `{chemin}`")
            n = len(points_a_completer(tache.generated_code))
            if n:
                a_completer.append(f"{titre} : {n} point{'s' if n > 1 else ''} encore à compléter, surligné{'s' if n > 1 else ''} dans le PDF.")
        else:
            lignes.append(f"- **{titre}** : la mise en page a échoué, le document reste lisible dans l'outil")
    message = "Voilà, prêt à imprimer :\n\n" + "\n".join(lignes)
    if absents:
        message += "\n\nJe n'ai pas trouvé de document écrit pour : " + ", ".join(f"« {a} »" for a in absents) + "."
    if a_completer:
        message += "\n\n" + "\n".join(a_completer)
    return message, [reperes.vers_tache(t) for t in voulus][:reperes.MAX_LIENS]


def chemin_du_pdf(chemin_md: Optional[str]) -> Optional[str]:
    return chemin_md[:-3] + ".pdf" if chemin_md and chemin_md.endswith(".md") else None


async def fabriquer(document: str) -> Optional[bytes]:
    """None si la mise en page échoue : le .md reste, la synchronisation continue."""
    try:
        return await asyncio.to_thread(en_pdf, document)
    except Exception as e:
        logger.warning(f"🖨 PDF impossible : {e}")
        return None
