"""
Un seul gros travail à la fois sur le modèle principal.

Le 9/12, la tâche 568 (lancée à la main) a attendu 8 min 20 s son premier
token : le modèle principal notait en même temps les articles d'une veille
récurrente (~15 appels de 20-40 s) et préparait les « idées de relance » du
briefing (deux analyses de 5 min). Désormais la notation passe par le modèle
rapide, et le travail de fond attend qu'aucune génération ne tourne.
"""

import inspect

import pytest

from app.models.task import Task, TaskStatus, TaskType
from app.services.daily_review_service import DailyReviewService
from app.services.occupation import generation_en_cours
from app.services.project_analyzer import ProjectAnalyzer
from app.services.unified_orchestrator import UnifiedOrchestrator


async def _projet(client, auth_headers):
    r = await client.post("/api/v1/projects/", json={"name": "Catalogue", "type": "personal"},
                          headers=auth_headers)
    return r.json()["id"]


async def _veille_prete(db_session, projet_id):
    veille = Task(project_id=projet_id, title="Veille news", task_type=TaskType.VEILLE,
                  status=TaskStatus.READY, task_metadata={"auto_generated": True})
    db_session.add(veille)
    await db_session.commit()
    return veille


@pytest.mark.asyncio
async def test_la_veille_attend_pendant_une_generation(client, auth_headers, db_session):
    projet_id = await _projet(client, auth_headers)
    veille = await _veille_prete(db_session, projet_id)
    db_session.add(Task(project_id=projet_id, title="Correction bug", task_type=TaskType.CODE_GENERATION,
                        status=TaskStatus.GENERATING, task_metadata={}))
    await db_session.commit()

    orchestrateur = UnifiedOrchestrator(db_session)
    lancees = []

    async def handle_task(task):
        lancees.append(task.id)
    orchestrateur.handle_task = handle_task

    assert await orchestrateur._process_auto_tasks(batch_size=5) == 0
    assert lancees == []
    await db_session.refresh(veille)
    assert veille.status == TaskStatus.READY  # rien de perdu : elle part au tick suivant


@pytest.mark.asyncio
async def test_la_veille_part_quand_le_modele_est_libre(client, auth_headers, db_session):
    projet_id = await _projet(client, auth_headers)
    veille = await _veille_prete(db_session, projet_id)
    assert await generation_en_cours(db_session) is None

    orchestrateur = UnifiedOrchestrator(db_session)
    lancees = []

    async def handle_task(task):
        lancees.append(task.id)
    orchestrateur.handle_task = handle_task

    assert await orchestrateur._process_auto_tasks(batch_size=5) == 1
    assert lancees == [veille.id]


@pytest.mark.asyncio
async def test_la_suite_du_lot_attend_une_generation_lancee_entre_deux(client, auth_headers, db_session):
    projet_id = await _projet(client, auth_headers)
    premiere = await _veille_prete(db_session, projet_id)
    await _veille_prete(db_session, projet_id)

    orchestrateur = UnifiedOrchestrator(db_session)
    lancees = []

    async def handle_task(task):
        lancees.append(task.id)
        # Tom lance une génération pendant la première veille
        db_session.add(Task(project_id=projet_id, title="Page d'accueil",
                            task_type=TaskType.CODE_GENERATION, status=TaskStatus.GENERATING,
                            task_metadata={}))
        await db_session.flush()
    orchestrateur.handle_task = handle_task

    assert await orchestrateur._process_auto_tasks(batch_size=5) == 1
    assert lancees == [premiere.id]


@pytest.mark.asyncio
async def test_pas_d_idees_de_relance_pendant_une_generation(client, auth_headers, db_session, monkeypatch):
    projet_id = await _projet(client, auth_headers)
    db_session.add(Task(project_id=projet_id, title="Correction bug", task_type=TaskType.CODE_GENERATION,
                        status=TaskStatus.GENERATING, task_metadata={}))
    await db_session.commit()

    service = DailyReviewService(db_session)

    def interdit(*args, **kwargs):
        raise AssertionError("analyse de projet lancée pendant une génération")
    monkeypatch.setattr("app.services.daily_review_service.ProjectAnalyzer", interdit)

    await service._suggest_for_stagnant_projects(1, [object()], [])


@pytest.mark.asyncio
async def test_un_modele_impose_n_est_pas_remplace_par_la_preference(db_session):
    analyseur = ProjectAnalyzer(db_session, user_id=1, model="gemma4:12b-mlx")
    await analyseur._load_user_model_preference(usage="analysis")
    assert analyseur.model == "gemma4:12b-mlx"


def test_la_notation_des_articles_passe_par_le_modele_rapide():
    for handler in (UnifiedOrchestrator._handle_veille, UnifiedOrchestrator._handle_funding_search):
        source = inspect.getsource(handler)
        assert "modele_rapide = self.analyzer._FAST_FALLBACK_MODEL" in source
        appel = source[source.index("analyze_relevance("):]
        appel = appel[:appel.index(")\n")]
        assert "model=modele_rapide" in appel, handler.__name__
    relance = inspect.getsource(DailyReviewService._suggest_for_stagnant_projects)
    assert "model=self.text_generator._FAST_FALLBACK_MODEL" in relance
