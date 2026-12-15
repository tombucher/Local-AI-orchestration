"""
Résumés de projet (lot 1 de l'assistant du matin).

L'assistant choisira un projet à partir de ces résumés : un projet par appel,
réponse validée par schéma, rien d'inventé (un id de tâche cité doit exister),
refaits seulement quand les sources changent et que la machine est libre. La
question d'un résumé complète la fiche : modification montrée avant d'être écrite.
"""

import json
import os
import time

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.models.project import Project
from app.models.project_summary import ProjectSummary
from app.models.task import Task, TaskPriority, TaskStatus, TaskType, task_dependencies
from app.models.user_settings import UserSettings
from app.services import project_summary as ps

RESUME = {
    "etat": "Le cahier des charges est à écrire.",
    "blocage": "",
    "prochain_geste": "Lister les formats à produire.",
    "tache_id": None,
    "duree": "1 h",
    "qui": "toi",
    "ia_peut_preparer": "Un brouillon de cahier des charges.",
    "manques": ["Quels formats ?", "  ", "Pour quel site ?"],
    "question": "Quel format en premier ?",
}


class ClientFactice:
    """Remplace le client Ollama : rend les réponses prévues, une par appel."""

    def __init__(self, *reponses):
        self.reponses = list(reponses)
        self.appels = []

    def chat(self, **kwargs):
        self.appels.append(kwargs)
        contenu = self.reponses.pop(0) if self.reponses else json.dumps(RESUME)
        return {"message": {"content": contenu}, "done_reason": "stop"}


@pytest.fixture(autouse=True)
def sans_ollama(monkeypatch):
    monkeypatch.setattr(ps, "llm_limits", lambda model, prompt, sortie, plafond=None: {"num_ctx": 8192, "num_predict": sortie})
    monkeypatch.setattr(ps, "think_kwargs", lambda model: {})
    monkeypatch.setattr(ps, "resolve_model", lambda prefere, usage="": prefere or "repli")


async def _projet(client, auth_headers, db_session, **champs):
    r = await client.post("/api/v1/projects/", json={"name": "Plugin Kirby", "type": "personal",
                                                     "description": "Un plugin. À préciser : quels formats ?"},
                          headers=auth_headers)
    projet = await db_session.get(Project, r.json()["id"])
    for cle, valeur in champs.items():
        setattr(projet, cle, valeur)
    await db_session.commit()
    return projet


# ------------------------------------------------------------------ schéma --

def test_le_schema_nettoie_et_refuse():
    resume = ps.ResumeProjet.model_validate(RESUME)
    assert resume.blocage is None                       # chaîne vide → null
    assert resume.manques == ["Quels formats ?", "Pour quel site ?"]
    with pytest.raises(ValidationError):
        ps.ResumeProjet.model_validate({**RESUME, "duree": "2 jours"})  # durées fixes
    with pytest.raises(ValidationError):
        ps.ResumeProjet.model_validate({**RESUME, "prochain_geste": "  "})
    assert set(ps.SCHEMA["properties"]) >= {"etat", "prochain_geste", "duree", "qui", "manques", "question"}


def test_une_tache_inventee_est_retiree():
    ouverte = Task(id=12, title="Cahier des charges")
    resume = ps.ResumeProjet.model_validate({**RESUME, "tache_id": 99})
    assert ps.verifier(resume, [ouverte]).tache_id is None
    assert ps.verifier(resume.model_copy(update={"tache_id": 12}), [ouverte]).tache_id == 12


# ----------------------------------------------------------------- sources --

def test_fichiers_recents(tmp_path):
    (tmp_path / "Production").mkdir()
    (tmp_path / "Production" / "app.js").write_text("x")
    (tmp_path / ".cache").mkdir()
    (tmp_path / ".cache" / "y").write_text("y")
    fiche = tmp_path / "Projet.md"
    fiche.write_text("# Projet")
    ancien, recent = tmp_path / "notes.txt", tmp_path / "maquette.png"
    ancien.write_text("a")
    recent.write_text("b")
    os.utime(ancien, (time.time() - 86400 * 30,) * 2)

    liste = ps.fichiers_recents(tmp_path, {fiche})
    assert [l.split(" — ")[0] for l in liste] == ["maquette.png", "notes.txt"]


@pytest.mark.asyncio
async def test_les_sources_montrent_les_taches_et_ce_qui_les_bloque(client, auth_headers, db_session):
    projet = await _projet(client, auth_headers, db_session)
    cahier = Task(project_id=projet.id, title="Cahier des charges", task_type=TaskType.DOCUMENT_WRITING,
                  status=TaskStatus.CREATED, priority=TaskPriority.P1, task_metadata={})
    proto = Task(project_id=projet.id, title="Prototype", task_type=TaskType.CODE_GENERATION,
                 status=TaskStatus.CREATED, priority=TaskPriority.P2, task_metadata={})
    db_session.add_all([cahier, proto])
    await db_session.flush()
    await db_session.execute(task_dependencies.insert().values(task_id=proto.id, depends_on_id=cahier.id))
    await db_session.commit()

    sources = await ps.sources_du_projet(db_session, projet)
    assert f"#{cahier.id} Cahier des charges" in sources
    assert f"attend les tâches #{cahier.id}" in sources
    assert "n'a pas de fiche" in sources
    # Même projet, mêmes sources : l'empreinte ne bouge pas d'un appel à l'autre
    assert ps.empreinte(sources) == ps.empreinte(await ps.sources_du_projet(db_session, projet))
    projet.description = "Un plugin pour les affiches."
    await db_session.commit()
    assert ps.empreinte(sources) != ps.empreinte(await ps.sources_du_projet(db_session, projet))


def test_une_nouvelle_consigne_fait_refaire_les_resumes(monkeypatch):
    avant = ps.empreinte("mêmes sources")
    monkeypatch.setattr(ps, "VERSION_CONSIGNE", ps.VERSION_CONSIGNE + 1)
    assert ps.empreinte("mêmes sources") != avant


@pytest.mark.asyncio
async def test_les_taches_terminees_ne_sont_pas_des_chantiers_en_cours(client, auth_headers, db_session):
    projet = await _projet(client, auth_headers, db_session)
    db_session.add_all([
        Task(project_id=projet.id, title="Première expérience", task_type=TaskType.CODE_GENERATION,
             status=TaskStatus.COMPLETED, task_metadata={}),
        Task(project_id=projet.id, title="Page du catalogue", task_type=TaskType.CODE_GENERATION,
             status=TaskStatus.CREATED, task_metadata={}),
    ])
    await db_session.commit()
    sources = await ps.sources_du_projet(db_session, projet)
    assert "Chantiers en cours : Page du catalogue" in sources
    assert "Chantiers terminés : Première expérience" in sources


# ------------------------------------------------------------- rafraîchir --

@pytest.mark.asyncio
async def test_le_resume_est_refait_seulement_quand_le_projet_change(client, auth_headers, db_session):
    projet = await _projet(client, auth_headers, db_session)
    faux = ClientFactice()

    ligne = await ps.rafraichir(db_session, projet, client=faux)
    assert ligne.contenu["prochain_geste"] == "Lister les formats à produire."
    assert ligne.erreur is None and len(faux.appels) == 1
    assert faux.appels[0]["format"] == ps.SCHEMA  # la réponse est contrainte par le schéma

    assert await ps.rafraichir(db_session, projet, client=faux) is None  # rien n'a changé
    assert len(faux.appels) == 1
    assert await ps.rafraichir(db_session, projet, force=True, client=faux) is not None
    projet.description = "Un plugin pour les affiches."
    await db_session.commit()
    assert await ps.rafraichir(db_session, projet, client=faux) is not None
    assert len(faux.appels) == 3


@pytest.mark.asyncio
async def test_une_reponse_hors_schema_garde_le_resume_precedent(client, auth_headers, db_session):
    projet = await _projet(client, auth_headers, db_session)
    await ps.rafraichir(db_session, projet, client=ClientFactice())
    faux = ClientFactice("pas du json", json.dumps({**RESUME, "duree": "trois jours"}))

    ligne = await ps.rafraichir(db_session, projet, force=True, client=faux)
    assert len(faux.appels) == 2                     # une seconde chance, pas plus
    assert "hors schéma" in ligne.erreur
    assert ligne.contenu["etat"] == RESUME["etat"]   # l'ancien résumé reste
    # Et le passage automatique attend avant de réessayer
    assert projet.id not in [p.id for p in await ps.projets_a_resumer(db_session)]


@pytest.mark.asyncio
async def test_le_modele_des_resumes(client, auth_headers, db_session):
    projet = await _projet(client, auth_headers, db_session)
    db_session.add(UserSettings(user_id=projet.user_id, ollama_model_code="code",
                                ollama_model_analysis="analyse"))
    await db_session.commit()
    assert await ps.modele_des_resumes(db_session, projet.user_id) == "analyse"
    reglages = (await db_session.execute(
        select(UserSettings).where(UserSettings.user_id == projet.user_id))).scalar_one()
    reglages.ollama_model_summary = "qwen-resumes"
    await db_session.commit()
    assert await ps.modele_des_resumes(db_session, projet.user_id) == "qwen-resumes"


@pytest.mark.asyncio
async def test_pas_de_resume_pendant_une_generation(client, auth_headers, db_session, monkeypatch):
    projet = await _projet(client, auth_headers, db_session)
    db_session.add(Task(project_id=projet.id, title="Correction", task_type=TaskType.CODE_GENERATION,
                        status=TaskStatus.GENERATING, task_metadata={}))
    await db_session.commit()

    async def interdit(*args, **kwargs):
        raise AssertionError("résumé lancé pendant une génération")
    monkeypatch.setattr(ps, "rafraichir", interdit)
    assert await ps.revoir(db_session, [projet.id]) == 0


# --------------------------------------------------------------------- API --

@pytest.mark.asyncio
async def test_la_liste_ne_montre_que_les_projets_en_cours(client, auth_headers, db_session):
    from app.models.project import ProjectStatus
    actif = await _projet(client, auth_headers, db_session, status=ProjectStatus.ACTIVE)
    await _projet(client, auth_headers, db_session, status=ProjectStatus.ARCHIVED, name="Ancien")
    await ps.rafraichir(db_session, actif, client=ClientFactice())

    r = await client.get("/api/v1/resumes", headers=auth_headers)
    assert r.status_code == 200
    assert [x["project_id"] for x in r.json()] == [actif.id]
    assert r.json()[0]["contenu"]["duree"] == "1 h"


@pytest.mark.asyncio
async def test_la_reponse_est_montree_avant_d_etre_ecrite(client, auth_headers, db_session, monkeypatch):
    from app.models.project import ProjectStatus
    from app.services.modules.analyzer import AnalyzerModule
    projet = await _projet(client, auth_headers, db_session, status=ProjectStatus.ACTIVE)

    async def reecrit(self, prompt, model=None, sortie=800):
        assert "Quel format en premier ?" in prompt and "Les affiches" in prompt
        return "Un plugin. Formats prioritaires : les affiches."
    monkeypatch.setattr(AnalyzerModule, "_generate_text_async", reecrit)
    lancees = []
    monkeypatch.setattr("app.api.v1.resumes._refaire", lambda pid: lancees.append(pid) or _rien())

    question = {"question": "Quel format en premier ?", "reponse": "Les affiches"}
    r = await client.post(f"/api/v1/resumes/{projet.id}/precision/proposer", json=question, headers=auth_headers)
    assert r.status_code == 200
    assert r.json()["proposee"] == "Un plugin. Formats prioritaires : les affiches."
    await db_session.refresh(projet)
    assert projet.description == "Un plugin. À préciser : quels formats ?"  # rien d'écrit

    r = await client.post(f"/api/v1/resumes/{projet.id}/precision/appliquer", headers=auth_headers,
                          json={**question, "description": "Un plugin. Formats prioritaires : les affiches (A3)."})
    assert r.status_code == 200 and r.json()["unchanged"] is False
    await db_session.refresh(projet)
    assert projet.description == "Un plugin. Formats prioritaires : les affiches (A3)."  # retouché par Tom
    assert projet.description_history[-1]["previous"] == "Un plugin. À préciser : quels formats ?"
    assert projet.description_history[-1]["question"] == "Quel format en premier ?"
    assert lancees == [projet.id]  # le résumé est refait aussitôt


async def _rien():
    return None


@pytest.mark.asyncio
async def test_le_projet_d_un_autre_compte_est_introuvable(client, auth_headers):
    identifiants = {"email": "autre-compte@example.com", "password": "Autre-compte-123"}
    await client.post("/api/v1/auth/register", json={**identifiants, "full_name": "Autre"})
    jeton = (await client.post("/api/v1/auth/login", json=identifiants)).json()["access_token"]
    r = await client.post("/api/v1/projects/", json={"name": "Le sien", "type": "personal"},
                          headers={"Authorization": f"Bearer {jeton}"})
    r = await client.post(f"/api/v1/resumes/{r.json()['id']}/refaire", headers=auth_headers)
    assert r.status_code == 404


# ------------------------------------------- à la modification (15/12) --
# Plus de passage sur tous les projets toutes les 15 min : un résumé n'est revu
# que quand son projet change.

@pytest.fixture
async def suivi(monkeypatch):
    """Comme `demarrer`, sans lancer la boucle qui appellerait le modèle."""
    import asyncio
    monkeypatch.setattr(ps, "_loop", asyncio.get_running_loop())
    monkeypatch.setattr(ps, "_reveil", asyncio.Event())
    ps._a_refaire.clear()
    ps._dossiers.clear()
    yield ps._a_refaire
    ps._a_refaire.clear()
    ps._dossiers.clear()


@pytest.mark.asyncio
async def test_meme_date_de_creation_meme_ordre(client, auth_headers, db_session):
    """Des tâches créées ensemble ont la même date : Postgres les rendait dans un
    ordre changeant, l'empreinte changeait et 2 à 11 résumés étaient refaits pour
    rien toutes les 15 min."""
    from datetime import datetime, timezone
    projet = await _projet(client, auth_headers, db_session)
    meme = datetime(2026, 12, 1, tzinfo=timezone.utc)
    for titre in ("Alpha", "Bravo", "Charlie"):
        db_session.add(Task(project_id=projet.id, title=titre, task_type=TaskType.RESEARCH,
                            status=TaskStatus.CREATED, created_at=meme, task_metadata={}))
    await db_session.commit()
    sources = await ps.sources_du_projet(db_session, projet)
    assert "Chantiers en cours : Charlie ; Bravo ; Alpha" in sources
    # Une modification d'une tâche (qui déplace sa ligne dans Postgres) ne change rien
    bravo = (await db_session.execute(select(Task).where(Task.title == "Bravo"))).scalars().one()
    bravo.user_notes = None
    bravo.priority = bravo.priority
    await db_session.commit()
    assert await ps.sources_du_projet(db_session, projet) == sources


@pytest.mark.asyncio
async def test_une_modification_du_projet_fait_revoir_son_resume(client, auth_headers, db_session, suivi):
    projet = await _projet(client, auth_headers, db_session)  # création → marqué
    assert projet.id in suivi
    suivi.clear()

    db_session.add(Task(project_id=projet.id, title="Maquette", task_type=TaskType.CODE_GENERATION,
                        status=TaskStatus.CREATED, task_metadata={}))
    await db_session.commit()
    assert list(suivi) == [projet.id]
    suivi.clear()

    # Écrire le résumé lui-même ne compte pas : sinon il se referait sans fin
    await ps.rafraichir(db_session, projet, client=ClientFactice())
    assert not suivi
    # Une écriture annulée non plus
    projet.description = "Autre chose"
    await db_session.flush()
    await db_session.rollback()
    assert not suivi


@pytest.mark.asyncio
async def test_sans_demarrage_rien_n_est_suivi(client, auth_headers, db_session):
    ps._a_refaire.clear()
    await _projet(client, auth_headers, db_session)
    assert not ps._a_refaire


@pytest.mark.asyncio
async def test_un_fichier_change_dans_le_dossier(suivi):
    ps.noter_dossier(7, ["notes.md — modifié le 14/12/2026"])   # premier passage : on retient
    assert not suivi
    ps.noter_dossier(7, ["notes.md — modifié le 14/12/2026"])
    assert not suivi
    ps.noter_dossier(7, ["photo.jpg — modifié le 15/12/2026", "notes.md — modifié le 14/12/2026"])
    assert list(suivi) == [7]


@pytest.mark.asyncio
async def test_revoir_n_appelle_le_modele_que_si_le_projet_a_change(client, auth_headers, db_session, monkeypatch):
    from app.models.project import ProjectStatus
    projet = await _projet(client, auth_headers, db_session, status=ProjectStatus.ACTIVE)
    faux = ClientFactice()
    appels = []
    vrai = ps.rafraichir

    async def rafraichir(db, p, force=False, client=None):
        appels.append(p.id)
        return await vrai(db, p, client=faux)
    monkeypatch.setattr(ps, "rafraichir", rafraichir)
    assert await ps.revoir(db_session, [projet.id, 999999]) == 1   # projet supprimé : ignoré
    assert await ps.revoir(db_session, [projet.id]) == 0           # rien n'a changé
    assert len(faux.appels) == 1 and appels == [projet.id, projet.id]
