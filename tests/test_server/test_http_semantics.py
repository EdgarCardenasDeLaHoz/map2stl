"""F-APICONTRACT 10b: method semantics. File builds of a finished job are ``GET /api/export/{task_id}/{file}``,
creates answer 201 with ``Location``, deletes answer 204, state changes with no body take a noun path."""

from __future__ import annotations

import re

import pytest
from test_layers_composite_height_models import _box_stl_bytes, _redirect_cache  # noqa: F401  (fixtures)

from app.server.core.export import export_tasks as et

VERBS = {"start", "cancel", "fetch", "save", "browse", "upload", "import", "prune", "score", "refine",
         "refetch", "slice", "solve", "register", "auto-register", "complete", "heightmap", "screen",
         "open-in-cura", "commons", "detect-ski"}


@pytest.fixture
def done_task(tmp_path):
    f = tmp_path / "m.stl"
    f.write_bytes(b"solid x\nendsolid x\n")
    t = et.ExportTask(task_id="sem-done", status="complete")
    t.result_path, t.filename = str(f), "m.stl"
    et._registry.add(t)
    yield t
    et._registry.pop("sem-done")


def test_task_file_routes_new_and_deprecated_alias(client, done_task):
    assert client.get("/api/export/nope/download").status_code == 404
    assert client.get("/api/export/nope/pieces").status_code == 404
    assert client.get("/api/export/nope/bogus").status_code == 422
    old = client.get("/api/export/download/nope")
    assert old.status_code == 404 and old.json()["detail"] == "Task not found or not complete"
    r = client.get("/api/export/sem-done/download")
    assert r.status_code == 200 and r.content.startswith(b"solid")


def test_prunes_noun_path_and_alias_agree(client):
    new = client.post("/api/cache/prunes").json()
    old = client.post("/api/cache/prune").json()
    assert new == old and new["dry_run"] is True


def test_region_create_201_location_and_delete_204(client):
    r = client.post("/api/regions", json={"name": "Sem Region", "north": 2, "south": 1, "east": 2, "west": 1})
    assert r.status_code == 201 and r.headers["location"] == "/api/regions/Sem%20Region"
    d = client.delete(r.headers["location"])
    assert d.status_code == 204 and d.content == b""
    assert client.delete("/api/regions/Sem%20Region").status_code == 404


def test_mesh_upload_201_and_delete_204(client, _box_stl_bytes):  # noqa: F811
    r = client.post("/api/layers/mesh/upload", files={"file": ("box.stl", _box_stl_bytes, "application/octet-stream")})
    assert r.status_code == 201 and r.headers["location"] == f"/api/layers/mesh/{r.json()['upload_id']}"
    assert client.delete(r.headers["location"]).status_code == 204


def test_landmark_delete_is_204(client):
    client.post("/api/regions", json={"name": "LM", "north": 2, "south": 1, "east": 2, "west": 1})
    spec = {"kind": "height", "height_m": 20}
    assert client.put("/api/regions/LM/landmarks/way/1", json=spec).status_code == 200
    assert client.delete("/api/regions/LM/landmarks/way/1").status_code == 204
    assert client.delete("/api/regions/LM/landmarks/way/1").status_code == 404


def test_session_api_request_accepts_204():
    from app.session._terrain_session._base import _BaseMixin

    class R:
        ok, status_code, content, reason, url = True, 204, b"", "No Content", "http://x"

    sess = _BaseMixin.__new__(_BaseMixin)
    sess._send_request = lambda m, e, **k: ("delete", R())
    assert sess._api_request("delete", "/api/regions/x") == {}


def test_verb_segments_are_only_the_known_set(client):
    """No new verb path appears unnoticed: every non-deprecated operation with a verb segment is listed."""
    paths = client.get("/openapi.json").json()["paths"]
    found = sorted(f"{m.upper()} {p}" for p, ops in paths.items() for m, op in ops.items()
                   if isinstance(op, dict) and not op.get("deprecated")
                   and any(seg in VERBS for seg in re.split(r"/", p)))
    assert found == KNOWN_VERB_PATHS, "a verb path was added or removed: update the plan's 10b list"


# The verb routes still to be renamed to nouns (each keeps working); the list may only shrink.
KNOWN_VERB_PATHS: list[str] = [
    "GET /api/photo/regions/{region}/screen",
    "POST /api/auth/earth-engine/complete",
    "POST /api/auth/earth-engine/start",
    "POST /api/auth/tile-store/browse",
    "POST /api/benchmark/score",
    "POST /api/cities/start",
    "POST /api/export/start",
    "POST /api/height/fetch",
    "POST /api/layers/mesh/library/{rel_path}/auto-register",
    "POST /api/layers/mesh/library/{rel_path}/heightmap",
    "POST /api/layers/mesh/library/{rel_path}/register",
    "POST /api/layers/mesh/upload",
    "POST /api/layers/mesh/{upload_id}/auto-register",
    "POST /api/layers/mesh/{upload_id}/heightmap",
    "POST /api/layers/mesh/{upload_id}/register",
    "POST /api/photo/regions/{region}/commons",
    "POST /api/photo/regions/{region}/commons/add",
    "POST /api/photo/regions/{region}/register",
    "POST /api/photo/regions/{region}/screen",
    "POST /api/photo/regions/{region}/solve",
    "POST /api/plate/plates/{slug}/refetch",
    "POST /api/plate/plates/{slug}/refine",
    "POST /api/plate/plates/{slug}/save",
    "POST /api/plate/plates/{slug}/score",
    "POST /api/print/open-in-cura",
    "POST /api/print/slice",
    "POST /api/recipes/import",
    "POST /api/regions/detect-ski",
    "POST /api/registration/critic/score",
    "POST /api/registration/plate/start",
]
