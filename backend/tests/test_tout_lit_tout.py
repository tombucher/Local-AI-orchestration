"""
« Il faut que tout lise tout » et « une correction de script = 10 tâches,
c'est excessif » (retours de Tom, 13/12).

- Les tâches (code, document, recherche) reçoivent les fichiers du projet, pas
  seulement leurs dépendances ; la discussion du projet aussi.
- « Proposer des tâches à partir de la discussion » sur un projet en cours ne
  refait plus le plan complet : seulement ce que la discussion demande.
"""

from types import SimpleNamespace

import pytest
from sqlalchemy import insert, select

from app.models.ideation_message import MessageRole
from app.models.project import Project, ProjectStatus, ProjectType
from app.models.task import Task, TaskStatus, TaskType, task_dependencies
from app.services import boite_projets as boite
from app.services.ideation_service import IdeationService
from app.services.project_analyzer import MAX_TACHES_SUITE, ProjectAnalyzer
from app.services.project_workspace import est_correction


@pytest.fixture
async def test_user(db_session):
    from app.models.user import User
    user = User(email="tout-lit-tout@example.com", hashed_password="x", full_name="Essai")
    db_session.add(user)
    await db_session.commit()
    return user


def test_regenerer_un_fichier_repart_de_l_existant():
    regen = SimpleNamespace(title="Régénérer le script complet microtypographie-fr.jsx", description="")
    corrige = SimpleNamespace(title="Corriger microtypographie-fr.jsx", description="Erreur ligne 277")
    creation = SimpleNamespace(title="Développement du module exposants", description="avec gestion des erreurs")
    assert est_correction(regen) and est_correction(corrige)
    assert not est_correction(creation)


async def _projet(db, user_id, statut=ProjectStatus.ACTIVE):
    projet = Project(user_id=user_id, name="Script microtypographie française InDesign",
                     type=ProjectType.PERSONAL, status=statut, description="Un script InDesign.")
    db.add(projet)
    await db.flush()
    return projet


def _tache(projet, titre, type_, contenu=None, **kw):
    return Task(project_id=projet.id, title=titre, task_type=type_, generated_code=contenu,
                status=TaskStatus.COMPLETED if contenu else TaskStatus.READY, **kw)


@pytest.mark.asyncio
async def test_une_tache_lit_les_fichiers_du_projet(db_session, test_user):
    projet = await _projet(db_session, test_user.id)
    regles = _tache(projet, "Référentiel des règles", TaskType.DOCUMENT_WRITING, "Espace fine avant ; : ! ?")
    archi = _tache(projet, "Architecture technique", TaskType.DOCUMENT_WRITING, "Utiliser findGrep / changeGrep.")
    code = _tache(projet, "Script principal", TaskType.CODE_GENERATION, "// début du script\nvar doc = app.activeDocument;\n",
                  task_metadata={"artifact_path": "microtypographie-fr.jsx"})
    cible = _tache(projet, "Documentation utilisateur", TaskType.DOCUMENT_WRITING)
    db_session.add_all([regles, archi, code, cible])
    await db_session.flush()
    # Le référentiel est une dépendance : il arrive déjà par le contexte amont
    await db_session.execute(insert(task_dependencies).values(task_id=cible.id, depends_on_id=regles.id))
    await db_session.commit()

    texte, lus = await boite.fichiers_pour_une_tache(db_session, cible, projet)
    assert "findGrep" in texte                    # un document qui n'est pas une dépendance
    assert "Espace fine" not in texte             # la dépendance n'est pas répétée
    assert "app.activeDocument" in texte          # l'en-tête du code, pour un document
    assert "microtypographie-fr.jsx" in lus

    # Une tâche de code a déjà le code par le plan de fichiers : seulement les documents
    texte, _ = await boite.fichiers_pour_une_tache(db_session, cible, projet, avec_code=False)
    assert "findGrep" in texte and "app.activeDocument" not in texte


@pytest.mark.asyncio
async def test_la_discussion_du_projet_voit_ses_fichiers(db_session, test_user):
    projet = await _projet(db_session, test_user.id)
    db_session.add(_tache(projet, "Guide d'installation", TaskType.DOCUMENT_WRITING,
                          "Copier le script dans Scripts Panel."))
    await db_session.commit()

    service = IdeationService(db_session, user_id=test_user.id)
    messages = [{"role": "system", "content": "Tu es un partenaire créatif."}]
    historique = [SimpleNamespace(role=MessageRole.USER, content="Au lancement : Syntax error ligne 277")]
    await service._avec_le_dossier(projet.id, messages, historique)
    systeme = messages[0]["content"]
    assert "Scripts Panel" in systeme
    assert "Ne dis JAMAIS que tu n'as pas accès" in systeme
    assert "N'écris pas GENERATE_TASKS" in systeme
    await db_session.commit()   # fait par l'enregistrement de la réponse, dans la vraie discussion
    assert projet.file_journal[0]["qui"] == "la discussion"

    # Un projet en idéation n'a pas encore de dossier : rien n'est ajouté
    neuf = await _projet(db_session, test_user.id, ProjectStatus.IDEATION)
    messages = [{"role": "system", "content": "x"}]
    await service._avec_le_dossier(neuf.id, messages, historique)
    assert messages[0]["content"] == "x"


@pytest.mark.asyncio
async def test_depuis_la_discussion_seulement_ce_qu_elle_demande(db_session, test_user, monkeypatch):
    """13/12 : « régénère le fichier dans une tâche » → 10 tâches et 2 veilles."""
    projet = await _projet(db_session, test_user.id)
    db_session.add(_tache(projet, "Module des exposants", TaskType.CODE_GENERATION, "// exposants\n",
                          task_metadata={"artifact_path": "microtypographie-fr.jsx"}))
    projet.ideation_transcript = [
        {"role": "USER", "content": "Au lancement : Syntax error ligne 277", "meta": {}},
        {"role": "ASSISTANT", "content": "C'est un échappement de backslash dans replace().", "meta": {}},
        {"role": "USER", "content": "Régénère le fichier dans une tâche, en repartant de celui des productions.", "meta": {}},
    ]
    await db_session.commit()

    vus = []

    async def faux_modele(self, usage="task_generation"):
        self.model = "faux"

    async def fausse_analyse(self, project_context, ideation_context=None, prompt=None):
        vus.append(prompt)
        tache = {"title": "Corriger microtypographie-fr.jsx", "description": "d", "task_type": "code_generation",
                 "priority": "P1"}
        return {"summary": "s", "tasks": [dict(tache, title=f"Tâche {i}") for i in range(10)],
                "veille": [{"scope": "tech", "keywords": ["InDesign"], "scan_frequency": "weekly", "reason": "r"}]}

    monkeypatch.setattr(ProjectAnalyzer, "_load_user_model_preference", faux_modele)
    monkeypatch.setattr(ProjectAnalyzer, "_generate_analysis", fausse_analyse)

    analyse = await ProjectAnalyzer(db_session, user_id=test_user.id).analyze_project(projet.id, depuis_discussion=True)
    assert len(analyse.task_suggestions) == MAX_TACHES_SUITE
    assert analyse.veille_suggestions == []
    prompt = vus[-1]
    assert "Régénère le fichier dans une tâche" in prompt.split("SA DEMANDE")[1]
    assert "Module des exposants" in prompt                  # ce qui existe déjà, par son titre
    assert "microtypographie-fr.jsx" in prompt               # les fichiers, par leur chemin
    assert "UNE seule tâche" in prompt

    # Le menu « Proposer des tâches (analyse IA) » garde le plan complet
    analyse = await ProjectAnalyzer(db_session, user_id=test_user.id).analyze_project(projet.id)
    assert vus[-1] is None and len(analyse.task_suggestions) == 10


@pytest.mark.asyncio
async def test_un_fichier_nomme_par_la_tache_est_donne_en_entier(db_session, test_user):
    """13/12 : « Examiner le fichier microtypographie-fr.jsx (erreur ligne 277) »
    répondait « le fichier source n'a pas été fourni » : il n'en voyait que le début."""
    projet = await _projet(db_session, test_user.id)
    lignes = [f"var regle{i} = {i};" for i in range(1, 301)]
    lignes[276] = 'return str.replace(/[.*+?^${}()|[\\]\\\\]/g, "\\\\$&");  // la ligne 277'
    script = _tache(projet, "Script principal", TaskType.CODE_GENERATION, "\n".join(lignes) + "\n",
                    task_metadata={"artifact_path": "microtypographie-fr.jsx"})
    analyse = _tache(projet, "Analyser le fichier source existant", TaskType.RESEARCH,
                     description="Examiner le fichier microtypographie-fr.jsx actuel, erreur ligne 277.")
    db_session.add_all([script, analyse])
    await db_session.flush()
    # Même produit par une dépendance : la tâche le nomme, il est donné en entier
    await db_session.execute(insert(task_dependencies).values(task_id=analyse.id, depends_on_id=script.id))
    await db_session.commit()

    texte, lus = await boite.fichiers_pour_une_tache(db_session, analyse, projet)
    assert "EN ENTIER" in texte and "microtypographie-fr.jsx" in lus
    assert " 277 | return str.replace" in texte          # numéroté, pour retrouver « la ligne 277 »
    assert " 300 | var regle300" in texte

    # Une tâche de code qui le corrige l'a déjà en entier par le workspace : pas de doublon
    texte, _ = await boite.fichiers_pour_une_tache(db_session, analyse, projet, avec_code=False,
                                                   deja=["microtypographie-fr.jsx"])
    assert "var regle300" not in texte


@pytest.mark.asyncio
async def test_un_long_script_n_est_pas_coupe(db_session, test_user, monkeypatch):
    """13/12 : coupé à la ligne 980, le script « n'avait pas de point d'entrée »."""
    projet = await _projet(db_session, test_user.id)
    lignes = [f"var regle{i} = '{'x' * 20}';" for i in range(1, 1162)] + ["appliquerMicrotypographie();"]
    db_session.add(_tache(projet, "Script principal", TaskType.CODE_GENERATION, "\n".join(lignes),
                          task_metadata={"artifact_path": "microtypographie-fr.jsx"}))
    analyse = _tache(projet, "Analyser microtypographie-fr.jsx", TaskType.RESEARCH)
    db_session.add(analyse)
    await db_session.commit()
    texte, _ = await boite.fichiers_pour_une_tache(db_session, analyse, projet)
    assert "1162 | appliquerMicrotypographie();" in texte and "COUPÉ" not in texte

    # Trop long malgré tout : on le dit, pour qu'il ne conclue pas à un fichier tronqué
    monkeypatch.setattr(boite, "MAX_FICHIER_CITE", 5000)
    texte, _ = await boite.fichiers_pour_une_tache(db_session, analyse, projet)
    assert "le vrai fichier continue, 1162 lignes en tout" in texte
