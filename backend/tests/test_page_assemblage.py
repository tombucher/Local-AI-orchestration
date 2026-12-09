"""
Un projet web en plusieurs parties a une page qui les réunit toutes.

Projet « Catalogue Expérimentations Visuelles » (18/11) : la navigation et les
deux expériences écrivaient chacune app.js, aucune tâche n'écrivait la page du
catalogue, et le rapport de la tâche « Test et débogage » était devenu
l'index.html. Le catalogue n'a jamais montré qu'une seule expérience.
"""

import pytest
from sqlalchemy import select

from app.models.task import Task, TaskPriority, TaskStatus, TaskType, task_dependencies
from app.services.project_analyzer import ProjectAnalyzer, TaskSuggestion
from app.services.project_export import DOSSIER_ANNEXES, collect_project_files, entry_page
from app.services.project_workspace import (
    PAGE_ASSEMBLAGE, assurer_page_assemblage, besoin_page_assemblage, build_file_plan,
    build_workspace_context, section_de,
)
from app.models.project import Project

TITRES = [
    "Définition de l'architecture technique et choix des dépendances (package.json)",
    "Création du système de navigation par scroll fluide",
    "Développement de la première expérience visuelle 3D",
    "Conception de l'interface minimale et typographie (styles.css)",
    "Développement de la deuxième expérience visuelle 3D",
    "Optimisation des performances et du rendu",
    "Test et débogage sur différents appareils",
]


def _taches(titres):
    return [Task(id=i, title=t, task_type=TaskType.CODE_GENERATION, task_metadata={})
            for i, t in enumerate(titres, start=1)]


def test_le_catalogue_a_besoin_d_une_page():
    taches = _taches(TITRES)
    plan = build_file_plan(taches)
    # Chaque partie a son fichier : plus d'app.js partagé
    scripts = [p for p in plan.values() if p and p.endswith(".js")]
    assert len(scripts) == len(set(scripts)) == 3
    assert besoin_page_assemblage(taches)


def test_pas_de_page_ajoutee_si_le_plan_en_a_une_ou_un_seul_script():
    assert not besoin_page_assemblage(_taches(TITRES + ["Page d'accueil du catalogue (index.html)"]))
    assert not besoin_page_assemblage(_taches(["Développement du moteur (app.js)", "Styles (styles.css)"]))


def test_un_projet_web_qui_ne_nomme_aucun_fichier():
    taches = [Task(id=i, title=t, description=d, task_type=TaskType.CODE_GENERATION, task_metadata={})
              for i, (t, d) in enumerate([
                  ("Création du système de navigation", "Défilement piloté par GSAP ScrollTrigger"),
                  ("Développement de la première expérience", "Formes géométriques, shader WebGL"),
                  ("Développement de la deuxième expérience", "Particules Three.js"),
              ], start=1)]
    plan = build_file_plan(taches)
    assert len({plan[1], plan[2], plan[3]}) == 3 and all(p.endswith(".js") for p in plan.values())
    assert besoin_page_assemblage(taches)
    # Un projet Python qui parle de « site » ne devient pas un projet web
    python = [Task(id=1, title="Développement du scraper", description="Python, récupère le site",
                   task_type=TaskType.CODE_GENERATION, task_metadata={})]
    assert not (build_file_plan(python)[1] or "").endswith(".js")


def test_section_de():
    assert section_de("developpement-de-la-premiere-experience.js") == "developpement-de-la-premiere-experience"
    assert section_de("js/App.Main.js") == "app-main"


async def _projet(client, auth_headers):
    r = await client.post("/api/v1/projects/", json={"name": "Catalogue", "type": "personal"},
                          headers=auth_headers)
    return r.json()["id"]


async def _catalogue(db_session, projet_id):
    suggestions = [TaskSuggestion(title=t, description="", task_type=TaskType.CODE_GENERATION,
                                  priority=TaskPriority.P2) for t in TITRES]
    return await ProjectAnalyzer(db_session).create_tasks_from_suggestions(projet_id, suggestions)


async def _dependances(db_session, task_id):
    return set((await db_session.execute(
        select(task_dependencies.c.depends_on_id).where(task_dependencies.c.task_id == task_id)
    )).scalars().all())


@pytest.mark.asyncio
async def test_le_decoupage_en_taches_ajoute_la_page_d_assemblage(client, auth_headers, db_session):
    projet_id = await _projet(client, auth_headers)
    taches = await _catalogue(db_session, projet_id)

    page = taches[-1]
    assert page.task_metadata == {"artifact_path": PAGE_ASSEMBLAGE, "assemblage": True}
    assert page.status == TaskStatus.CREATED  # c'est Tom qui active
    plan = build_file_plan(taches[:-1])
    parties = {t.id for t in taches[:-1] if plan.get(t.id)}
    assert await _dependances(db_session, page.id) == parties

    # Pas de seconde page à la création suivante, mais la nouvelle partie s'y ajoute
    assert await assurer_page_assemblage(db_session, projet_id) is None
    r = await client.post("/api/v1/tasks/", headers=auth_headers, json={
        "project_id": projet_id, "priority": "P2", "task_type": "code_generation",
        "title": "Développement de la troisième expérience visuelle"})
    assert r.status_code == 201
    pages = (await db_session.execute(select(Task).where(
        Task.project_id == projet_id, Task.title.like("Page d'assemblage%")))).scalars().all()
    assert len(pages) == 1
    assert r.json()["id"] in await _dependances(db_session, page.id)


@pytest.mark.asyncio
async def test_la_page_charge_toutes_les_parties_et_chacune_garde_sa_section(client, auth_headers, db_session):
    projet_id = await _projet(client, auth_headers)
    taches = await _catalogue(db_session, projet_id)
    page, premiere = taches[-1], taches[2]
    plan = build_file_plan(taches)

    contexte_page = (await build_workspace_context(db_session, page)).text
    for t in taches[:-1]:
        chemin = plan.get(t.id)
        if chemin and chemin.endswith(".js"):
            assert f"`{chemin}`" in contexte_page
            assert f'<section id="{section_de(chemin)}">' in contexte_page
    assert "ASSEMBLE tout le projet" in contexte_page

    contexte_partie = (await build_workspace_context(db_session, premiere)).text
    section = section_de(plan[premiere.id])
    assert f"UNIQUEMENT dans `#{section}`" in contexte_partie
    assert f"commencent par `{section}-`" in contexte_partie


@pytest.mark.asyncio
async def test_le_rapport_de_tests_ne_devient_plus_la_page_d_entree(client, auth_headers, db_session):
    projet_id = await _projet(client, auth_headers)
    taches = await _catalogue(db_session, projet_id)
    plan = build_file_plan(taches)
    for t in taches[:5]:
        if plan.get(t.id):
            t.generated_code = "console.log('partie');" if plan[t.id].endswith(".js") else "{}"
            t.status = TaskStatus.COMPLETED
    tests = taches[6]
    assert plan.get(tests.id) is None  # tâche transverse
    tests.generated_code = "=== index.html ===\n<!DOCTYPE html><html><body><h1>Rapport de tests</h1></body></html>"
    tests.status = TaskStatus.COMPLETED
    await db_session.commit()

    projet = await db_session.get(Project, projet_id)
    fichiers = await collect_project_files(db_session, projet)
    chemins = {f.path for f in fichiers.code}
    assert "index.html" not in chemins
    assert any(p.startswith(DOSSIER_ANNEXES) and p.endswith("/index.html") for p in chemins)
    assert entry_page(fichiers) is None  # la page d'assemblage n'est pas encore générée
    assert any("pas encore écrit par sa tâche" in a for a in fichiers.coherence)

    # Une fois générée, c'est elle la page d'entrée
    page = taches[-1]
    page.generated_code = "<!DOCTYPE html><html><body><section id=\"app\"></section></body></html>"
    page.status = TaskStatus.COMPLETED
    await db_session.commit()
    assert entry_page(await collect_project_files(db_session, projet)) == "index.html"
