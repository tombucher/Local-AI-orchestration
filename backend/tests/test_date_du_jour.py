"""
La date du jour arrive dans les tâches (15/12).

Tâche 1824 de Tom : sa consigne parlait de « l'AG du 26 décembre 2025 » alors
qu'on était fin 2026. Sans la date, le modèle a lu « pas de subvention DRAC
ni com com » (en 2026) comme une correction du compte clos 2025, et a gardé
ces subventions dans le prévisionnel 2026.
"""
from datetime import datetime, timezone

import pytest

from app.models.project import Project, ProjectStatus, ProjectType
from app.models.task import Task, TaskStatus, TaskType
from app.services.livrables import date_du_jour
from app.services.unified_orchestrator import UnifiedOrchestrator


@pytest.fixture
async def test_user(db_session):
    from app.models.user import User
    user = User(email="date-du-jour@example.com", hashed_password="x", full_name="Essai")
    db_session.add(user)
    await db_session.commit()
    return user


def test_la_date_est_celle_de_paris():
    # 23 h 30 UTC le 31/12 : à Paris, c'est déjà le 1er janvier
    texte = date_du_jour(datetime(2026, 12, 31, 23, 30, tzinfo=timezone.utc))
    assert "vendredi 1 janvier 2027" in texte
    assert "par rapport à aujourd'hui" in texte
    assert "mardi 15 décembre 2026" in date_du_jour(datetime(2026, 12, 15, 10, 0))


@pytest.mark.asyncio
async def test_une_tache_recoit_la_date_du_jour(db_session, test_user):
    projet = Project(user_id=test_user.id, name="Administratif", type=ProjectType.PERSONAL,
                     status=ProjectStatus.ACTIVE, description="L'association.")
    db_session.add(projet)
    await db_session.flush()
    tache = Task(project_id=projet.id, title="Préparer les documents pour l'AG du 26 décembre 2025",
                 task_type=TaskType.DOCUMENT_WRITING, status=TaskStatus.READY)
    db_session.add(tache)
    await db_session.commit()

    texte = await UnifiedOrchestrator(db_session)._fichiers_du_projet(tache, projet)
    assert texte.startswith("## Aujourd'hui\nNous sommes le ")
    assert str(datetime.now().year) in texte


def test_la_date_ouvre_la_consigne_d_une_redaction():
    # 15/12 : au milieu des documents, le modèle n'en tenait pas compte
    from app.services.livrables import prompt_document, prompt_synthese
    doc = prompt_document(project_name="Administratif", project_description=None,
                          brief="Préparer l'AG", documents="x" * 40000)
    assert doc.startswith("## Aujourd'hui\nNous sommes le ")
    assert doc.index("Nous sommes le") < doc.index("Préparer l'AG")
    synthese = prompt_synthese(project_name="P", project_description=None, brief="b",
                               requetes=["q"], sources=[])
    assert synthese.startswith("## Aujourd'hui")


@pytest.mark.asyncio
async def test_sans_date_quand_la_consigne_l_a_deja(db_session, test_user):
    projet = Project(user_id=test_user.id, name="Administratif 2", type=ProjectType.PERSONAL,
                     status=ProjectStatus.ACTIVE, description="L'association.")
    db_session.add(projet)
    await db_session.flush()
    tache = Task(project_id=projet.id, title="Rédiger", task_type=TaskType.DOCUMENT_WRITING,
                 status=TaskStatus.READY)
    db_session.add(tache)
    await db_session.commit()
    texte = await UnifiedOrchestrator(db_session)._fichiers_du_projet(tache, projet, avec_date=False)
    assert "Nous sommes le" not in texte
