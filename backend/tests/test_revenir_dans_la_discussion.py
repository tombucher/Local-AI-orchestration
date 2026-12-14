"""14/12, demande de Tom : « modifier mon dernier message et pouvoir lui renvoyer ».
Effacer un de ses messages efface aussi tout ce qui le suit : la discussion
reprend à cet endroit."""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from app.models.ideation_message import IdeationMessage, MessageRole


async def _discussion(client, auth_headers, db):
    pid = (await client.post("/api/v1/projects/", json={
        "name": "Microtypographie", "type": "personal", "features": {"code_gen": True},
    }, headers=auth_headers)).json()["id"]
    t0 = datetime(2026, 12, 14, 10, 0)
    ids = []
    for i, (role, texte) in enumerate([
        (MessageRole.ASSISTANT, "Bonjour"), (MessageRole.USER, "Les exposants sont à 0"),
        (MessageRole.ASSISTANT, "放弃"), (MessageRole.USER, "En français !"),
        (MessageRole.ASSISTANT, "Pardon."),
    ]):
        m = IdeationMessage(project_id=pid, role=role, content=texte, meta={},
                            created_at=t0 + timedelta(minutes=i))
        db.add(m)
        await db.flush()
        ids.append(m.id)
    await db.commit()
    return pid, ids


async def _restants(db, pid):
    db.expire_all()
    return [m.content for m in (await db.execute(select(IdeationMessage).where(
        IdeationMessage.project_id == pid).order_by(IdeationMessage.created_at))).scalars()]


@pytest.mark.asyncio
async def test_effacer_un_message_efface_la_suite(client, auth_headers, db_session):
    pid, ids = await _discussion(client, auth_headers, db_session)
    r = await client.delete(f"/api/v1/ideation/messages/{pid}/{ids[1]}", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["efface"] == 4
    assert await _restants(db_session, pid) == ["Bonjour"]


@pytest.mark.asyncio
async def test_on_ne_revient_qu_a_un_message_de_tom(client, auth_headers, db_session):
    pid, ids = await _discussion(client, auth_headers, db_session)
    r = await client.delete(f"/api/v1/ideation/messages/{pid}/{ids[2]}", headers=auth_headers)
    assert r.status_code == 400
    r = await client.delete(f"/api/v1/ideation/messages/{pid + 1}/{ids[3]}", headers=auth_headers)
    assert r.status_code == 404
    assert len(await _restants(db_session, pid)) == 5
