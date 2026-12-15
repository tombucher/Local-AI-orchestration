"""
La boîte Projets (retour de Tom, 13/12) : au café, « où sont les fichiers du
projet de micro typographie, comment lancer le script ? » obtenait « je n'ai pas
accès à tes fichiers ». Le café lit maintenant le dossier du projet dont il parle,
et le note dans le journal du projet.
"""

import json
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models.project import Project
from app.models.task import Task, TaskStatus, TaskType
from app.services import assistant_conversation as conversation
from app.services import boite_projets as boite
from app.services import project_folders as pf

from tests.test_assistant_conversation import faux, parler, sans_ollama, tour  # noqa: F401


def _p(i, nom):
    return SimpleNamespace(id=i, name=nom)


def test_on_reconnait_le_projet_dont_il_parle():
    projets = [_p(1, "Script microtypographie française InDesign"), _p(2, "Site du studio"),
               _p(3, "Script de sauvegarde des photos")]
    assert [p.id for p in boite.projets_evoques("où sont les fichiers du projet de micro typographie ?", projets)] == [1]
    assert [p.id for p in boite.projets_evoques("comment lancer ce script InDesign", projets)] == [1]
    # « script » désigne deux projets : pas assez pour choisir
    assert boite.projets_evoques("le script ne marche pas", projets) == []
    assert boite.projets_evoques("Bonjour, j'ai une journée chargée", projets) == []


@pytest.mark.asyncio
async def test_le_cafe_lit_le_dossier_du_projet(client, auth_headers, db_session, faux):
    pid = (await client.post("/api/v1/projects/", json={"name": "Script microtypographie française InDesign",
                                                        "type": "personal"}, headers=auth_headers)).json()["id"]
    db_session.add(Task(project_id=pid, title="Documentation utilisateur", task_type=TaskType.DOCUMENT_WRITING,
                        status=TaskStatus.COMPLETED,
                        generated_code="## Installation\n\nCopier le script dans le dossier Scripts Panel d'InDesign."))
    db_session.add(Task(project_id=pid, title="Module espaces insécables", task_type=TaskType.CODE_GENERATION,
                        status=TaskStatus.COMPLETED, task_metadata={"artifact_path": "microtypographie-fr.jsx"},
                        generated_code="// Usage : #target indesign, puis Fenêtre > Utilitaires > Scripts\n"
                                       "function espacesInsecables(doc) {\n  var t = doc.stories;\n  return t;\n}\n"))
    await db_session.commit()

    faux.reponses.append(tour("D'après « Documentation utilisateur », copie le script dans Scripts Panel."))
    r = await parler(client, auth_headers, "Où sont les fichiers du projet de micro typographie, et comment je lance le script ?")
    assert r.status_code == 200

    appel = faux.appels[-1]
    systeme = appel["messages"][0]["content"]
    assert "Scripts Panel" in systeme                          # le document est lu
    assert "#target indesign" in systeme                       # l'en-tête du code aussi
    assert "Pas encore sur son Mac" in systeme                 # et il sait où ils sont
    assert "Ne dis JAMAIS que tu n'as pas accès" in systeme
    assert appel["format"]["properties"]["message"]["maxLength"] > 1000   # des étapes, pas 2 phrases

    projet = (await db_session.execute(select(Project).where(Project.id == pid))).scalars().one()
    await db_session.refresh(projet)
    assert projet.file_journal[0]["qui"] == "le café"
    assert any("documentation-utilisateur" in f for f in projet.file_journal[0]["fichiers"])

    # La suite de la conversation parle encore du même projet (« et l'autre fichier ? »)…
    faux.reponses.append(tour("C'est exposants.jsx."))
    await parler(client, auth_headers, "Et l'autre fichier ?")
    assert "LE DOSSIER DU PROJET" in faux.appels[-1]["messages"][0]["content"]
    # … puis on passe à autre chose : plus rien n'est lu, la réponse redevient courte
    for _ in range(2):
        faux.reponses.append(tour("Bonne journée !"))
        await parler(client, auth_headers, "Merci, rien d'autre.")
    assert "LE DOSSIER DU PROJET" not in faux.appels[-1]["messages"][0]["content"]
    assert faux.appels[-1]["format"] == conversation.SCHEMA_TOUR


@pytest.mark.asyncio
async def test_sur_le_mac_on_lit_aussi_ce_qu_il_a_depose(client, auth_headers, db_session, tmp_path, monkeypatch):
    monkeypatch.setattr(pf.settings, "PROJECTS_MOUNT", str(tmp_path))
    monkeypatch.setattr(pf.settings, "PROJECTS_MOUNT_DISPLAY", "~/Documents")
    dossier = tmp_path / "Projets" / "Microtypo"
    (dossier / "Production").mkdir(parents=True)
    (dossier / "microtypo.md").write_text("# Microtypo\n", encoding="utf-8")
    (dossier / "notes.txt").write_text("Penser aux guillemets « » avec espaces fines.", encoding="utf-8")
    (dossier / ".cache").write_text("secret", encoding="utf-8")
    (dossier / "Production" / "vieux.jsx").write_text("ancien", encoding="utf-8")
    (dossier / "Production" / ".orchestrateur.json").write_text('{"vieux.jsx": "x"}', encoding="utf-8")  # écrit par l'outil

    pid = (await client.post("/api/v1/projects/", json={"name": "Microtypo", "type": "personal"},
                             headers=auth_headers)).json()["id"]
    projet = (await db_session.execute(select(Project).where(Project.id == pid))).scalars().one()
    projet.source_path = "Projets/Microtypo/microtypo.md"
    await db_session.commit()

    texte, lus = await boite.lire_le_dossier(db_session, projet)
    assert "~/Documents/Projets/Microtypo/Production" in texte
    assert "espaces fines" in texte and "notes.txt" in lus
    assert "secret" not in texte and "ancien" not in texte    # ni fichiers cachés, ni Production/ en double

    # Un chemin qui sort du dossier partagé n'est jamais suivi
    projet.source_path = "../../etc/passwd"
    assert boite.dossier_du_projet(projet) is None


def test_le_document_qui_repond_passe_en_premier():
    """13/12 : le budget coupait le document d'installation, lu en dernier."""
    docs = [("documents/01-referentiel.md", "Règles d'espaces fines et de guillemets. " * 50),
            ("documents/05-package-de-distribution.md", "Installation : copier le script dans Scripts Panel, le lancer.")]
    question = "comment installer et lancer le script ?"
    tri = sorted(docs, key=lambda nt: -boite._pertinence(question, *nt))
    assert tri[0][0].endswith("package-de-distribution.md")
