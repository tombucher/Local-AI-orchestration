"""Une veille récurrente = une tâche, relancée à chaque passage (11/12/2026)."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.models.task import Task, TaskStatus, TaskType
from app.models.veille_topic import VeilleScope, VeilleTopic
from app.services.veille_passages import prochain_passage


@pytest.mark.asyncio
async def test_chaque_passage_reprend_la_meme_tache(client, auth_headers, db_session):
    r = await client.post("/api/v1/projects/", json={"name": "Revue", "type": "personal"}, headers=auth_headers)
    veille = VeilleTopic(project_id=r.json()["id"], name="Revue écologique", scope=VeilleScope.NEWS,
                         keywords=["low-tech"], scan_frequency="weekly")
    db_session.add(veille)
    await db_session.commit()

    lundi = datetime(2026, 12, 7, 23, tzinfo=timezone.utc)
    premiere = await prochain_passage(db_session, veille, lundi)
    await db_session.commit()
    assert premiere.title == "Veille — Revue écologique" and premiere.status == TaskStatus.READY
    premiere.status, premiere.generated_code = TaskStatus.COMPLETED, "Rapport du lundi"
    premiere.completed_at = lundi
    await db_session.commit()

    veille.keywords = ["low-tech", "permacomputing"]
    seconde = await prochain_passage(db_session, veille, lundi + timedelta(days=7))
    await db_session.commit()
    assert seconde.id == premiere.id
    assert seconde.status == TaskStatus.READY and seconde.generated_code is None and seconde.completed_at is None
    assert seconde.task_metadata["keywords"] == ["low-tech", "permacomputing"]
    assert len(seconde.task_metadata["passages"]) == 2

    # « Relancer » depuis la page de la tâche : toujours la même
    seconde.status = TaskStatus.COMPLETED
    await db_session.commit()
    r = await client.post(f"/api/v1/tasks/{seconde.id}/veille-rescan", headers=auth_headers)
    assert r.json() == {"status": "created", "task_id": premiere.id}
    n = (await db_session.execute(select(func.count()).select_from(Task).where(Task.veille_topic_id == veille.id))).scalar()
    assert n == 1


@pytest.mark.asyncio
async def test_la_tache_venue_de_la_fiche_garde_son_titre(client, auth_headers, db_session):
    r = await client.post("/api/v1/projects/", json={"name": "Bulletin", "type": "personal"}, headers=auth_headers)
    veille = VeilleTopic(project_id=r.json()["id"], name="Imprimeurs", scope=VeilleScope.NEWS, keywords=["a"])
    db_session.add(veille)
    await db_session.flush()
    fiche = Task(project_id=veille.project_id, title="Veille des imprimeurs locaux", task_type=TaskType.VEILLE,
                 status=TaskStatus.COMPLETED, veille_topic_id=veille.id, task_metadata={"md_key": "veille des imprimeurs"})
    annulee = Task(project_id=veille.project_id, title="Ancienne", task_type=TaskType.VEILLE,
                   status=TaskStatus.CANCELLED, veille_topic_id=veille.id)
    db_session.add_all([fiche, annulee])
    await db_session.commit()
    tache = await prochain_passage(db_session, veille)
    assert tache.id == fiche.id and tache.title == "Veille des imprimeurs locaux"
    assert tache.task_metadata["md_key"] == "veille des imprimeurs" and tache.status == TaskStatus.READY
