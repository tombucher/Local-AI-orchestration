"""
Un document à remettre = une tâche = un fichier (23/12).

« Je voudrais que tous les documents de l'AG soient prêts » donnait une seule
tâche : un état des lieux, dans lequel les corrections empilaient ensuite un
rapport financier et un budget. Désormais chaque document demandé, au café ou en
réponse sous une tâche, a sa propre tâche ; ils se rédigent l'un après l'autre.
"""

from datetime import datetime, timedelta, timezone
from typing import List, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.task import Task, TaskStatus, TaskType
from app.services.project_export import _slug

def _titre(tache: Task) -> str:
    return tache.title.replace("Préparé par l'assistant : ", "")


CLE = "documents_a_part"   # dans les métadonnées de la tâche d'origine : les ids


async def consignes_recentes(db: AsyncSession, project_id: int, jours: int = 14) -> str:
    """Ce qu'il a répondu ces derniers jours sous les documents du projet (« baisse la
    publicité et les droits d'auteur ») : un nouveau document doit le savoir."""
    depuis = datetime.now(timezone.utc) - timedelta(days=jours)
    taches = (await db.execute(select(Task).where(
        Task.project_id == project_id, Task.task_type == TaskType.DOCUMENT_WRITING, Task.user_notes.isnot(None),
        Task.created_at >= depuis).order_by(Task.id.desc()).limit(3))).unique().scalars().all()
    return "\n\n".join(f"Sous « {_titre(t)} » :\n{t.user_notes.strip()[-1800:]}"
                       for t in reversed(taches) if t.user_notes.strip())


async def creer(db: AsyncSession, origine: Task, demandes: Sequence[dict],
                paroles: Optional[str] = None) -> List[Task]:
    """Une tâche par document demandé, prête à être rédigée. Un document déjà créé
    depuis la même tâche n'est pas créé une seconde fois."""
    deja = {_slug(t.title) for t in await liees(db, origine)} | {_slug(origine.title)}
    nouvelles: List[Task] = []
    for d in demandes:
        if _slug(d["titre"]) in deja:
            continue
        deja.add(_slug(d["titre"]))
        description = d.get("consigne") or d["titre"]
        description += ("\n\nIl demande ce document en toutes lettres : rédige-le en entier, prêt à être remis, "
                        "même si une version plus ancienne est dans le dossier.")
        if (paroles or "").strip():
            description += f"\n\nCe qu'il a dit (fait autorité sur tout le reste) :\n{paroles.strip()}"
        tache = Task(project_id=origine.project_id, title=d["titre"][:255], description=description,
                     task_type=TaskType.DOCUMENT_WRITING, status=TaskStatus.READY,
                     task_metadata={"assistant": True, "titre_propre": True, "demande_par": origine.id})
        db.add(tache)
        nouvelles.append(tache)
    if nouvelles:
        await db.flush()
        metadata = dict(origine.task_metadata or {})
        metadata[CLE] = [*(metadata.get(CLE) or []), *(t.id for t in nouvelles)]
        origine.task_metadata = metadata
    return nouvelles


async def liees(db: AsyncSession, origine: Task) -> List[Task]:
    """Les documents rédigés à part depuis cette tâche, dans l'ordre."""
    ids = (origine.task_metadata or {}).get(CLE) or []
    if not ids:
        return []
    taches = (await db.execute(select(Task).where(
        Task.id.in_(ids), Task.status != TaskStatus.CANCELLED).order_by(Task.id))).unique().scalars().all()
    return list(taches)
