"""
Une veille récurrente = une tâche, relancée à chaque passage.

Jusqu'au 11/12/2026, chaque passage créait une nouvelle tâche « Veille — X ·
date » : 36 tâches de veille pour 18 veilles chez Tom, qui s'empilaient sans
rien apporter. Les résultats sont rangés par veille (topic_id), pas par
tâche : une seule tâche suffit, qu'on remet à préparer.
"""

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.task import Task, TaskStatus, TaskType
from app.models.veille_topic import VeilleTopic

MAX_PASSAGES = 20


def titre(topic: VeilleTopic) -> str:
    return f"Veille — {topic.name}"[:255]


async def tache_de_la_veille(db: AsyncSession, topic: VeilleTopic) -> Optional[Task]:
    """La tâche de cette veille : la plus récente qui n'a pas été annulée."""
    return (await db.execute(
        select(Task).where(Task.veille_topic_id == topic.id, Task.status != TaskStatus.CANCELLED)
        .order_by(Task.id.desc()).limit(1)
    )).unique().scalar_one_or_none()


async def prochain_passage(db: AsyncSession, topic: VeilleTopic, now: Optional[datetime] = None,
                           manuel: bool = False) -> Task:
    """Remet la tâche de la veille à préparer (ou la crée la première fois)."""
    now = now or datetime.now(timezone.utc)
    tache = await tache_de_la_veille(db, topic)
    if tache is None:
        tache = Task(
            project_id=topic.project_id, title=titre(topic), description=topic.description,
            task_type=TaskType.VEILLE, status=TaskStatus.READY, veille_topic_id=topic.id,
            task_metadata={"auto_generated": True, "occurrence_from_topic": topic.id},
        )
        db.add(tache)
    else:
        meta = tache.task_metadata or {}
        if meta.get("occurrence_from_topic"):
            # Créée par la récurrence : son titre suit la veille (plus de date dedans).
            # Une tâche venue de la fiche .md garde le sien : la fiche la retrouve par lui.
            tache.title = titre(topic)
        tache.status = TaskStatus.READY
        tache.generated_code = None
        tache.radar_report = None
        tache.completed_at = None
        tache.retry_count = 0
        tache.last_failed_at = None
        tache.validation_notes = None
    meta = dict(tache.task_metadata or {})
    passages = list(meta.get("passages") or [])
    passages.append(now.isoformat())
    meta.update({"keywords": topic.keywords or [], "frequency": topic.scan_frequency,
                 "passages": passages[-MAX_PASSAGES:]})
    if manuel:
        meta["manual_rescan"] = True
    tache.task_metadata = meta
    await db.flush()
    return tache
