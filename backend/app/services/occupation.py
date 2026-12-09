"""Un seul gros travail à la fois sur le modèle principal.

Le 9/12, la tâche 568 (lancée par Tom) a attendu 8 min 20 s son premier token :
le même modèle notait en parallèle les articles d'une veille récurrente et
préparait les « idées de relance » du briefing. Le travail de fond consulte
donc ceci avant de démarrer, et reporte au tick suivant si une génération tourne.
"""
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.task import Task, TaskStatus


async def generation_en_cours(db: AsyncSession) -> Optional[Task]:
    """La tâche en cours de génération, s'il y en a une (tous comptes confondus :
    il n'y a qu'un Mac et qu'un modèle)."""
    result = await db.execute(
        select(Task).where(Task.status == TaskStatus.GENERATING).order_by(Task.id).limit(1)
    )
    return result.scalar_one_or_none()
