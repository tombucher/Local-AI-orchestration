"""
Briefing du matin : réponse dimensionnée au nombre de projets, repli signalé.

Du 29/09 au 01/12/2026, les 30 briefings enregistrés étaient le texte de
secours (« Tu as 22 projet(s) en cours. La voie est libre… »). Cause rejouée
sur le prompt réel du 01/12 : 22 projets, réponse limitée à 800 tokens,
`done_reason: length`, JSON coupé donc illisible. L'échec n'était qu'un
`print`, et rien à l'écran ne distinguait le texte de secours d'un vrai briefing.
"""

import json

import pytest

from app.models.daily_report import DailyReport as DailyReportModel
from app.services import briefing
from app.services.daily_review_service import DailyReviewService, ProjectStatus


def _projets(n):
    return [
        ProjectStatus(
            project_id=i, project_name=f"Projet {i}", total_tasks=4, completed_tasks=1,
            in_progress_tasks=0, ready_tasks=2, failed_tasks=0, completion_rate=25.0,
            p1_tasks=1, health_status="healthy", ready_task_titles=[f"Tâche {i}"],
        )
        for i in range(n)
    ]


class GenerateurFactice:
    _FAST_FALLBACK_MODEL = "gemma4:12b-mlx"

    def __init__(self, reponse):
        self.reponse = reponse
        self.sorties = []

    async def _generate_text_async(self, prompt, model=None, sortie=800):
        self.sorties.append(sortie)
        return self.reponse


def test_la_reponse_grandit_avec_le_nombre_de_projets():
    # Mesuré le 09/12 : il fallait ~1 300 tokens pour 22 projets, 800 étaient accordés
    assert DailyReviewService.sortie_briefing(22) >= 1300 * 1.5
    assert DailyReviewService.sortie_briefing(3) >= 800
    assert DailyReviewService.sortie_briefing(40) > DailyReviewService.sortie_briefing(20)


@pytest.mark.asyncio
async def test_un_json_coupe_donne_un_briefing_de_secours_signale(db_session):
    service = DailyReviewService(db_session)
    coupe = '{"summary": "Bonjour", "top_priorities": ["Relire"], "projects": [{"name": "Projet 1", "next_obv'
    service.text_generator = GenerateurFactice(coupe)

    resume = await service._generate_ai_summary(999_999, _projets(22), [])

    assert resume["fallback_reason"] == "la réponse du modèle était incomplète ou illisible"
    assert resume["summary"].startswith("Tu as 22 projet(s)")
    assert service.text_generator.sorties == [DailyReviewService.sortie_briefing(22)]


@pytest.mark.asyncio
async def test_un_vrai_briefing_n_est_pas_marque(db_session):
    service = DailyReviewService(db_session)
    projets = _projets(2)
    service.text_generator = GenerateurFactice(json.dumps({
        "summary": "Deux projets t'attendent.", "top_priorities": ["Relire la tâche 0"],
        "projects": [{"name": "Projet 0", "next_obvious_action": "Ouvrir la tâche 0"}],
        "recommendations": [],
    }))

    resume = await service._generate_ai_summary(999_999, projets, [])

    assert "fallback_reason" not in resume
    assert projets[0].next_obvious_action == "Ouvrir la tâche 0"


@pytest.mark.asyncio
async def test_le_repli_est_visible_dans_l_api(client, auth_headers, db_session):
    moi = (await client.get("/api/v1/auth/me", headers=auth_headers)).json()["id"]
    db_session.add(DailyReportModel(
        user_id=moi, date=briefing.today_local(), summary="Tu as 3 projet(s) en cours.",
        total_projects=3, active_projects=3, total_tasks=9, completed_today=0, blockers_count=0,
        projects_analysis=[], top_priorities=[], recommendations=[],
        fallback_reason="le modèle n'a pas répondu",
    ))
    await db_session.commit()

    r = await client.get("/api/v1/reports/daily/latest", headers=auth_headers)
    assert r.status_code == 200
    assert r.json()["fallback_reason"] == "le modèle n'a pas répondu"
