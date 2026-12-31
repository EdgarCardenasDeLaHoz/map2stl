"""Payloads of ``/api/registration/*`` fit their ``app.api_models.registration`` models (F-APICONTRACT 9c)."""

from __future__ import annotations

import time

from test_registration_panel import pack_dir, write_pack  # noqa: F401  (pack_dir is a fixture)

from app.api_models import registration as m
from app.server.core.registration import plate_registration


def test_pack_and_match_payloads(client, pack_dir):  # noqa: F811
    write_pack(pack_dir)
    packs = client.get("/api/registration/packs").json()
    parsed = m.RegistrationPacks.model_validate(packs)
    assert not parsed.model_extra and not parsed.packs[0].model_extra
    match = client.get("/api/registration/match", params={"rel_path": "Testcity,_Spain/a.stl"}).json()
    assert not m.RegistrationMatch.model_validate(match).model_extra


def test_task_and_references_payloads(client, pack_dir, monkeypatch):  # noqa: F811
    # A real placement fetches terrain in a background thread that can outlive the test.
    monkeypatch.setattr(plate_registration, "run_plate_registration", lambda slug, **kw: {"slug": slug})
    write_pack(pack_dir)
    task = client.post("/api/registration/plate/start", json={"slug": "testcity_spain"}).json()
    assert not m.PlateRegistrationTask.model_validate(task).model_extra
    for _ in range(200):
        task = client.get(f"/api/registration/plate/status/{task['task_id']}").json()
        if task["status"] != "running":
            break
        time.sleep(0.05)
    m.PlateRegistrationTask.model_validate(task)
    cancelled = client.post(f"/api/registration/plate/cancel/{task['task_id']}").json()
    m.PlateRegistrationTask.model_validate(cancelled)
    refs = client.get("/api/registration/critic/references",
                      params={"north": 1, "south": 0, "east": 1, "west": 0}).json()
    parsed = m.CriticReferences.model_validate(refs)
    assert not parsed.model_extra and parsed.references[-1].kind == "ndsm"


def test_schema_documents_the_routes(client):
    ops = client.get("/openapi.json").json()["paths"]
    start = ops["/api/registration/plate/start"]["post"]["responses"]
    assert start["202"]["content"]["application/json"]["schema"]["$ref"].endswith("/PlateRegistrationTask")
    assert "404" in start
    assert "400" in ops["/api/registration/critic/score"]["post"]["responses"]
