"""14/12 : « je ne vois pas de modifications » — le café a sa propre conversation.
Revenir à un de ses messages efface la suite et défait ce que ces tours avaient
décidé : propositions et actions nées des réponses effacées, réponses données
depuis (la question redevient ouverte). Un travail déjà lancé reste."""

import pytest
from sqlalchemy import select

from app.models.assistant import PropositionAssistant
from tests.test_assistant_conversation import _projet, faux, parler, resume, sans_ollama, tour  # noqa: F401


async def _revenir(client, auth_headers, etat, index):
    return await client.post("/api/v1/assistant/revenir", headers=auth_headers,
                             json={"index": index, "at": etat["fil"][index]["at"]})


@pytest.mark.asyncio
async def test_revenir_efface_la_suite_et_ce_qu_elle_avait_decide(client, auth_headers, db_session, faux):
    pid = await _projet(client, auth_headers, db_session, "Microtypographie", resume())
    faux.reponses.append(tour("Tu pourrais avancer sur la microtypographie.", proposition={
        "projet_id": pid, "raison": "Il attend.", "geste": "Relire le script.", "duree_min": 30}))
    etat = (await parler(client, auth_headers, "J'ai deux heures cet après-midi.")).json()
    proposition = etat["fil"][2]["proposition"]
    assert proposition is not None
    # il répond par écrit : le modèle y voit un « autre chose », la proposition est close
    faux.reponses.append(tour("放弃", reponse_a_la_proposition="autre_chose"))
    etat = (await parler(client, auth_headers, "Plutôt autre chose")).json()
    assert len(etat["fil"]) == 5
    assert (await db_session.get(PropositionAssistant, proposition["id"])).reponse == "autre_chose"

    # revenir à « Plutôt autre chose » : la proposition redevient ouverte
    r = await _revenir(client, auth_headers, etat, 3)
    assert r.status_code == 200, r.text
    etat = r.json()
    assert [m["role"] for m in etat["fil"]] == ["assistant", "tom", "assistant"]
    db_session.expire_all()
    assert (await db_session.get(PropositionAssistant, proposition["id"])).reponse is None
    assert etat["fil"][2]["proposition"]["id"] == proposition["id"]

    # revenir au premier message : la proposition née de la réponse effacée disparaît
    etat = (await _revenir(client, auth_headers, etat, 1)).json()
    assert [m["role"] for m in etat["fil"]] == ["assistant"]
    db_session.expire_all()
    assert (await db_session.execute(select(PropositionAssistant))).scalars().all() == []
    assert etat["journee"]["texte"] is None


@pytest.mark.asyncio
async def test_on_ne_revient_qu_a_ses_messages_et_un_travail_lance_reste(client, auth_headers, db_session, faux):
    faux.reponses.append(tour("Je peux préparer l'ordre du jour.", action_ia={
        "projet_id": None, "titre": "Ordre du jour", "consigne": "Préparer l'ordre du jour.", "relecture_min": 20}))
    etat = (await parler(client, auth_headers, "Conseil ce soir.")).json()
    action = etat["fil"][2]["action"]
    assert (await _revenir(client, auth_headers, etat, 2)).status_code == 409          # une réponse de l'assistant
    r = await client.post("/api/v1/assistant/revenir", headers=auth_headers, json={"index": 1, "at": "autre"})
    assert r.status_code == 409                                                          # le fil a bougé
    await client.post(f"/api/v1/assistant/propositions/{action['id']}/lancer", headers=auth_headers)
    etat = (await _revenir(client, auth_headers, etat, 1)).json()
    assert len(etat["fil"]) == 1
    db_session.expire_all()
    assert (await db_session.get(PropositionAssistant, action["id"])) is not None       # lancé : gardé
