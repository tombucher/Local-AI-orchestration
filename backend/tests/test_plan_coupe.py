"""
Plan de tâches coupé par la limite de longueur (16/12, projet CPIE de Tom) :
32 000 caractères de JSON coupés en plein milieu, tout était jeté, zéro tâche.
"""
import json

import pytest

from app.services.project_analyzer import ProjectAnalyzer


def _plan_coupe():
    plan = {"summary": "Site du \"CPIE\"", "tasks": [
        {"title": f"Tâche {i}", "description": "d", "task_type": "document_writing",
         "priority": "P1", "subtasks": ["a", "b"], "dependency_titles": []} for i in range(5)],
        "veille": []}
    texte = json.dumps(plan, ensure_ascii=False, indent=2)
    return texte[:texte.index('"Tâche 4"') + 30]


def test_les_taches_completes_sont_gardees():
    r = ProjectAnalyzer._recuperer_json_coupe(_plan_coupe())
    assert r["summary"] == 'Site du "CPIE"'
    assert [t["title"] for t in r["tasks"]] == [f"Tâche {i}" for i in range(4)]
    assert ProjectAnalyzer._recuperer_json_coupe('{"summary": "x", "tasks": [ {"title": "A"') is None


@pytest.mark.asyncio
async def test_l_analyse_rend_les_taches_d_un_plan_coupe(monkeypatch):
    analyzer = ProjectAnalyzer.__new__(ProjectAnalyzer)
    analyzer.model, analyzer._model_loaded, analyzer.user_id = "m", True, None

    async def faux_chat(messages, options):
        return _plan_coupe()

    async def rien(usage):
        return None

    monkeypatch.setattr(analyzer, "_chat", faux_chat)
    monkeypatch.setattr(analyzer, "_load_user_model_preference", rien)
    analyse = await analyzer._generate_analysis({"name": "CPIE", "description": "Site", "task_count": 0})
    assert len(analyse["tasks"]) == 4
