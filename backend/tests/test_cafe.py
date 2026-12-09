"""
Le café (lot 2 de l'assistant du matin).

Chaque veille du café a son jour et tourne la veille au soir pour être prête le
matin ; trois veilles types s'activent d'un bouton ; la revue ne montre que les
veilles du jour ; les idées du jour sont écrites une fois et ne citent que de
vrais projets. Le projet « Le café » n'est qu'un contenant : jamais résumé.
"""

import json
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.models.project import Project
from app.models.veille_result import VeilleResult, VeilleResultType
from app.models.veille_topic import VeilleTopic
from app.services import cafe

H = lambda heure: datetime(*heure, tzinfo=timezone.utc)  # noqa: E731


class ClientFactice:
    def __init__(self, *reponses):
        self.reponses = list(reponses)
        self.appels = []

    def chat(self, **kwargs):
        self.appels.append(kwargs)
        return {"message": {"content": self.reponses.pop(0)}, "done_reason": "stop"}


@pytest.fixture(autouse=True)
def sans_ollama(monkeypatch):
    monkeypatch.setattr(cafe, "llm_limits", lambda model, prompt, sortie, plafond=None: {"num_predict": sortie})
    monkeypatch.setattr(cafe, "think_kwargs", lambda model: {})
    monkeypatch.setattr(cafe, "resolve_model", lambda prefere, usage="": "rapide")


# ------------------------------------------------------------------ dates --

def test_la_veille_du_lundi_tourne_le_dimanche_soir():
    # mercredi 9 décembre 2026, 10 h à Paris (9 h UTC)
    assert cafe.prochain_passage(0, H((2026, 12, 9, 9))) == datetime(2026, 12, 13, 17, 0)
    # dimanche 13, 17 h à Paris : le passage de 18 h est encore à venir
    assert cafe.prochain_passage(0, H((2026, 12, 13, 16))) == datetime(2026, 12, 13, 17, 0)
    # dimanche 13, 19 h : manqué, la semaine suivante
    assert cafe.prochain_passage(0, H((2026, 12, 13, 18))) == datetime(2026, 12, 20, 17, 0)
    # heure d'été : 18 h à Paris = 16 h UTC
    assert cafe.prochain_passage(1, H((2026, 7, 1, 8))) == datetime(2026, 7, 6, 16, 0)


def test_une_veille_du_cafe_se_replanifie_sur_son_jour():
    veille = VeilleTopic(name="x", scan_frequency="weekly", cafe_jour=3)
    passage = veille.calculate_next_scan()
    # tourne un mercredi soir pour être servie le jeudi
    assert passage.replace(tzinfo=timezone.utc).astimezone(cafe.PARIS).weekday() == 2


# ---------------------------------------------------------- les veilles --

@pytest.mark.asyncio
async def test_un_bouton_active_une_veille_type_une_seule_fois(client, auth_headers, db_session):
    r = await client.post("/api/v1/cafe/modeles/ecologie", headers=auth_headers)
    assert r.status_code == 201
    veille = r.json()
    assert veille["nom"] == "Revue de presse écologique" and veille["jour"] == 1
    r = await client.post("/api/v1/cafe/modeles/ecologie", headers=auth_headers)
    assert r.json()["id"] == veille["id"]

    projets = (await db_session.execute(select(Project).where(Project.name == cafe.NOM_PROJET))).scalars().all()
    assert len(projets) == 1 and cafe.est_projet_du_cafe(projets[0])
    topic = await db_session.get(VeilleTopic, veille["id"])
    # premier passage tout de suite, pour voir ce qu'elle ramène
    assert topic.next_scan <= datetime.now(timezone.utc)

    r = await client.get("/api/v1/cafe", headers=auth_headers)
    modeles = {m["cle"]: m["actif"] for m in r.json()["modeles"]}
    assert modeles == {"appels_offres": False, "ecologie": True, "tendances_visuelles": False}
    assert (await client.post("/api/v1/cafe/modeles/inconnu", headers=auth_headers)).status_code == 404


@pytest.mark.asyncio
async def test_creer_une_veille_du_cafe_et_changer_son_jour(client, auth_headers, db_session):
    r = await client.post("/api/v1/cafe/veilles", headers=auth_headers, json={
        "nom": "Résidences", "portee": "culturelle", "mots_cles": "résidence d'artiste, appel à candidatures\n", "jour": 4,
    })
    assert r.status_code == 201
    veille = r.json()
    assert veille["mots_cles"] == ["résidence d'artiste", "appel à candidatures"]
    assert veille["portee"] == "culturelle" and veille["jour"] == 4

    r = await client.patch(f"/api/v1/cafe/veilles/{veille['id']}", headers=auth_headers, json={"jour": 6})
    assert r.json()["jour"] == 6
    topic = await db_session.get(VeilleTopic, veille["id"])
    await db_session.refresh(topic)
    passage = topic.next_scan.astimezone(cafe.PARIS)
    assert passage.weekday() == 5 and passage.hour == 18

    r = await client.patch(f"/api/v1/cafe/veilles/{veille['id']}", headers=auth_headers, json={"actif": False})
    assert r.json()["actif"] is False and r.json()["prochain_passage"] is None
    assert (await client.post("/api/v1/cafe/veilles", headers=auth_headers, json={
        "nom": "x", "portee": "inconnue", "mots_cles": "a", "jour": 1})).status_code == 422


@pytest.mark.asyncio
async def test_modifier_une_veille_du_cafe(client, auth_headers, db_session):
    veille = (await client.post("/api/v1/cafe/modeles/ecologie", headers=auth_headers)).json()
    assert veille["description"].startswith("Actualité de l'écologie")
    r = await client.patch(f"/api/v1/cafe/veilles/{veille['id']}", headers=auth_headers, json={
        "nom": "Écologie et numérique", "portee": "culturelle",
        "mots_cles": "low-tech, sobriété\nfestival écologie", "description": "  Pour les ateliers.  ",
    })
    assert r.status_code == 200
    modifiee = r.json()
    assert modifiee["nom"] == "Écologie et numérique" and modifiee["portee"] == "culturelle"
    assert modifiee["mots_cles"] == ["low-tech", "sobriété", "festival écologie"]
    assert modifiee["description"] == "Pour les ateliers." and modifiee["jour"] == 1

    # renommée, elle reste la veille type : le bouton ne la recrée pas
    r = await client.get("/api/v1/cafe", headers=auth_headers)
    assert {m["cle"]: m["actif"] for m in r.json()["modeles"]}["ecologie"] is True
    assert (await client.post("/api/v1/cafe/modeles/ecologie", headers=auth_headers)).json()["id"] == veille["id"]

    # mêmes règles qu'à la création
    for invalide in ({"nom": "  "}, {"mots_cles": " , "}, {"portee": "inconnue"}):
        r = await client.patch(f"/api/v1/cafe/veilles/{veille['id']}", headers=auth_headers, json=invalide)
        assert r.status_code == 422, invalide
    topic = await db_session.get(VeilleTopic, veille["id"])
    await db_session.refresh(topic)
    assert topic.name == "Écologie et numérique" and topic.keywords == ["low-tech", "sobriété", "festival écologie"]


@pytest.mark.asyncio
async def test_la_veille_d_un_autre_compte_est_introuvable(client, auth_headers):
    identifiants = {"email": "autre-cafe@example.com", "password": "Autre-cafe-123"}
    await client.post("/api/v1/auth/register", json={**identifiants, "full_name": "Autre"})
    jeton = (await client.post("/api/v1/auth/login", json=identifiants)).json()["access_token"]
    r = await client.post("/api/v1/cafe/modeles/ecologie", headers={"Authorization": f"Bearer {jeton}"})
    r = await client.patch(f"/api/v1/cafe/veilles/{r.json()['id']}", headers=auth_headers, json={"jour": 2})
    assert r.status_code == 404


# --------------------------------------------------------------- la revue --

async def _veille_du_jour_avec_trouvailles(client, auth_headers, db_session, jour):
    r = await client.post("/api/v1/cafe/veilles", headers=auth_headers, json={
        "nom": "Du jour", "portee": "actualites", "mots_cles": "a", "jour": jour})
    autre = await client.post("/api/v1/cafe/veilles", headers=auth_headers, json={
        "nom": "D'un autre jour", "portee": "actualites", "mots_cles": "b", "jour": (jour + 1) % 7})
    for topic_id, titre, score in ((r.json()["id"], "Bonne trouvaille", 90), (r.json()["id"], "Moyenne", 65),
                                   (autre.json()["id"], "Pas aujourd'hui", 99)):
        db_session.add(VeilleResult(topic_id=topic_id, result_type=VeilleResultType.TECH_ARTICLE, title=titre,
                                    relevance_score=score, ai_summary=f"Résumé de {titre}"))
    await db_session.commit()
    return r.json()["id"]


@pytest.mark.asyncio
async def test_la_revue_ne_sert_que_les_veilles_du_jour(client, auth_headers, db_session):
    jour = cafe.jour_du_cafe().weekday()
    await _veille_du_jour_avec_trouvailles(client, auth_headers, db_session, jour)
    r = await client.get("/api/v1/cafe", headers=auth_headers)
    revue = r.json()
    assert [v["nom"] for v in revue["veilles_du_jour"]] == ["Du jour"]
    assert [t["titre"] for t in revue["trouvailles"]] == ["Bonne trouvaille", "Moyenne"]
    assert revue["veilles_du_jour"][0]["en_preparation"] is False


@pytest.mark.asyncio
async def test_les_idees_ne_citent_que_de_vrais_projets_et_sont_gardees(client, auth_headers, db_session, monkeypatch):
    jour = cafe.jour_du_cafe().weekday()
    await _veille_du_jour_avec_trouvailles(client, auth_headers, db_session, jour)
    r = await client.post("/api/v1/projects/", json={"name": "Bulletin", "type": "personal"}, headers=auth_headers)
    projet_id = r.json()["id"]
    await client.put(f"/api/v1/projects/{projet_id}", json={"status": "ACTIVE"}, headers=auth_headers)
    faux = ClientFactice(json.dumps({"idees": [
        {"texte": "Lire la bonne trouvaille et noter une piste pour le bulletin.", "projet_id": projet_id},
        {"texte": "Essayer l'outil vu ce matin.", "projet_id": 424242},
        {"texte": "Une troisième.", "projet_id": None},
        {"texte": "Une quatrième de trop.", "projet_id": None},
    ]}))
    monkeypatch.setattr(cafe, "Client", lambda host=None: faux)

    idees = (await client.get("/api/v1/cafe/idees", headers=auth_headers)).json()
    assert len(idees) == 3
    assert idees[0]["projet_id"] == projet_id and idees[0]["projet"] == "Bulletin"
    assert idees[1]["projet_id"] is None   # un id inventé est retiré
    # le projet « Le café » n'est jamais proposé aux idées
    assert cafe.NOM_PROJET not in faux.appels[0]["messages"][0]["content"]

    # mêmes trouvailles : pas de second appel au modèle
    again = (await client.get("/api/v1/cafe/idees", headers=auth_headers)).json()
    assert again == idees and len(faux.appels) == 1


@pytest.mark.asyncio
async def test_le_cafe_n_est_pas_un_projet_a_resumer(client, auth_headers, db_session):
    from app.services import project_summary as ps
    await client.post("/api/v1/cafe/modeles/appels_offres", headers=auth_headers)
    projets = await ps.projets_a_resumer(db_session)
    assert cafe.NOM_PROJET not in [p.name for p in projets]
    r = await client.get("/api/v1/resumes", headers=auth_headers)
    assert cafe.NOM_PROJET not in [p["name"] for p in r.json()]
