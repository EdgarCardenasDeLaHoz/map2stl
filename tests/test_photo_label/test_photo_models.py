"""Payloads of ``/api/photo/*`` fit their ``app.api_models.photo`` models (F-APICONTRACT 9b).

Uses the temp-region fixture of ``test_photo_solve_router``. The routes return plain dicts from the
solver, so the models document the body in OpenAPI and this test checks them against real payloads.
"""

from __future__ import annotations

import time

from test_photo_solve_router import RID, _jpeg, region  # noqa: F401  (region is a fixture)

from app.api_models import photo as m
from app.server.core.registration import photo_solve as ps


def test_listing_payloads(client, region):  # noqa: F811
    m.PhotoRegionList.model_validate(client.get("/api/photo/regions").json())
    listing = m.PhotoList.model_validate(client.get(f"/api/photo/regions/{RID}/photos").json())
    assert listing.photos[0].pairs == 0 and listing.photos[0].solved is False


def test_upload_and_footprints_payloads(client, region):  # noqa: F811
    added = client.post(f"/api/photo/regions/{RID}/photos", params={"name": "a.jpg"}, content=_jpeg(80, 60))
    parsed = m.PhotoAdded.model_validate(added.json())
    assert not parsed.model_extra and parsed.w == 80
    fp = client.get(f"/api/photo/regions/{RID}/footprints", params={"lat": 37.1801, "lon": -3.5899})
    assert not m.Footprints.model_validate(fp.json()).model_extra


def test_heights_and_job_payloads(client, region, monkeypatch):  # noqa: F811
    path = client.get(f"/api/photo/regions/{RID}/photos").json()["photos"][0]["path"]
    rows = [{"building": "100", "lat": 37.18, "lon": -3.59, "photo_m": 14.5, "osm_m": 9}]
    saved = client.post(f"/api/photo/regions/{RID}/heights", json={"photo": path, "rows": rows}).json()
    assert not m.HeightsSaved.model_validate(saved).model_extra
    monkeypatch.setattr(ps, "candidates", lambda *a, **k: {"ok": True, "candidates": []})
    job = client.post(f"/api/photo/regions/{RID}/register", json={"photo": path}).json()
    m.PhotoJob.model_validate(job)
    for _ in range(100):
        job = client.get(f"/api/photo/jobs/{job['task_id']}").json()
        if job["status"] != "running":
            break
        time.sleep(0.05)
    done = m.PhotoJob.model_validate(job)
    assert done.status == "done" and not done.model_extra


def test_schema_documents_the_routes(client):
    paths = client.get("/openapi.json").json()["paths"]
    ref = paths["/api/photo/regions/{region}/footprints"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    assert ref == {"$ref": "#/components/schemas/Footprints"}
    assert "404" in paths["/api/photo/regions/{region}/photos"]["get"]["responses"]
