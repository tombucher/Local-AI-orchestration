"""
Une correction corrige le fichier fautif, à partir de son contenu et de l'erreur exacte.

Cas de la tâche 568 (« Correction bug », projet 209), rejetée six fois pour
« erreur javascript » entre le 18 et le 24/11/2026 :
- le plan de fichiers lui donnait `app-2.js`, un fichier neuf qu'aucune page ne
  charge, au lieu de `app.js` qu'elle devait réparer ;
- au rejet, son code était effacé : chaque essai repartait de zéro ;
- le message d'erreur de l'aperçu n'était pas transmis, seulement « il y a une
  erreur javascript ».
"""

import pytest
from sqlalchemy import select

from app.models.task import Task, TaskStatus, TaskType
from app.services import unified_orchestrator as orchestrateur_module
from app.services.project_workspace import build_file_plan, build_workspace_context, est_correction
from app.services.unified_orchestrator import UnifiedOrchestrator

APP_JS = (
    "const scene = new THREE.Scene();\n"
    "for (let i = 0; i < 10; i++) { cercles.push(TWO_PI * i); }\n"
    "function animer() { requestAnimationFrame(animer); }\n"
)


def _t(id, titre, description=None, chemin=None, code=None):
    return Task(id=id, title=titre, description=description, task_type=TaskType.CODE_GENERATION,
                task_metadata={"artifact_path": chemin} if chemin else {}, generated_code=code)


def test_une_correction_vise_le_fichier_existant_pas_un_doublon():
    taches = [
        _t(554, "Création du système de navigation par scroll"),
        _t(556, "Conception de l'interface", chemin="styles.css"),
        _t(557, "Développement de la deuxième expérience visuelle", chemin="app.js", code=APP_JS),
        _t(568, "Correction bug", "Il y a une erreur javascript au moins dans le code", chemin="app-2.js"),
    ]
    plan = build_file_plan(taches)
    assert plan[568] == "app.js"


def test_une_tache_ordinaire_garde_son_propre_fichier():
    taches = [_t(1, "Script principal", chemin="app.js"), _t(2, "Interactions au clavier en javascript")]
    assert build_file_plan(taches)[2] == "app-2.js"


@pytest.mark.parametrize("titre, description, attendu", [
    ("Correction bug", None, True),
    ("Corriger l'export PNG", None, True),
    ("Réparer le menu", None, True),
    ("Finitions", "Il reste un bug sur mobile", True),
    ("Développement de la scène avec gestion des erreurs js", "corriger les cas limites", False),
    ("Afficher correctement les titres", None, False),
    ("Positions fixes des panneaux", None, False),
])
def test_ce_qui_est_une_correction(titre, description, attendu):
    assert est_correction(_t(1, titre, description)) is attendu


async def _projet(client, auth_headers, db_session):
    r = await client.post("/api/v1/projects/", json={"name": "Catalogue", "type": "personal"},
                          headers=auth_headers)
    projet_id = r.json()["id"]
    source = Task(project_id=projet_id, title="Développement de la deuxième expérience visuelle",
                  task_type=TaskType.CODE_GENERATION, status=TaskStatus.COMPLETED,
                  task_metadata={"artifact_path": "app.js"}, generated_code=APP_JS)
    correction = Task(project_id=projet_id, title="Correction bug", task_type=TaskType.CODE_GENERATION,
                      description="Il y a une erreur javascript au moins dans le code",
                      status=TaskStatus.READY, task_metadata={},
                      validation_notes="Erreurs relevées par la console de l'aperçu (messages exacts) :\n"
                                       "- ReferenceError: TWO_PI is not defined")
    db_session.add_all([source, correction])
    await db_session.commit()
    return source, correction


@pytest.mark.asyncio
async def test_la_correction_voit_le_fichier_fautif_en_entier(client, auth_headers, db_session):
    source, correction = await _projet(client, auth_headers, db_session)

    contexte = await build_workspace_context(db_session, correction)

    assert contexte.own_path == "app.js"
    assert contexte.a_corriger == "app.js"
    assert "Fichier à corriger : `app.js` (version actuelle, complète)" in contexte.text
    assert APP_JS.strip() in contexte.text
    assert "EN ENTIER" in contexte.text
    # Le fichier n'est pas montré deux fois (budget du prompt)
    assert contexte.text.count("cercles.push") == 1


@pytest.mark.asyncio
async def test_ajuster_une_tache_a_un_seul_fichier_corrige_son_code(client, auth_headers, db_session,
                                                                    monkeypatch):
    source, correction = await _projet(client, auth_headers, db_session)
    correction.status = TaskStatus.MANUAL_REVIEW
    correction.generated_code = "// tentative précédente\n" + APP_JS
    correction.task_metadata = {"artifact_path": "app.js"}
    await db_session.commit()

    # « Demander un ajustement » : le frontend envoie le fichier de la tâche
    r = await client.post(f"/api/v1/tasks/{correction.id}/reject", headers=auth_headers,
                          json={"approved": False, "notes": "ReferenceError: TWO_PI is not defined", "fichier": "app.js"})
    assert r.status_code == 200
    await db_session.refresh(correction)
    assert correction.generated_code.startswith("// tentative précédente")
    assert correction.task_metadata["fichier_a_ajuster"] == "app.js"

    # La génération part de CETTE version, et retire la cible une fois corrigé
    vus = []

    class Modele:
        derniere_sortie_tronquee = False

        async def generate_code(self, task, workspace_context=None, **_):
            vus.append(workspace_context)
            return "const scene = new THREE.Scene();\nconst TWO_PI = Math.PI * 2;\n"

    orch = UnifiedOrchestrator(db_session)
    orch.llm_client = Modele()

    async def modele(_user_id):
        return "modele"

    monkeypatch.setattr(orch, "_get_task_model", modele)
    monkeypatch.setattr(orchestrateur_module, "supports_vision", lambda m: False)
    await orch._handle_code_generation(correction)

    assert "// tentative précédente" in vus[0]
    assert "const TWO_PI" in correction.generated_code
    assert "fichier_a_ajuster" not in correction.task_metadata
    assert correction.task_metadata["artifact_path"] == "app.js"


@pytest.mark.asyncio
async def test_rejeter_sans_fichier_efface_toujours(client, auth_headers, db_session):
    source, correction = await _projet(client, auth_headers, db_session)
    correction.status = TaskStatus.MANUAL_REVIEW
    correction.generated_code = APP_JS
    correction.task_metadata = {"artifact_path": "app.js"}
    await db_session.commit()

    r = await client.post(f"/api/v1/tasks/{correction.id}/reject", headers=auth_headers,
                          json={"approved": False, "notes": "Mauvaise piste, recommence"})
    assert r.status_code == 200
    rechargee = (await db_session.execute(select(Task).where(Task.id == correction.id))).scalar_one()
    await db_session.refresh(rechargee)
    assert rechargee.generated_code is None
