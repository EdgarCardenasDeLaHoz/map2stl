"""Payloads of ``/api/plate/*`` fit their ``app.api_models.plate`` models (F-APICONTRACT 9c).

Uses the synthetic pack of ``test_plate_align_router``. The routes keep their body bytes: the models
add nothing (no ``model_extra``) and no default is added to a field the route did not return.
"""

from __future__ import annotations

import time

from test_plate_align_router import IDENTITY, SLUG, pack  # noqa: F401  (pack is a fixture)

from app.api_models import plate as m


def test_plate_payloads(client, pack):  # noqa: F811
    listing = client.get("/api/plate/plates")
    assert not m.PlateList.model_validate(listing.json()).model_extra
    assert not m.PlateSummary.model_validate(listing.json()["plates"][0]).model_extra
    detail = client.get(f"/api/plate/plates/{SLUG}").json()
    assert not m.PlateDetail.model_validate(detail).model_extra
    assert list(detail) == list(m.PlateDetail.model_fields)       # same key order as declared
    score = client.post(f"/api/plate/plates/{SLUG}/score", json={"matrix": IDENTITY}).json()
    assert not m.PlateScore.model_validate(score).model_extra
    saved = client.post(f"/api/plate/plates/{SLUG}/save", json={"payload": {"transform": IDENTITY}}).json()
    assert not m.PlateSaved.model_validate(saved).model_extra


def test_plate_job_payload(client, pack):  # noqa: F811
    j = client.post(f"/api/plate/plates/{SLUG}/refine", json={"matrix": IDENTITY}).json()
    for _ in range(100):
        j = client.get(f"/api/plate/jobs/{j['task_id']}").json()
        if j["status"] != "running":
            break
        time.sleep(0.1)
    parsed = m.PlateJob.model_validate(j)
    assert parsed.status == "done" and parsed.result["confidence"] is None


def test_schema_documents_the_routes(client):
    ops = client.get("/openapi.json").json()["paths"]
    ref = ops["/api/plate/plates/{slug}"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    assert ref["$ref"].endswith("/PlateDetail")
    assert "404" in ops["/api/plate/plates/{slug}"]["get"]["responses"]
