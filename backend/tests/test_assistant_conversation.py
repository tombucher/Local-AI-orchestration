"""
L'assistant en conversation (retour de Tom, 10/12).

Il raconte sa journée ; le modèle répond, pose une question, propose UN geste
ou propose d'agir lui-même. Le code garde la main : temps plafonné, projets
inventés écartés, un seul travail de l'IA à la fois, boutons appliqués sans
passer par le modèle, refus comptés comme avant.
"""

import json
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.models.assistant import JourneeAssistant, PropositionAssistant
from app.models.project_summary import ProjectSummary
from app.models.task import Task, TaskType
from app.services import assistant, cafe, calendrier
from app.services import assistant_conversation as conversation


def resume(geste="Lister les formats.", duree="1 h", qui="toi"):
    return {"etat": "En cours.", "blocage": "", "prochain_geste": geste, "tache_id": None,
            "duree": duree, "qui": qui, "ia_peut_preparer": None, "manques": [], "question": None}


class ClientFactice:
    """Les relevés de créneaux (modèle rapide) ont leur propre file, vide par défaut."""

    def __init__(self):
        self.reponses = []
        self.creneaux = []
        self.appels = []
        self.releves = []

    def chat(self, **kwargs):
        if kwargs.get("format") == conversation.SCHEMA_CRENEAUX:
            self.releves.append(kwargs)
            r = self.creneaux.pop(0) if self.creneaux else {"creneaux": [], "horizon": None}
            return {"message": {"content": json.dumps(r)}, "done_reason": "stop"}
        self.appels.append(kwargs)
        r = self.reponses.pop(0)
        if isinstance(r, Exception):
            raise r
        return {"message": {"content": json.dumps(r)}, "done_reason": "stop"}


def tour(message="D'accord.", **champs):
    return {"intention": "repondre", "message": message, "reponse_a_la_proposition": None,
            "proposition": None, "action_ia": None, **champs}


@pytest.fixture(autouse=True)
def sans_ollama(monkeypatch):
    monkeypatch.setattr(assistant, "llm_limits", lambda model, prompt, sortie, plafond=None: {"num_predict": sortie})
    monkeypatch.setattr(assistant, "think_kwargs", lambda model: {})
    monkeypatch.setattr(assistant, "resolve_model", lambda prefere, usage="": "rapide")

    async def modele(db, user_id):
        return "resumes"
    monkeypatch.setattr(assistant, "modele_du_choix", modele)

    async def oui():
        return True
    monkeypatch.setattr(assistant, "modele_joignable", oui)


@pytest.fixture
def faux(monkeypatch):
    client = ClientFactice()
    monkeypatch.setattr(conversation, "Client", lambda host=None: client)
    return client


async def _projet(client, auth_headers, db_session, nom, contenu):
    r = await client.post("/api/v1/projects/", json={"name": nom, "type": "personal"}, headers=auth_headers)
    projet_id = r.json()["id"]
    await client.put(f"/api/v1/projects/{projet_id}", json={"status": "ACTIVE"}, headers=auth_headers)
    db_session.add(ProjectSummary(project_id=projet_id, contenu=contenu, empreinte="x", modele="m"))
    await db_session.commit()
    return projet_id


async def parler(client, auth_headers, texte="", **champs):
    return await client.post("/api/v1/assistant/parler", headers=auth_headers, json={"texte": texte, **champs})


@pytest.mark.asyncio
async def test_une_journee_pleine_et_l_ia_propose_d_agir(client, auth_headers, db_session, faux):
    faux.creneaux.append({"creneaux": [
        {"jour": "aujourdhui", "date": None, "debut": "10h", "fin": "21:30", "quoi": "Cours, train, conseil"},
        {"jour": "aujourdhui", "date": None, "debut": "25:99", "fin": "26:00", "quoi": "illisible"},
    ], "horizon": None})
    faux.reponses.append(tour(
        "Grosse journée ! Pendant ton cours, je peux préparer l'ordre du jour du conseil : tu auras 30 min dans le train pour relire.",
        action_ia={"projet_id": None, "titre": "L'ordre du jour du conseil",
                   "consigne": "Préparer l'ordre du jour du conseil municipal, une page.", "relecture_min": 30},
    ))
    r = await parler(client, auth_headers, "Cours de 11 h 45 à 18 h, train à 18 h 27, conseil municipal ce soir à préparer.")
    assert r.status_code == 200
    etat = r.json()
    # le temps est calculé par le code à partir des créneaux relevés
    attendu, _ = conversation.calculer_libre(
        [{"jour": "aujourdhui", "debut": "10:00", "fin": "21:30", "quoi": "x"}], "jour", datetime.now(timezone.utc))
    assert abs(etat["journee"]["temps_libre_min"] - attendu) <= 1
    assert etat["journee"]["pris"] == ["Cours, train, conseil 10:00–21:30"]
    assert "CALCULÉ" in faux.appels[0]["messages"][0]["content"]
    # sans calendrier, l'ouverture d'avant ; elle fait partie du fil
    assert [m["role"] for m in etat["fil"]] == ["assistant", "tom", "assistant"]
    assert etat["fil"][0]["texte"] == conversation.OUVERTURE and etat["calendrier"]["etat"] == "inactif"
    action = etat["fil"][2]["action"]
    assert action["qui"] == "ia" and action["source"] == "action" and action["projet"] == cafe.NOM_PROJET
    # le prompt donne l'heure, les jours et le pouvoir d'agir
    systeme = faux.appels[0]["messages"][0]["content"]
    assert "POUVOIR D'AGIR" in systeme and "Aucun travail de l'IA en cours" in systeme

    # « Vas-y » : la tâche est préparée avec ce qu'il a dit
    r = await client.post(f"/api/v1/assistant/propositions/{action['id']}/lancer", headers=auth_headers)
    assert r.status_code == 200
    tache = await db_session.get(Task, r.json()["tache_id"])
    assert tache.task_type == TaskType.DOCUMENT_WRITING and "conseil municipal ce soir" in tache.description
    # la carte montre le titre court, la tâche garde la consigne détaillée
    assert action["geste"] == "L'ordre du jour du conseil" and tache.title.endswith("L'ordre du jour du conseil")
    assert tache.description.startswith("Préparer l'ordre du jour du conseil municipal, une page.")

    # un autre travail tant que celui-ci n'est pas relu : le code l'écarte
    faux.reponses.append(tour("Je peux aussi faire la liste des lieux.",
                              action_ia={"projet_id": None, "titre": "Des lieux", "consigne": "Lister des lieux.", "relecture_min": 15}))
    etat = (await parler(client, auth_headers, "Et autre chose ?")).json()
    assert "L'IA prépare déjà" in faux.appels[-1]["messages"][0]["content"]
    assert etat["fil"][-1]["action"] is None
    # ce message sans horaires n'a pas effacé les créneaux du matin
    assert etat["journee"]["pris"] == ["Cours, train, conseil 10:00–21:30"]
    # ce que l'IA a fait n'appelle pas de « où en es-tu ? »
    assert etat["acceptee"] is None


@pytest.mark.asyncio
async def test_le_code_verifie_les_propositions_et_les_boutons(client, auth_headers, db_session, faux):
    a = await _projet(client, auth_headers, db_session, "Bulletin", resume())
    b = await _projet(client, auth_headers, db_session, "Menus", resume())
    faux.reponses.append(tour("Je te propose le bulletin.",
                              proposition={"projet_id": 424242, "geste": "Inventé.", "duree_min": 30, "raison": "x"}))
    etat = (await parler(client, auth_headers, "J'ai deux heures devant moi.")).json()
    assert etat["fil"][-1]["proposition"] is None          # projet inventé : écarté

    faux.reponses.append(tour("Le bulletin, alors : une heure pour la mise en page.",
                              proposition={"projet_id": a, "geste": "Monter le gabarit.", "duree_min": 60, "raison": "Les textes sont là."}))
    etat = (await parler(client, auth_headers, "Propose-moi quelque chose.")).json()
    p = etat["fil"][-1]["proposition"]
    assert p["project_id"] == a and p["duree"] == "1 h" and p["source"] == "conversation"

    # bouton « Autre chose » : appliqué sans le modèle, puis le modèle propose autre chose
    faux.reponses.append(tour("Les menus, plutôt ?",
                              proposition={"projet_id": b, "geste": "Lister les plats.", "duree_min": 30, "raison": "Léger."}))
    etat = (await parler(client, auth_headers, reponse="autre_chose", proposition_id=p["id"])).json()
    assert (await db_session.get(PropositionAssistant, p["id"])).reponse == "autre_chose"
    assert faux.appels[-1]["messages"][-1] == {"role": "user", "content": "Autre chose"}
    p2 = etat["fil"][-1]["proposition"]
    assert p2["project_id"] == b

    # bouton « Oui » : réponse immédiate, sans appel au modèle
    appels = len(faux.appels)
    etat = (await parler(client, auth_headers, reponse="oui", proposition_id=p2["id"])).json()
    assert len(faux.appels) == appels
    assert etat["acceptee"]["project_id"] == b and etat["fil"][-1]["texte"].startswith("C'est parti")


@pytest.mark.asyncio
async def test_une_reponse_en_texte_libre_ecarte_le_projet(client, auth_headers, db_session, faux):
    a = await _projet(client, auth_headers, db_session, "Bulletin", resume())
    faux.reponses.append(tour("Le bulletin ?", proposition={"projet_id": a, "geste": "Gabarit.", "duree_min": 60, "raison": "x"}))
    p = (await parler(client, auth_headers, "Une heure.")).json()["fil"][-1]["proposition"]
    faux.reponses.append(tour("Compris, je le laisse de côté quelques semaines.", reponse_a_la_proposition="pas_en_ce_moment",
                              proposition={"projet_id": a, "geste": "Encore lui.", "duree_min": 60, "raison": "x"}))
    etat = (await parler(client, auth_headers, "non, le bulletin ça me saoule en ce moment")).json()
    assert (await db_session.get(PropositionAssistant, p["id"])).reponse == "pas_en_ce_moment"
    # le modèle le repropose dans la foulée : le code refuse
    assert etat["fil"][-1]["proposition"] is None
    journee = await db_session.get(JourneeAssistant, etat["journee"]["id"])
    assert (await assistant.ecartes(db_session, journee.user_id, None)) == {a: "mis de côté"}


@pytest.mark.asyncio
async def test_une_proposition_laissee_sans_reponse_n_est_pas_un_refus(client, auth_headers, db_session, faux):
    a = await _projet(client, auth_headers, db_session, "Bulletin", resume())
    faux.reponses.append(tour(f"Le projet #{a} ?", proposition={"projet_id": a, "geste": "Gabarit.", "duree_min": 60, "raison": "x"}))
    etat = (await parler(client, auth_headers, "Une heure.")).json()
    assert etat["fil"][-1]["texte"] == "Le Bulletin ?"      # jamais de numéro devant lui
    p = etat["fil"][-1]["proposition"]
    faux.reponses.append(tour("Tu as raison, parlons de ce soir d'abord. Tu dois préparer quoi ?"))
    await parler(client, auth_headers, "Attends, j'ai un conseil ce soir.")
    ligne = await db_session.get(PropositionAssistant, p["id"])
    assert ligne.reponse == "sans_suite"
    journee = await db_session.get(JourneeAssistant, ligne.journee_id)
    assert await assistant.refus_du_jour(db_session, journee) == 0


@pytest.mark.asyncio
async def test_sans_modele_rien_n_est_perdu_en_silence(client, auth_headers, db_session, faux):
    faux.reponses.append(ConnectionError("Failed to connect to Ollama"))
    r = await parler(client, auth_headers, "Bonjour")
    assert r.status_code == 503 and "Ollama" in json.dumps(r.json(), ensure_ascii=False)
    assert (await db_session.execute(select(JourneeAssistant))).scalars().all() == []


def test_le_temps_libre_de_tom_le_10_decembre():
    # 8 h 56 à Paris ; part à 10 h, rentre du conseil à 21 h 30
    now = datetime(2026, 12, 10, 7, 56, tzinfo=timezone.utc)
    creneaux = [{"jour": "aujourdhui", "debut": "10:00", "fin": "21:30", "quoi": "Cours, train, conseil"}]
    minutes, libres = conversation.calculer_libre(creneaux, "jour", now)
    assert minutes == 64 and libres == ["jeudi 08:56–10:00 (64 min)"]
    # demain, rien de pris : 9 h – 19 h, plafonné à 6 h
    minutes, _ = conversation.calculer_libre(creneaux, "deux_jours", now)
    assert minutes == 64 + 360
    # un créneau mal daté ou à l'envers ne casse rien
    minutes, _ = conversation.calculer_libre([
        {"jour": "aujourdhui", "debut": "18:00", "fin": "09:00", "quoi": "x"},
        {"jour": "autre", "date": "n'importe", "debut": "09:00", "fin": "18:00", "quoi": "x"},
    ], "jour", now)
    assert minutes == 360


def test_les_heures_se_lisent_comme_on_les_ecrit():
    assert conversation.Creneau(jour="aujourdhui", date=None, debut="10h", fin="21h30", quoi="x").fin == "21:30"
    assert conversation.Creneau(jour="demain", date=None, debut="9:5", fin="24:00", quoi="x").model_dump()["fin"] == "23:59"
    releve = conversation.Creneaux.model_validate({"creneaux": [
        {"jour": "aujourdhui", "date": None, "debut": "midi", "fin": "14:00", "quoi": "x"},
        {"jour": "hier", "date": None, "debut": "10:00", "fin": "14:00", "quoi": "x"},
    ]})
    assert releve.creneaux == []


def test_un_message_coupe_s_arrete_a_la_derniere_phrase():
    t = conversation.Tour.model_validate({"intention": "repondre", "reponse_a_la_proposition": None, "action_ia": None,
                                          "proposition": None, "message": "Je te prépare ça. Si tu préfères plutôt bosser sur un de"})
    assert t.message == "Je te prépare ça."
    # le schéma oblige le modèle à écrire action_ia, même à null
    assert {"action_ia", "proposition", "intention"} <= set(conversation.SCHEMA_TOUR["required"])


def test_sans_autre_jour_cite_tout_est_aujourdhui():
    # 10/12, 9 h 33 : gemma avait daté de demain toute la journée de Tom → 7 h « libres »
    now = datetime(2026, 12, 10, 8, 33, tzinfo=timezone.utc)
    paroles = ["j'ai cours de 11h45 à 18h, je dois partir à 10h, ensuite je prend un train à 18h27, puis j'ai réunion "
               "du conseil municipal à 20h00 mais j'y serai à 21h30. Je dois préparer ma réunion de conseil."]
    releve = conversation.Creneaux.model_validate({"horizon": "deux_jours", "creneaux": [
        {"jour": "demain", "date": "2026-12-11", "debut": "10:00", "fin": "21:30", "quoi": "cours, trajet, conseil"},
        {"jour": "autre", "date": "2026-12-11", "debut": "18:27", "fin": "19:30", "quoi": "train"},
    ]})
    releve = conversation.recaler(releve, paroles, now)
    assert releve.horizon is None and {c.jour for c in releve.creneaux} == {"aujourdhui"}
    minutes, libres = conversation.calculer_libre([c.model_dump() for c in releve.creneaux], "jour", now)
    assert minutes == 27 and libres == ["jeudi 09:33–10:00 (27 min)"]
    # le nom du jour même (« jeudi » un jeudi) ne compte pas ; « demain » ou une date, si
    assert not conversation.parle_d_autres_jours(["jeudi chargé"], now)
    assert conversation.parle_d_autres_jours(["et demain j'ai tout l'après-midi"], now)
    assert conversation.parle_d_autres_jours(["le 12/12 je suis libre"], now)


# ------------------------------------------------------------ le calendrier --

def test_les_evenements_du_mac_deviennent_des_creneaux():
    jour = datetime(2026, 12, 10).date()
    evts = [
        {"titre": "Cours", "debut": "2026-12-10T11:45:00+01:00", "fin": "2026-12-10T18:00:00+01:00", "journee_entiere": False},
        {"titre": "Conseil", "debut": "2026-12-10T19:00:00Z", "fin": "2026-12-10T23:30:00Z", "journee_entiere": False},
        {"titre": "Vacances scolaires", "debut": "2026-12-10T00:00:00+01:00", "fin": "2026-12-11T00:00:00+01:00", "journee_entiere": True},
        {"titre": "Hier soir", "debut": "2026-12-09T20:00:00+01:00", "fin": "2026-12-10T01:00:00+01:00", "journee_entiere": False},
    ]
    creneaux = calendrier.creneaux_du_calendrier(evts, jour)
    assert [(c["quoi"], c["debut"], c["fin"]) for c in creneaux] == [
        ("Cours", "11:45", "18:00"), ("Conseil", "20:00", "23:59"), ("Hier soir", "00:00", "01:00")]
    assert calendrier.journees_entieres(evts) == ["Vacances scolaires"]
    assert conversation.ouverture(evts[:2], jour).startswith("Bonjour ! Dans ton calendrier aujourd'hui : Cours 11 h 45–18 h, Conseil 20 h–23 h 59.")
    assert "calendrier est vide" in conversation.ouverture([], jour)
    assert conversation.ouverture(None, jour) == conversation.OUVERTURE
    # un créneau raconté qui recouvre un événement n'est pas un doublon à inscrire
    assert calendrier.deja_dans({"jour": "aujourdhui", "debut": "11:30", "fin": "18:00", "quoi": "cours"}, creneaux)
    assert not calendrier.deja_dans({"jour": "aujourdhui", "debut": "18:27", "fin": "19:30", "quoi": "train"}, creneaux)


@pytest.mark.asyncio
async def test_le_calendrier_d_abord_puis_ce_qu_il_raconte(client, auth_headers, db_session, faux, monkeypatch):
    aujourdhui = cafe.maintenant_paris().date().isoformat()
    evts = [{"titre": "Cours", "debut": f"{aujourdhui}T11:45:00+01:00", "fin": f"{aujourdhui}T18:00:00+01:00",
             "journee_entiere": False}]
    inscrits = []

    async def lire(jour):
        return evts

    async def etat():
        return "autorise"

    async def inscrire(titre, debut, fin, notes=""):
        inscrits.append((titre, f"{debut:%H:%M}", f"{fin:%H:%M}"))
        return f"id-{len(inscrits)}"
    monkeypatch.setattr(calendrier, "evenements_du_jour", lire)
    monkeypatch.setattr(calendrier, "etat", etat)
    monkeypatch.setattr(calendrier, "inscrire", inscrire)

    # en arrivant : il a déjà lu le calendrier
    r = await client.get("/api/v1/assistant/aujourdhui", headers=auth_headers)
    assert r.json()["ouverture"].startswith("Bonjour ! Dans ton calendrier aujourd'hui : Cours 11 h 45–18 h.")

    faux.creneaux.append({"creneaux": [
        {"jour": "aujourdhui", "date": None, "debut": "11:45", "fin": "18:00", "quoi": "cours"},
        {"jour": "aujourdhui", "date": None, "debut": "18:27", "fin": "21:30", "quoi": "train puis conseil"},
    ], "horizon": None})
    faux.reponses.append(tour("D'accord."))
    etat_ = (await parler(client, auth_headers, "En plus, train à 18 h 27 puis le conseil, j'arrive à 21 h 30.")).json()
    assert etat_["fil"][0]["texte"].startswith("Bonjour ! Dans ton calendrier")
    # le cours est dans le calendrier : seul le train est à inscrire
    assert [c["quoi"] for c in etat_["calendrier"]["a_inscrire"]] == ["train puis conseil"]
    assert etat_["journee"]["pris"] == ["Cours 11:45–18:00", "train puis conseil 18:27–21:30"]
    assert "Son calendrier : lu" in faux.appels[0]["messages"][0]["content"]

    r = await client.post("/api/v1/assistant/calendrier/inscrire", headers=auth_headers)
    assert r.status_code == 200
    assert inscrits == [("Train puis conseil", "18:27", "21:30")]
    assert r.json()["calendrier"]["a_inscrire"] == []
    assert "« Atelier »" in r.json()["fil"][-1]["texte"]

    # au tour suivant, il ne le repropose pas (même si le calendrier ne l'a pas encore renvoyé)
    faux.reponses.append(tour("Bien."))
    etat_ = (await parler(client, auth_headers, "Et je dois préparer la note sur l'eau.")).json()
    assert etat_["calendrier"]["a_inscrire"] == []
    r = await client.post("/api/v1/assistant/calendrier/inscrire", headers=auth_headers)
    assert r.status_code == 409


@pytest.mark.asyncio
async def test_ne_pas_inscrire_et_calendrier_qui_refuse(client, auth_headers, db_session, faux, monkeypatch):
    async def lire(jour):
        return []

    async def etat():
        return "autorise"

    async def refuse(*args, **kwargs):
        return None
    monkeypatch.setattr(calendrier, "evenements_du_jour", lire)
    monkeypatch.setattr(calendrier, "etat", etat)
    monkeypatch.setattr(calendrier, "inscrire", refuse)
    faux.creneaux.append({"creneaux": [{"jour": "aujourdhui", "date": None, "debut": "10:00", "fin": "21:30", "quoi": "cours"}],
                          "horizon": None})
    faux.reponses.append(tour("D'accord."))
    etat_ = (await parler(client, auth_headers, "Cours de 10 h à 21 h 30.")).json()
    assert "calendrier est vide" in etat_["fil"][0]["texte"]
    assert len(etat_["calendrier"]["a_inscrire"]) == 1
    r = await client.post("/api/v1/assistant/calendrier/inscrire", headers=auth_headers)
    assert r.status_code == 503 and "Calendrier" in json.dumps(r.json(), ensure_ascii=False)
    r = await client.post("/api/v1/assistant/calendrier/ignorer", headers=auth_headers)
    assert r.json()["calendrier"]["a_inscrire"] == []
    faux.reponses.append(tour("Bien."))
    assert (await parler(client, auth_headers, "Rien d'autre.")).json()["calendrier"]["a_inscrire"] == []


@pytest.mark.asyncio
async def test_merci_apres_une_action_ne_la_double_pas(client, auth_headers, db_session, faux):
    action = {"projet_id": None, "titre": "Trame de la présentation", "consigne": "Une trame.", "relecture_min": 15}
    faux.reponses.append(tour("Je peux te préparer une trame : tu me dis Vas-y ?", intention="agir", action_ia=action))
    etat = (await parler(client, auth_headers, "Je dois préparer la présentation du studio.")).json()
    premiere = etat["fil"][-1]["action"]
    faux.reponses.append(tour("Avec plaisir : clique sur Vas-y.", intention="agir", action_ia=action))
    etat = (await parler(client, auth_headers, "super merci!")).json()
    # pas de deuxième carte ; la première reste ouverte
    assert etat["fil"][-1]["action"] is None
    assert (await db_session.get(PropositionAssistant, premiere["id"])).reponse is None



@pytest.mark.asyncio
async def test_j_ai_repondu_regenere_reprend_la_meme_tache(client, auth_headers, db_session, faux):
    """11/12 : « j'ai répondu, il faut regénérer le mail » créait une deuxième tâche."""
    from app.models.task import TaskStatus
    action = {"projet_id": None, "titre": "Mail de convocation à l'AG", "consigne": "Un mail.", "relecture_min": 10}
    faux.reponses.append(tour("Je te prépare le mail : Vas-y ?", intention="agir", action_ia=action))
    etat = (await parler(client, auth_headers, "Je dois convoquer l'AG de l'asso.")).json()
    action_id = etat["fil"][-1]["action"]["id"]
    tache_id = (await client.post(f"/api/v1/assistant/propositions/{action_id}/lancer", headers=auth_headers)).json()["tache_id"]
    tache = await db_session.get(Task, tache_id)
    tache.status, tache.generated_code, tache.user_notes = TaskStatus.COMPLETED, "Objet : AG\nQuorum ?", "Pas de quorum."
    await db_session.commit()

    # le modèle repropose une action : le code ne la crée pas, et offre de reprendre
    faux.reponses.append(tour("Je peux le reprendre avec tes réponses.", intention="agir", action_ia=action))
    etat = (await parler(client, auth_headers, "J'ai répondu sous la tâche, regénère le mail ; délai de 10 jours.")).json()
    dernier = etat["fil"][-1]
    assert dernier["action"] is None
    assert dernier["refaire"]["tache_id"] == tache_id and "Mail de convocation" in dernier["refaire"]["titre"]
    assert "reprendre « Mail de convocation à l'AG »" in faux.appels[-1]["messages"][0]["content"]
    assert (await db_session.execute(select(PropositionAssistant))).scalars().all().__len__() == 1
    await db_session.refresh(tache)
    assert tache.user_notes.startswith("Pas de quorum.") and "délai de 10 jours" in tache.user_notes

    # la carte « Refaire » : la même tâche repart
    assert (await client.post(f"/api/v1/tasks/{tache_id}/refaire", headers=auth_headers)).json()["status"] == "ready"


def test_une_fete_dans_trois_calendriers_ne_se_dit_qu_une_fois():
    fete = {"titre": "La veille de Noël", "journee_entiere": True}
    assert calendrier.journees_entieres([fete, dict(fete), dict(fete)]) == ["La veille de Noël"]
