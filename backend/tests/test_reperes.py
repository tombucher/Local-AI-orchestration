"""24/12 : « parfois je ne sais pas où l'outil travaille, je dois pouvoir lui demander où est
ce projet et il me renvoie vers le projet ou la tâche en cours »."""

from datetime import datetime, timezone

import pytest

from app.models.task import Task, TaskStatus, TaskType
from app.services import reperes
from tests.test_assistant_conversation import _projet, faux, parler, resume, sans_ollama, tour  # noqa: F401


async def _tache(db, pid, titre, statut, contenu=None, genre=TaskType.DOCUMENT_WRITING):
    t = Task(project_id=pid, title=titre, description="", task_type=genre, status=statut, generated_code=contenu,
             completed_at=datetime.now(timezone.utc) if statut == TaskStatus.COMPLETED else None)
    db.add(t)
    await db.commit()
    return t.id


@pytest.mark.parametrize("texte, genre", [
    ("ou est ce projet?", "lieu"),
    ("Où en est le site de la mairie ?", "lieu"),
    ("je ne trouve plus le budget prévisionnel", "lieu"),
    ("sur quoi tu travailles ?", "en_cours"),
    ("quelles sont les tâches en cours ?", "en_cours"),
    ("qu'est-ce qui m'attend ?", "attend"),
    # Au modèle : il raconte, demande un travail ou le contenu des fichiers
    ("j'ai cours de 9h à 19h30, avec des petites pauses", None),
    ("où sont les fichiers et comment lancer ces scripts ?", None),
    ("je voudrais faire le point sur mon assemblée générale, où en est-on ?", None),
    ("prépare-moi le rapport", None),
])
def test_ce_qui_est_une_question_de_repere(texte, genre):
    assert reperes.genre_de_question(texte) == genre


@pytest.mark.asyncio
async def test_ou_est_ce_projet_renvoie_un_lien_sans_modele(client, auth_headers, db_session, faux):
    mairie = await _projet(client, auth_headers, db_session, "Site de la mairie", resume("Valider le plan du site."))
    await _projet(client, auth_headers, db_session, "Générateur de menus", resume())
    en_cours = await _tache(db_session, mairie, "Écrire la page des associations", TaskStatus.GENERATING)
    r = await parler(client, auth_headers, "ou en est le site de la mairie ?")
    assert r.status_code == 200, r.text
    reponse = r.json()["fil"][-1]
    assert faux.appels == [] and faux.releves == []                  # aucun appel au modèle
    assert "1 en cours" in reponse["texte"] and "Valider le plan du site." in reponse["texte"]
    assert [(l["type"], l["id"], l["actif"]) for l in reponse["liens"]] == [("projet", mairie, True), ("tache", en_cours, True)]

    # « ce projet » : celui dont on vient de parler ; une faute de frappe ne perd personne
    reponse = (await parler(client, auth_headers, "où est ce projet ?")).json()["fil"][-1]
    assert reponse["liens"][0]["id"] == mairie or reponse["liens"][-1]["id"] == mairie
    reponse = (await parler(client, auth_headers, "ou est le generatuer de menus")).json()["fil"][-1]
    assert reponse["liens"][0]["titre"] == "Générateur de menus"


@pytest.mark.asyncio
async def test_ou_est_ce_document_mene_a_la_tache(client, auth_headers, db_session, faux):
    pid = await _projet(client, auth_headers, db_session, "Administratif", resume())
    budget = await _tache(db_session, pid, "Préparé par l'assistant : Budget prévisionnel", TaskStatus.COMPLETED,
                          "# Budget\n\n[À COMPLÉTER : le nom du trésorier]\n")
    await _tache(db_session, pid, "Rapport moral", TaskStatus.CREATED)
    reponse = (await parler(client, auth_headers, "je ne trouve plus le budget prévisionnel")).json()["fil"][-1]
    assert [(l["type"], l["id"]) for l in reponse["liens"]] == [("tache", budget), ("projet", pid)]
    assert reponse["liens"][0]["titre"] == "Budget prévisionnel" and "1 point à compléter" in reponse["liens"][0]["etat"]


@pytest.mark.asyncio
async def test_un_espace_montre_tous_ses_projets(client, auth_headers, db_session, faux):
    from app.models.project import Project
    ids = [await _projet(client, auth_headers, db_session, nom, resume())
           for nom in ("Administratif", "Appels", "Programmation", "Ligne", "Opportunités")]
    for i in ids:
        (await db_session.get(Project, i)).space = "Composer"
    await db_session.commit()
    reponse = (await parler(client, auth_headers, "où est le projet composer ?")).json()["fil"][-1]
    assert sorted(l["id"] for l in reponse["liens"]) == ids and "Dans Composer, il y a 5 projets" in reponse["texte"]


@pytest.mark.asyncio
async def test_introuvable_se_dit_et_la_gare_va_au_modele(client, auth_headers, db_session, faux):
    pid = await _projet(client, auth_headers, db_session, "Administratif", resume())
    reponse = (await parler(client, auth_headers, "où est le projet de sculpture ?")).json()["fil"][-1]
    assert "Je ne trouve" in reponse["texte"] and reponse["liens"][0]["id"] == pid
    faux.reponses.append(tour("Je ne sais pas."))
    assert (await parler(client, auth_headers, "où est la gare ?")).json()["fil"][-1]["texte"] == "Je ne sais pas."


@pytest.mark.asyncio
async def test_le_modele_cite_un_projet_le_lien_suit(client, auth_headers, db_session, faux):
    pid = await _projet(client, auth_headers, db_session, "Programmation", resume())
    faux.reponses += [tour("Tu pourrais regarder Programmation ce soir."), tour("La programmation avance.")]
    assert [l["id"] for l in (await parler(client, auth_headers, "J'ai une heure.")).json()["fil"][-1]["liens"]] == [pid]
    assert (await parler(client, auth_headers, "Bonne soirée")).json()["fil"][-1]["liens"] == []


@pytest.mark.asyncio
async def test_en_ce_moment_dit_ou_il_travaille_et_propose(client, auth_headers, db_session, faux):
    pid = await _projet(client, auth_headers, db_session, "Administratif", resume("Relire le contrat."))
    fini = await _tache(db_session, pid, "Rapport", TaskStatus.COMPLETED, "# Rapport\n")
    await _tache(db_session, pid, "Veille du jour", TaskStatus.COMPLETED, genre=TaskType.VEILLE_TECH)
    vide = (await parler(client, auth_headers, "tu travailles sur quoi ?")).json()["fil"][-1]
    assert "Rien en cours" in vide["texte"] and [l["id"] for l in vide["liens"]] == [fini]

    cours = await _tache(db_session, pid, "Budget", TaskStatus.GENERATING)
    r = (await client.get("/api/v1/assistant/reperes", headers=auth_headers)).json()
    assert [l["id"] for l in r["en_cours"]] == [cours] and [l["id"] for l in r["a_voir"]] == [fini]
    assert r["propositions"][0]["titre"] == "Relire le contrat." and r["propositions"][0]["id"] == pid


@pytest.mark.asyncio
async def test_le_lien_d_un_autre_ne_s_affiche_pas(client, auth_headers, db_session, faux):
    pid = await _projet(client, auth_headers, db_session, "Administratif", resume())
    assert await reperes.decrire(db_session, 999999, [{"type": "projet", "id": pid}]) == []
