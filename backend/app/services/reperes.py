"""
Les repères : dire où sont les choses, avec un lien (retour de Tom, 24/12 : « parfois je
ne sais pas où l'outil travaille… il me renvoie vers le projet ou la tâche en cours »).

« Où est le projet X ? », « sur quoi tu travailles ? », « qu'est-ce qui m'attend ? » :
le code cherche dans la base et répond seul, tout de suite. Le modèle inventerait un
endroit ; ici un lien mène toujours à un projet ou une tâche qui existe.

Un repère n'est gardé dans le fil que par son type et son numéro : son titre et son
état sont relus à chaque affichage, donc toujours à jour.
"""

import difflib
import re
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.project import Project
from app.models.project_summary import ProjectSummary
from app.models.task import Task, TaskStatus, TaskType
from app.services import boite_projets as boite
from app.services import compta
from app.services.controles import points_a_completer
from app.services.task_progress import get_progress

MAX_LIENS = 4
MAX_QUESTION = 160      # au-delà, il raconte autre chose : c'est pour le modèle
RECENT = timedelta(days=3)
MAX_ESPACE = 8          # « où est le projet Composer ? » : tous les projets de l'espace
PREFIXE = "Préparé par l'assistant : "

_LIEU = re.compile(
    r"\bou (?:est|sont|se trouve|se trouvent|en est|en sont|trouver|retrouver|as tu (?:range|mis|ecrit))\b"
    r"|\b(?:ouvre|montre moi|emmene moi|amene moi|(?:r)?envoie moi (?:vers|sur|au|a)|dirige moi)\b"
    r"|\blien (?:vers|de|du|pour)\b|\b(?:re)?trouve (?:plus|pas)\b")
_EN_COURS = re.compile(
    r"\btu (?:travailles?|bosses?) (?:sur|ou)\b|\b(?:sur quoi|ou) (?:est ce que )?tu (?:travailles?|bosses?)\b"
    r"|\btravailles? tu\b|\bque fais tu\b|\btu fais quoi\b|\bou (?:tu en es|en es tu)\b"
    r"|\b(?:quelles?|quels?|quoi|qu est ce qui|qu est ce qu il y a) (?:\w+ ){0,3}en cours\b"
    r"|\b(?:taches?|projets?|travail|travaux) (?:est |sont )?en cours\b")
_ATTEND = re.compile(r"\bm attend\b|\b(?:que dois je|qu ai je a|quoi a) (?:relire|valider|voir)\b|\bquoi de neuf\b")
# Une vraie question sur le contenu, ou un travail demandé : au modèle, qui lit le dossier
_POUR_LE_MODELE = re.compile(
    r"\b(?:comment|pourquoi|fichiers?|resume|resumer|le point|prepare\w*|ecris|redige\w*|refais|refaire|corrige\w*"
    r"|install\w*|lancer|relance\w*|propose\w*|j ai cours)\b")
_DESIGNE = re.compile(r"\b(?:projets?|taches?|documents?|dossiers?|travail)\b")
_OUTILS = {
    "trouve", "trouver", "retrouve", "retrouver", "trouves", "ouvre", "ouvrir", "montre", "montrer", "emmene", "amene",
    "envoie", "renvoie", "dirige", "lien", "tache", "taches", "document", "documents", "dossier", "dossiers", "page",
    "travail", "travailles", "travaille", "savoir", "sais", "perdu", "cours", "range", "situe", "ecrit", "celui",
    "stp", "merci", "maintenant", "quel", "quelle", "quels", "quelles", "parle", "parles",
}


def _plat(texte: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", boite._sans_accents(texte or "")))


def genre_de_question(texte: str) -> Optional[str]:
    """« lieu », « en_cours », « attend », ou None : le modèle répond."""
    plat = _plat(texte)
    if not plat or len(texte) > MAX_QUESTION or _POUR_LE_MODELE.search(plat):
        return None
    if _ATTEND.search(plat):
        return "attend"
    if _EN_COURS.search(plat):
        return "en_cours"
    return "lieu" if _LIEU.search(plat) else None


# ------------------------------------------------------------- décrire --

def titre_de(tache: Task) -> str:
    return tache.title.replace(PREFIXE, "")


def etat_de_la_tache(t: Task) -> str:
    if t.status == TaskStatus.GENERATING:
        return (get_progress(t.id) or {}).get("label") or "en cours"
    if t.status == TaskStatus.COMPLETED:
        points = len(points_a_completer(t.generated_code)) if t.task_type == TaskType.DOCUMENT_WRITING else 0
        if points:
            return f"écrit, {points} point{'s' if points > 1 else ''} à compléter"
        return f"fini le {t.completed_at:%d/%m}" if t.completed_at else "fini"
    return {TaskStatus.CREATED: "à lancer", TaskStatus.READY: "va démarrer", TaskStatus.MANUAL_REVIEW: "à relire",
            TaskStatus.FAILED: "n'a pas abouti", TaskStatus.CANCELLED: "annulée"}.get(t.status, "")


def etat_du_projet(taches: Sequence[Task]) -> str:
    def n(*statuts) -> int:
        return sum(t.status in statuts for t in taches)
    morceaux = [(n(TaskStatus.GENERATING), "en cours"), (n(TaskStatus.MANUAL_REVIEW), "à relire"),
                (n(TaskStatus.FAILED), "à relancer"), (n(TaskStatus.CREATED, TaskStatus.READY), "à lancer"),
                (n(TaskStatus.COMPLETED), "finie")]
    dits = [f"{k} {mot}{'s' if mot == 'finie' and k > 1 else ''}" for k, mot in morceaux if k]
    return ", ".join(dits) or "pas encore de tâche"


async def _taches(db: AsyncSession, projets: Iterable[int]) -> List[Task]:
    ids = list(projets)
    if not ids:
        return []
    return list((await db.execute(select(Task).where(
        Task.project_id.in_(ids), Task.status != TaskStatus.CANCELLED).order_by(Task.id))).unique().scalars().all())


async def decrire(db: AsyncSession, user_id: int, liens: Sequence[Dict]) -> List[Dict]:
    """Le titre et l'état du moment ; ce qui n'existe plus, ou n'est pas à lui, disparaît."""
    sortie = []
    for lien in liens:
        tache = await db.get(Task, lien["id"]) if lien["type"] == "tache" else None
        projet = await db.get(Project, tache.project_id if tache else lien["id"]) \
            if tache or lien["type"] == "projet" else None
        if projet is None or projet.user_id != user_id:
            continue
        if tache:
            sortie.append({"type": "tache", "id": tache.id, "titre": titre_de(tache), "projet": projet.name,
                           "etat": etat_de_la_tache(tache), "actif": tache.status == TaskStatus.GENERATING})
        else:
            taches = await _taches(db, [projet.id])
            sortie.append({"type": "projet", "id": projet.id, "titre": projet.name, "projet": projet.name,
                           "etat": etat_du_projet(taches),
                           "actif": any(t.status == TaskStatus.GENERATING for t in taches)})
    return sortie


def vers_projet(p: Project) -> Dict:
    return {"type": "projet", "id": p.id}


def vers_tache(t: Task) -> Dict:
    return {"type": "tache", "id": t.id}


# ------------------------------------------------------------ chercher --

_ORDRE = (TaskStatus.GENERATING, TaskStatus.MANUAL_REVIEW, TaskStatus.FAILED, TaskStatus.READY)


def a_montrer(taches: Sequence[Task], maximum: int = 3) -> List[Task]:
    """Dans un projet : ce qui bouge ou l'attend, puis le dernier travail fini, puis la prochaine à lancer."""
    vives = sorted((t for t in taches if t.status in _ORDRE), key=lambda t: _ORDRE.index(t.status))
    finies = sorted((t for t in taches if t.status == TaskStatus.COMPLETED and t.completed_at),
                    key=lambda t: t.completed_at, reverse=True)
    prochaines = [t for t in taches if t.status == TaskStatus.CREATED]
    return [*vives, *finies[:1], *prochaines[:1]][:maximum]


def _corriger(dits: set, vocabulaire: set) -> set:
    """« admnistratif » → « administratif » : il écrit vite."""
    sortie = set()
    for mot in dits:
        proche = [] if mot in vocabulaire or len(mot) < 6 else difflib.get_close_matches(mot, vocabulaire, 1, 0.84)
        sortie.add(proche[0] if proche else mot)
    return sortie


async def chercher(db: AsyncSession, user_id: int, texte: str) -> Tuple[List[Project], List[Task]]:
    """Les projets et les tâches dont il parle, les plus nets d'abord."""
    projets = await boite.projets_de(db, user_id)
    cafe_ou_non = (await db.execute(select(Project).where(Project.user_id == user_id))).unique().scalars().all()
    taches = await _taches(db, [p.id for p in cafe_ou_non if p in projets or p.est_cafe])
    mots_des_taches = {t.id: boite._sujets(titre_de(t)) for t in taches}
    mots_des_projets = {p.id: boite._sujets(p.name) for p in projets}
    vocabulaire = set().union(*mots_des_taches.values(), *mots_des_projets.values()) if projets or taches else set()
    dits = _corriger(boite._sujets(texte) - _OUTILS, vocabulaire)
    if not dits:
        return [], []

    evoques = boite.projets_evoques(f"{texte} {' '.join(sorted(dits))}", projets)
    if not evoques:
        evoques = [p for p in projets if p.space and set(boite._mots(p.space)) & dits][:MAX_ESPACE]
    if evoques:
        reste = dits - set().union(*(mots_des_projets[p.id] | set(boite._mots(p.space or "")) for p in evoques))
        ids = {p.id for p in evoques}
        dedans = [t for t in taches if t.project_id in ids]
    else:
        reste, dedans = dits, taches

    def couvre(t: Task) -> float:
        return len(reste & mots_des_taches[t.id]) / len(reste) if reste else 0
    trouvees = sorted((t for t in dedans if couvre(t) > 0.5),
                      key=lambda t: (couvre(t), t.completed_at or t.created_at), reverse=True)
    if not evoques and not trouvees:
        evoques = await boite.projet_par_le_contenu(db, texte, projets)
    return evoques, trouvees[:3]


async def _dont_on_parlait(db: AsyncSession, user_id: int, fil: Sequence[Dict]) -> Tuple[List[Project], List[Task]]:
    """« Où est ce projet ? » : le dernier dont il a été question."""
    from app.models.assistant import PropositionAssistant
    for m in reversed(list(fil)[-8:]):
        if m.get("role") == "tom":
            projets, taches = await chercher(db, user_id, m["texte"])
            if projets or taches:
                return projets, taches
            continue
        for cle in ("action_id", "proposition_id"):
            p = await db.get(PropositionAssistant, m[cle]) if m.get(cle) else None
            if p is not None:
                tache = await db.get(Task, p.tache_preparee_id) if p.tache_preparee_id else None
                return [await db.get(Project, p.project_id)], [tache] if tache else []
        liens = [lien for lien in m.get("liens") or []]
        if liens:
            premier = liens[0]
            tache = await db.get(Task, premier["id"]) if premier["type"] == "tache" else None
            projet = await db.get(Project, tache.project_id if tache else premier["id"])
            if projet is not None:
                return [projet], [tache] if tache else []
    return [], []


# ------------------------------------------------------------ répondre --

async def en_ce_moment(db: AsyncSession, user_id: int, now: Optional[datetime] = None) -> Dict[str, List[Dict]]:
    """Ce que montre le café en s'ouvrant : où l'outil travaille, ce qu'il y a à voir."""
    now = now or datetime.now(timezone.utc)
    taches = list((await db.execute(
        select(Task).join(Project, Project.id == Task.project_id).where(
            Project.user_id == user_id, Task.status.in_((
                TaskStatus.GENERATING, TaskStatus.READY, TaskStatus.MANUAL_REVIEW, TaskStatus.FAILED,
                TaskStatus.COMPLETED))).order_by(Task.id))).unique().scalars().all())
    en_cours = sorted((t for t in taches if t.status in (TaskStatus.GENERATING, TaskStatus.READY)),
                      key=lambda t: t.status != TaskStatus.GENERATING)
    a_relire = [t for t in taches if t.status == TaskStatus.MANUAL_REVIEW]
    recentes = sorted((t for t in taches if not t.task_type.value.startswith("veille") and (
        (t.status == TaskStatus.COMPLETED and t.completed_at and t.completed_at >= now - RECENT)
        or (t.status == TaskStatus.FAILED and (t.last_failed_at or t.created_at) >= now - RECENT))),
        key=lambda t: t.completed_at or t.last_failed_at or t.created_at, reverse=True)
    return {"en_cours": [vers_tache(t) for t in en_cours[:3]],
            "a_voir": [vers_tache(t) for t in [*a_relire, *recentes][:MAX_LIENS]]}


async def suggestions(db: AsyncSession, user_id: int, maximum: int = 3) -> List[Dict]:
    """« Un truc qui me propose des choses » : le prochain pas de ses projets, déjà calculé
    par les résumés ; l'échéance d'abord, puis le projet oublié depuis le plus longtemps."""
    from app.services import assistant as a
    journee = await a.journee_du_jour(db, user_id)
    sortie = []
    for c in a.ordre_de_repli(await a.candidats(db, user_id, journee)):
        geste = " ".join((c["resume"].get("prochain_geste") or "").split())
        if not geste:
            continue
        tache = await db.get(Task, c["resume"]["tache_id"]) if c["resume"].get("tache_id") else None
        ouverte = tache is not None and tache.project_id == c["projet"].id and tache.status in a.TACHES_OUVERTES
        etat = a.libelle_echeance(c["echeance"]) if c["echeance"] else c["resume"].get("duree") or ""
        sortie.append({**(vers_tache(tache) if ouverte else vers_projet(c["projet"])), "titre": geste,
                       "projet": c["projet"].name, "etat": etat, "actif": False})
        if len(sortie) == maximum:
            break
    return sortie


async def repondre(db: AsyncSession, user_id: int, texte: str, fil: Sequence[Dict] = ()) -> Optional[Tuple[str, List[Dict]]]:
    """La réponse et ses liens, sans modèle ; None si ce n'est pas une question de repère."""
    chiffres = await compta.repondre(db, user_id, texte)
    if chiffres:
        return chiffres[0], [vers_projet(chiffres[1])]
    genre = genre_de_question(texte)
    if genre is None:
        return None
    if genre == "lieu":
        projets, taches = await chercher(db, user_id, texte)
        if not projets and not taches and not boite._sujets(texte) - _OUTILS:
            projets, taches = await _dont_on_parlait(db, user_id, fil)
        if taches:
            return await _dire_les_taches(db, taches)
        if projets:
            return await _dire_les_projets(db, projets)
        if not _DESIGNE.search(_plat(texte)):
            return None   # « où est la gare ? »
        recents = sorted(await boite.projets_de(db, user_id), key=lambda p: p.updated_at or p.created_at, reverse=True)[:3]
        return ("Je ne trouve ni projet ni tâche qui ressemble à ça. "
                + ("Tes projets les plus récents sont là ; sinon, redis-le-moi avec un autre mot." if recents
                   else "Tu n'as pas encore de projet."), [vers_projet(p) for p in recents])
    moment = await en_ce_moment(db, user_id)
    if genre == "en_cours" and moment["en_cours"]:
        return "Je travaille là-dessus en ce moment :", moment["en_cours"]
    a_verifier = await compta.a_voir(db, user_id) if genre == "attend" else []
    if a_verifier:
        liens = [*moment["en_cours"], *moment["a_voir"]][:MAX_LIENS - 1]
        return ("Voilà ce qui t'attend. " + " ".join(f"{c['titre']}, {c['etat']}." for c in a_verifier),
                [*liens, {"type": "projet", "id": a_verifier[0]["id"]}])
    debut = "Rien en cours : je ne travaille sur rien en ce moment." if genre == "en_cours" else ""
    if moment["en_cours"] or moment["a_voir"]:
        suite = "Mes derniers travaux :" if genre == "en_cours" else "Voilà ce qui t'attend :"
        return f"{debut} {suite}".strip(), [*moment["en_cours"], *moment["a_voir"]][:MAX_LIENS]
    return f"{debut} {'' if debut else 'Rien ne t’attend.'} Demande-moi une idée si tu as un moment.".strip().replace("  ", " "), []


async def _dire_les_taches(db: AsyncSession, taches: List[Task]) -> Tuple[str, List[Dict]]:
    projets = {t.project_id: await db.get(Project, t.project_id) for t in taches}
    if len(taches) > 1:
        message = f"J'en vois {len(taches)} qui y ressemblent :"
    else:
        t, projet = taches[0], projets[taches[0].project_id]
        message = f"C'est dans le projet « {projet.name} » : {etat_de_la_tache(t)}."
        chemin = await boite.ou_trouver(db, projet, t.id) if t.status == TaskStatus.COMPLETED else None
        if chemin:
            message += f"\n\nLe fichier : `{chemin}`"
            if (t.task_metadata or {}).get("pdf") and chemin.endswith(".md"):
                message += f"\n\nEn PDF : `{chemin[:-3]}.pdf`"
    return message, [*map(vers_tache, taches), *map(vers_projet, projets.values())][:MAX_LIENS]


async def _dire_les_projets(db: AsyncSession, projets: List[Project]) -> Tuple[str, List[Dict]]:
    if len(projets) > 1:
        espaces = {p.space for p in projets}
        debut = f"Dans {projets[0].space}, il y a {len(projets)} projets" if len(espaces) == 1 and projets[0].space \
            else f"J'en vois {len(projets)}"
        return debut + " :", [vers_projet(p) for p in projets]
    p = projets[0]
    taches = await _taches(db, [p.id])
    message = f"**{p.name}** : {etat_du_projet(taches)}."
    resume = (await db.execute(select(ProjectSummary).where(ProjectSummary.project_id == p.id))).scalar_one_or_none()
    geste = " ".join(((resume.contenu or {}).get("prochain_geste") or "").split()) if resume else ""
    if geste:
        message += f"\n\nProchain pas : {geste}"
    return message, [vers_projet(p), *map(vers_tache, a_montrer(taches))]


async def liens_du_message(db: AsyncSession, user_id: int, message: str, evoques: Sequence[Project],
                           deja: Iterable[int] = ()) -> List[Dict]:
    """Sous une réponse du modèle : un lien vers chaque projet dont on parle, sauf ceux
    qu'une carte montre déjà. Le nom exact, casse comprise : « programmation » n'est pas un projet."""
    deja = set(deja)
    cites = [p for p in await boite.projets_de(db, user_id)
             if len(p.name) >= 4 and re.search(rf"(?<!\w){re.escape(p.name)}(?!\w)", message or "")]
    sortie = []
    for p in [*evoques, *cites]:
        if p.id not in deja:
            deja.add(p.id)
            sortie.append(vers_projet(p))
    return sortie[:MAX_LIENS]
