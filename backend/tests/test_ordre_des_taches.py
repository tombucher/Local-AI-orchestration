"""
Projet CPIE (16/12) : « Vérifier la cohérence devis ↔ contrat » s'affichait avant
« Relire le devis ». Aucune dépendance (une tâche nouvelle ne pouvait pas dépendre
d'une tâche déjà là) et le chemin critique lisait les tâches sans tri.
"""
import pytest
from sqlalchemy import select

from app.models.project import Project, ProjectStatus, ProjectType
from app.models.task import Task, TaskPriority, TaskStatus, TaskType, task_dependencies
from app.services.project_analyzer import ProjectAnalyzer, TaskSuggestion


async def _projet_avec_deux_taches(db, user_id):
    p = Project(user_id=user_id, name="CPIE", type=ProjectType.PERSONAL, status=ProjectStatus.ACTIVE)
    db.add(p)
    await db.flush()
    devis = Task(project_id=p.id, title="Relire et corriger le devis existant",
                 task_type=TaskType.DOCUMENT_WRITING, status=TaskStatus.CREATED)
    contrat = Task(project_id=p.id, title="Rédiger le contrat principal",
                   task_type=TaskType.DOCUMENT_WRITING, status=TaskStatus.CREATED)
    db.add_all([devis, contrat])
    await db.commit()
    return p, devis, contrat


@pytest.mark.asyncio
async def test_une_nouvelle_tache_depend_d_une_tache_deja_la(db_session, client, auth_headers):
    from app.models.user import User
    user = (await db_session.execute(select(User).where(User.email == "tester@example.com"))).scalar_one()
    p, devis, contrat = await _projet_avec_deux_taches(db_session, user.id)
    analyzer = ProjectAnalyzer(db_session, user_id=user.id)
    [coherence] = await analyzer.create_tasks_from_suggestions(p.id, [TaskSuggestion(
        title="Vérifier la cohérence devis ↔ contrat", description="d", task_type=TaskType.DOCUMENT_WRITING,
        priority=TaskPriority.P1,
        dependency_titles=["Relire et corriger le devis existant", "Rédiger le contrat principal", "Inconnue"])])
    liens = (await db_session.execute(select(task_dependencies.c.depends_on_id)
                                      .where(task_dependencies.c.task_id == coherence.id))).scalars().all()
    assert sorted(liens) == sorted([devis.id, contrat.id])

    # Et la liste du projet la met après elles
    r = await client.get(f"/api/v1/projects/{p.id}/critical-path", headers=auth_headers)
    ordre = [t["task_id"] for t in r.json()["ordered_tasks"]]
    assert ordre.index(coherence.id) > ordre.index(devis.id)


@pytest.mark.asyncio
async def test_sans_dependances_l_ordre_de_creation(db_session, client, auth_headers):
    from app.models.user import User
    user = (await db_session.execute(select(User).where(User.email == "tester@example.com"))).scalar_one()
    p, devis, contrat = await _projet_avec_deux_taches(db_session, user.id)
    devis.status = TaskStatus.GENERATING          # une tâche lancée ne remonte pas en tête
    await db_session.commit()
    r = await client.get(f"/api/v1/projects/{p.id}/critical-path", headers=auth_headers)
    assert [t["task_id"] for t in r.json()["ordered_tasks"]] == [devis.id, contrat.id]
