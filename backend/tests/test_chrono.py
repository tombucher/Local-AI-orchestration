"""Le chrono de la barre du haut (suivi du temps)."""
import pytest


@pytest.mark.asyncio
async def test_le_bouton_stop_arrete_le_chrono(client, auth_headers):
    r = await client.post("/api/v1/projects/", json={"name": "Chrono", "type": "personal"}, headers=auth_headers)
    projet_id = r.json()["id"]
    r = await client.post("/api/v1/time/start", json={"project_id": projet_id}, headers=auth_headers)
    assert r.status_code == 201, r.text
    assert (await client.get("/api/v1/time/current", headers=auth_headers)).json() is not None

    # 15/12 : le bouton envoie une requête SANS corps → 422, chrono inarrêtable
    r = await client.post("/api/v1/time/stop", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["ended_at"] and r.json()["duration_seconds"] >= 0
    assert (await client.get("/api/v1/time/current", headers=auth_headers)).json() is None

    # Avec une note, ça marche toujours
    await client.post("/api/v1/time/start", json={"project_id": projet_id}, headers=auth_headers)
    r = await client.post("/api/v1/time/stop", json={"notes": "relu"}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["notes"] == "relu"
