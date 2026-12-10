"""
L'assistant du matin (lot 2) : UN projet proposé, adapté à la journée.

Le modèle choisit, le code vérifie : un projet inventé, bloqué, écarté ou dont
le geste ne tient pas dans le temps libre n'est jamais proposé ; sans modèle,
la règle (échéance, puis projet oublié). Les réponses en texte libre sont
interprétées ; « pas en ce moment » écarte deux semaines ; trois refus et
l'assistant n'insiste pas. Le bilan du soir corrige les durées.
"""

import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import insert, select

from app.models.assistant import JourneeAssistant, PropositionAssistant
from app.models.project_summary import ProjectSummary
from app.models.task import Task, TaskStatus, TaskType, task_dependencies
from app.services import assistant, cafe

H = lambda *heure: datetime(*heure, tzinfo=timezone.utc)  # noqa: E731


def resume(geste="Lister les formats.", duree="1 h", qui="toi", tache_id=None, ia=None):
    return {"etat": "En cours.", "blocage": "", "prochain_geste": geste, "tache_id": tache_id,
            "duree": duree, "qui": qui, "ia_peut_preparer": ia, "manques": [], "question": None}


class ClientFactice:
    """Rend les réponses prévues dans l'ordre ; une exception est levée telle quelle."""

    def __init__(self, *reponses):
        self.reponses = list(reponses)
        self.appels = []

    def chat(self, **kwargs):
        self.appels.append(kwargs)
        r = self.reponses.pop(0)
        if isinstance(r, Exception):
            raise r
        return {"message": {"content": json.dumps(r)}, "done_reason": "stop"}


@pytest.fixture(autouse=True)
def sans_ollama(monkeypatch):
    monkeypatch.setattr(assistant, "llm_limits", lambda model, prompt, sortie, plafond=None: {"num_predict": sortie})
    monkeypatch.setattr(assistant, "think_kwargs", lambda model: {})
    monkeypatch.setattr(assistant, "resolve_model", lambda prefere, usage="": "rapide")

    async def modele(db, user_id):
        return "resumes"
    monkeypatch.setattr(assistant, "modele_du_choix", modele)


@pytest.fixture(autouse=True)
def ollama_allume(monkeypatch):
    async def oui():
        return True
    monkeypatch.setattr(assistant, "modele_joignable", oui)


@pytest.fixture
def faux(monkeypatch):
    client = ClientFactice()
    monkeypatch.setattr(assistant, "Client", lambda host=None: client)
    return client


async def _projet(client, auth_headers, db_session, nom, contenu):
    r = await client.post("/api/v1/projects/", json={"name": nom, "type": "personal"}, headers=auth_headers)
    projet_id = r.json()["id"]
    await client.put(f"/api/v1/projects/{projet_id}", json={"status": "ACTIVE"}, headers=auth_headers)
    db_session.add(ProjectSummary(project_id=projet_id, contenu=contenu, empreinte="x", modele="m"))
    await db_session.commit()
    return projet_id


async def _journee(client, auth_headers, faux, temps=180, texte="Rendez-vous à 10 h."):
    faux.reponses.append({"pris": ["Rendez-vous à 10 h"], "organisation": "Après-midi libre.", "temps_libre_min": temps})
    return (await client.post("/api/v1/assistant/journee", headers=auth_headers,
                              json={"texte": texte, "horizon": "jour"})).json()


# ------------------------------------------------------------ la journée --

def test_le_temps_par_defaut_va_jusqu_a_19_h():
    assert assistant.temps_par_defaut("jour", H(2026, 12, 9, 9)) == 360      # 10 h à Paris : plafonné à 6 h
    assert assistant.temps_par_defaut("jour", H(2026, 12, 9, 16)) == 120     # 17 h à Paris
    assert assistant.temps_par_defaut("deux_jours", H(2026, 12, 9, 16)) == 480
    # 22 h à Paris : la journée est finie, on prépare demain
    assert assistant.temps_par_defaut("jour", H(2026, 12, 9, 21)) == 360
    assert [j.day for j in assistant.jours_de_l_horizon("deux_jours", H(2026, 12, 9, 21))] == [10, 11]
    prompt = assistant.prompt_journee("Jeudi réunion.", "deux_jours", H(2026, 12, 9, 21))
    assert "Demain = jeudi 10/12" in prompt and "vendredi 11/12 : 360 min" in prompt and "- mercredi" not in prompt


@pytest.mark.asyncio
async def test_la_journee_est_lue_puis_corrigeable(client, auth_headers, faux):
    etat = await _journee(client, auth_headers, faux, temps=99999)
    j = etat["journee"]
    assert j["pris"] == ["Rendez-vous à 10 h"] and j["organisation"] == "Après-midi libre."
    assert j["temps_libre_min"] == assistant.temps_par_defaut("jour")   # le modèle ne peut pas inventer du temps
    assert "Rendez-vous à 10 h." in faux.appels[0]["messages"][0]["content"]

    r = await client.patch("/api/v1/assistant/journee", headers=auth_headers, json={"temps_libre_min": 90})
    assert r.json()["journee"]["temps_libre_min"] == 90

    # sans texte : pas d'appel au modèle, le temps par défaut
    appels = len(faux.appels)
    r = await client.post("/api/v1/assistant/journee", headers=auth_headers, json={"texte": "", "horizon": "semaine"})
    assert len(faux.appels) == appels and r.json()["journee"]["horizon"] == "semaine"


# ------------------------------------------------------------ proposer --

@pytest.mark.asyncio
async def test_le_code_verifie_le_choix_du_modele(client, auth_headers, db_session, faux):
    court = await _projet(client, auth_headers, db_session, "Bulletin", resume(duree="15 min"))
    long = await _projet(client, auth_headers, db_session, "Site", resume(duree="demi-journée"))
    autre = await _projet(client, auth_headers, db_session, "Menus", resume(duree="1 h"))
    await _journee(client, auth_headers, faux, temps=90)
    faux.reponses.append({"choix": [
        {"projet_id": 424242, "raison": "Inventé."},
        {"projet_id": long, "raison": "Trop long pour aujourd'hui."},
        {"projet_id": autre, "raison": "Une heure suffit pour avancer les menus."},
    ]})
    etat = (await client.post("/api/v1/assistant/proposer", headers=auth_headers, json={"envie": "fabriquer"})).json()
    p = etat["proposition"]
    assert p["project_id"] == autre and p["source"] == "modele" and p["raison"].startswith("Une heure")
    # le projet trop long n'a même pas été montré au modèle
    prompt = faux.appels[-1]["messages"][0]["content"]
    assert "Site" not in prompt and "fabriquer" in prompt

    # « autre chose » : la suivante est déjà prête, sans nouvel appel
    appels = len(faux.appels)
    r = (await client.post(f"/api/v1/assistant/propositions/{p['id']}/repondre", headers=auth_headers,
                           json={"reponse": "autre_chose"})).json()
    assert len(faux.appels) == appels
    assert r["proposition"]["project_id"] == court and r["proposition"]["source"] == "regle"


@pytest.mark.asyncio
async def test_sans_modele_la_regle_echeance_puis_oubli(client, auth_headers, db_session, faux):
    oublie = await _projet(client, auth_headers, db_session, "Oublié", resume())
    echeance = await _projet(client, auth_headers, db_session, "Échéance", resume())
    db_session.add(Task(project_id=echeance, title="Dossier", task_type=TaskType.ADMINISTRATIVE,
                        status=TaskStatus.CREATED, task_metadata={},
                        due_date=datetime.now(timezone.utc) + timedelta(days=3)))
    await db_session.commit()
    await _journee(client, auth_headers, faux)
    faux.reponses.append(ConnectionError("Ollama éteint"))
    p = (await client.post("/api/v1/assistant/proposer", headers=auth_headers, json={})).json()["proposition"]
    assert p["project_id"] == echeance and p["source"] == "regle" and "échéance" in p["raison"].lower()
    assert oublie != echeance


@pytest.mark.asyncio
async def test_un_projet_bloque_n_est_pas_propose(client, auth_headers, db_session, faux):
    libre = await _projet(client, auth_headers, db_session, "Libre", resume())
    r = await client.post("/api/v1/projects/", json={"name": "Bloqué", "type": "personal"}, headers=auth_headers)
    bloque = r.json()["id"]
    await client.put(f"/api/v1/projects/{bloque}", json={"status": "ACTIVE"}, headers=auth_headers)
    avant = Task(project_id=bloque, title="Avant", task_type=TaskType.DOCUMENT_WRITING, status=TaskStatus.CREATED, task_metadata={})
    geste = Task(project_id=bloque, title="Geste", task_type=TaskType.DOCUMENT_WRITING, status=TaskStatus.CREATED, task_metadata={})
    db_session.add_all([avant, geste])
    await db_session.flush()
    await db_session.execute(insert(task_dependencies).values(task_id=geste.id, depends_on_id=avant.id))
    db_session.add(ProjectSummary(project_id=bloque, contenu=resume(tache_id=geste.id), empreinte="x", modele="m"))
    await db_session.commit()

    journee = (await _journee(client, auth_headers, faux))["journee"]
    j = await db_session.get(JourneeAssistant, journee["id"])
    ids = [c["projet"].id for c in await assistant.candidats(db_session, j.user_id, j)]
    assert ids == [libre]


# ------------------------------------------------------------ répondre --

@pytest.mark.asyncio
async def test_trois_refus_et_l_assistant_n_insiste_pas(client, auth_headers, db_session, faux):
    for nom in ("A", "B", "C", "D"):
        await _projet(client, auth_headers, db_session, nom, resume())
    await _journee(client, auth_headers, faux)
    faux.reponses.append(ConnectionError("règle"))
    p = (await client.post("/api/v1/assistant/proposer", headers=auth_headers, json={})).json()["proposition"]
    ecarte = p["project_id"]
    for reponse in ("pas_en_ce_moment", "autre_chose"):
        r = (await client.post(f"/api/v1/assistant/propositions/{p['id']}/repondre", headers=auth_headers,
                               json={"reponse": reponse})).json()
        p = r["proposition"]
        assert p["project_id"] != ecarte
    r = (await client.post(f"/api/v1/assistant/propositions/{p['id']}/repondre", headers=auth_headers,
                           json={"reponse": "autre_chose"})).json()
    assert r["proposition"] is None and r["fin"] == assistant.FIN_TROIS_REFUS
    etat = (await client.get("/api/v1/assistant/aujourdhui", headers=auth_headers)).json()
    assert etat["fin"] == assistant.FIN_TROIS_REFUS

    # « pas en ce moment » tient deux semaines, au-delà de la journée
    exclus = await assistant.ecartes(db_session, (await db_session.get(PropositionAssistant, p["id"])).user_id, None)
    assert exclus == {ecarte: "mis de côté"}


@pytest.mark.asyncio
async def test_une_reponse_en_texte_libre_est_interpretee(client, auth_headers, db_session, faux):
    a = await _projet(client, auth_headers, db_session, "Code", resume(geste="Écrire le script."))
    b = await _projet(client, auth_headers, db_session, "Texte", resume(geste="Écrire l'intention."))
    await _journee(client, auth_headers, faux)
    faux.reponses.append({"choix": [{"projet_id": a, "raison": "Le script est presque fini."}]})
    p = (await client.post("/api/v1/assistant/proposer", headers=auth_headers, json={})).json()["proposition"]

    faux.reponses += [
        {"reponse": "autre_chose", "contrainte": "Pas de code aujourd'hui, il est fatigué."},
        {"choix": [{"projet_id": b, "raison": "Écrire sans écran de code."}]},
    ]
    r = (await client.post(f"/api/v1/assistant/propositions/{p['id']}/repondre", headers=auth_headers,
                           json={"texte": "bof, pas de code, je suis crevé"})).json()
    assert r["reponse"] == "autre_chose" and r["contrainte"].startswith("Pas de code")
    assert r["proposition"]["project_id"] == b
    # la contrainte a été donnée au modèle pour refaire le choix
    assert "Pas de code aujourd'hui" in faux.appels[-1]["messages"][0]["content"]

    faux.reponses.append({"reponse": "oui", "contrainte": "Plutôt cet après-midi."})
    r = (await client.post(f"/api/v1/assistant/propositions/{r['proposition']['id']}/repondre",
                           headers=auth_headers, json={"texte": "oui mais cet aprèm"})).json()
    assert r["reponse"] == "oui" and r["proposition"] is None and r["fin"] is None
    etat = (await client.get("/api/v1/assistant/aujourdhui", headers=auth_headers)).json()
    assert etat["acceptee"]["project_id"] == b
    assert etat["journee"]["contraintes"][-1] == "Plutôt cet après-midi."


# ---------------------------------------------------- préparer, le bilan --

@pytest.mark.asyncio
async def test_l_ia_prepare_un_seul_travail_a_la_fois(client, auth_headers, db_session, faux):
    a = await _projet(client, auth_headers, db_session, "A", resume(ia="Un brouillon de cahier des charges."))
    b = await _projet(client, auth_headers, db_session, "B", resume(ia="Une liste de lieux."))
    await _journee(client, auth_headers, faux)

    async def accepter(projet_id):
        faux.reponses.append({"choix": [{"projet_id": projet_id, "raison": "Allons-y."}]})
        p = (await client.post("/api/v1/assistant/proposer", headers=auth_headers, json={})).json()["proposition"]
        await client.post(f"/api/v1/assistant/propositions/{p['id']}/repondre", headers=auth_headers, json={"reponse": "oui"})
        return p["id"]

    premiere = await accepter(a)
    r = await client.post(f"/api/v1/assistant/propositions/{premiere}/preparer", headers=auth_headers)
    assert r.status_code == 200 and r.json()["titre"].startswith("Préparé par l'assistant : Un brouillon")
    tache = await db_session.get(Task, r.json()["tache_id"])
    assert tache.project_id == a and tache.status == TaskStatus.READY

    seconde = await accepter(b)
    r = await client.post(f"/api/v1/assistant/propositions/{seconde}/preparer", headers=auth_headers)
    assert r.status_code == 409 and "un seul travail" in json.dumps(r.json(), ensure_ascii=False)


@pytest.mark.asyncio
async def test_le_bilan_du_soir_corrige_les_durees(client, auth_headers, db_session, faux):
    projet = await _projet(client, auth_headers, db_session, "A", resume(duree="1 h"))
    journee = (await _journee(client, auth_headers, faux))["journee"]
    user_id = (await db_session.get(JourneeAssistant, journee["id"])).user_id
    for _ in range(3):
        p = PropositionAssistant(user_id=user_id, journee_id=journee["id"], project_id=projet, duree="1 h",
                                 reponse="oui", bilan="fait", duree_reelle_min=120,
                                 bilan_at=datetime.now(timezone.utc))
        db_session.add(p)
    await db_session.commit()
    assert await assistant.correction(db_session, user_id) == 2.0
    etat = (await client.get("/api/v1/assistant/aujourdhui", headers=auth_headers)).json()
    assert etat["correction"] == 2.0

    # un geste accepté ce matin : le bilan est demandé à partir de 17 h
    acceptee = PropositionAssistant(user_id=user_id, journee_id=journee["id"], project_id=projet, duree="1 h", reponse="oui")
    db_session.add(acceptee)
    await db_session.commit()
    matin = cafe.maintenant_paris().replace(hour=9).astimezone(timezone.utc)
    soir = cafe.maintenant_paris().replace(hour=18).astimezone(timezone.utc)
    assert await assistant.bilan_a_faire(db_session, user_id, matin) is None
    assert (await assistant.bilan_a_faire(db_session, user_id, soir)).id == acceptee.id
    # accepté à 17 h 30 : pas de bilan à 18 h, il vient d'accepter
    acceptee.answered_at = soir - timedelta(minutes=30)
    await db_session.commit()
    assert await assistant.bilan_a_faire(db_session, user_id, soir) is None
    assert (await assistant.bilan_a_faire(db_session, user_id, soir + timedelta(hours=2))).id == acceptee.id
    r = await client.post(f"/api/v1/assistant/propositions/{acceptee.id}/bilan", headers=auth_headers,
                          json={"bilan": "en_partie", "duree_reelle_min": 45})
    assert r.status_code == 200
    await db_session.refresh(acceptee)
    assert acceptee.bilan == "en_partie" and acceptee.duree_reelle_min == 45


@pytest.mark.asyncio
async def test_la_proposition_d_un_autre_compte_est_introuvable(client, auth_headers, db_session, faux):
    await _projet(client, auth_headers, db_session, "A", resume())
    await _journee(client, auth_headers, faux)
    faux.reponses.append(ConnectionError("règle"))
    p = (await client.post("/api/v1/assistant/proposer", headers=auth_headers, json={})).json()["proposition"]
    identifiants = {"email": "autre-assistant@example.com", "password": "Autre-assistant-123"}
    await client.post("/api/v1/auth/register", json={**identifiants, "full_name": "Autre"})
    jeton = (await client.post("/api/v1/auth/login", json=identifiants)).json()["access_token"]
    r = await client.post(f"/api/v1/assistant/propositions/{p['id']}/repondre",
                          headers={"Authorization": f"Bearer {jeton}"}, json={"reponse": "oui"})
    assert r.status_code == 404
    r = await client.post("/api/v1/assistant/proposer", headers={"Authorization": f"Bearer {jeton}"}, json={})
    assert r.status_code == 409


def test_une_echeance_passee_est_dite_en_retard():
    passee = {"echeance": datetime(2026, 10, 5, tzinfo=timezone.utc), "jours_sans_activite": 3}
    assert assistant.raison_de_repli(passee) == "Une tâche est en retard depuis le 05/10."
    assert assistant.libelle_echeance(passee["echeance"]) == "en retard depuis le 05/10"


@pytest.mark.asyncio
async def test_sans_ollama_l_assistant_le_dit(client, auth_headers, faux, monkeypatch):
    async def non():
        return False
    monkeypatch.setattr(assistant, "modele_joignable", non)
    faux.reponses.append(ConnectionError("Failed to connect to Ollama"))
    etat = (await client.post("/api/v1/assistant/journee", headers=auth_headers,
                              json={"texte": "Cours de 11 h à 18 h, train à 18 h 27.", "horizon": "jour"})).json()
    assert etat["modele_disponible"] is False
    assert etat["journee"]["lue_par_le_modele"] is False
