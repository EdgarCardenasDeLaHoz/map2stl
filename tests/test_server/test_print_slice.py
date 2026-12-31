"""Print view server half: app/server/core/export/slicer.py and app/server/routers/print.py.

Everything but ``test_real_cube_slice`` runs without Cura (``cura_paths`` and ``Popen`` are
patched); the real slice is skipped when no Cura install is found.
"""

import time

import pytest
import trimesh
from fastapi.testclient import TestClient
from numpy2stl.io import write_parts_file

import app.server.core.export.export_tasks as et
from app.server.core.export import slicer
from app.server.routers import print as print_router
from app.server.server import app

FAKE_PATHS = {"dir": "X", "engine": "X/CuraEngine.exe", "app": "X/UltiMaker-Cura.exe",
              "definition": "X/d.json", "search_path": "X"}

SYNTH_LOG = """[2026-12-05 19:59:58.728] [info] Progress: process accomplished in 0.033s
;Filament used: 0.668715m
[2026-12-05 19:59:58.729] [info] Print time (s): 635
[2026-12-05 19:59:58.729] [info] Filament (mm^3): 1608
"""
SYNTH_GCODE = ";FLAVOR:Marlin\n;TIME:6666\n;Filament used: 0m\n;LAYER_COUNT:49\n;LAYER:0\n;LAYER:1\n"


@pytest.fixture
def client():
    return TestClient(app, client=("127.0.0.1", 50000))


@pytest.fixture
def task(tmp_path):
    """A finished export task with pieces r0c0 (20 mm cube) and r0c1 (a bigger one)."""
    path = tmp_path / "pieces.parts"
    write_parts_file({"r0c0": trimesh.creation.box((20, 20, 20)),
                      "r0c1": trimesh.creation.box((300, 10, 10))}, path)
    t = et.ExportTask(task_id="print-test", status="complete")
    t.pieces_path = str(path)
    t.filename = "Breck Puzzle.zip"
    et._registry.add(t)
    yield t
    et._registry.pop("print-test")


def test_parse_engine_log():
    s = slicer.parse_engine_log(SYNTH_LOG)
    assert s == {"print_time_s": 635, "filament_mm3": 1608.0, "filament_m": 0.668715}
    assert slicer.parse_engine_log("nothing")["print_time_s"] is None


def test_parse_gcode_header_ignores_placeholder_time():
    h = slicer.parse_gcode_header(SYNTH_GCODE)
    assert h == {"layer_count": 49, "filament_m": 0.0}
    assert slicer.parse_gcode_header(";LAYER:0\n;LAYER:1\n;LAYER:2\n")["layer_count"] == 3


def test_cura_paths_env_override(tmp_path, monkeypatch, settings_override):
    settings_override(cura_dir=str(tmp_path))
    assert slicer.cura_paths() is None
    (tmp_path / "CuraEngine.exe").write_bytes(b"")
    p = slicer.cura_paths()
    assert p["engine"] == str(tmp_path / "CuraEngine.exe") and p["app"] is None
    (tmp_path / "UltiMaker-Cura.exe").write_bytes(b"")
    assert slicer.cura_paths()["app"] == str(tmp_path / "UltiMaker-Cura.exe")
    assert p["definition"].endswith("creality_ender3v3se.def.json")


def test_fit_to_bed_centres_and_refuses_oversize():
    m = trimesh.creation.box((20, 20, 20))
    m.apply_translation([500, -300, 40])
    fitted = slicer.fit_to_bed(m)
    assert fitted.bounds.tolist() == [[-10, -10, 0], [10, 10, 20]]
    with pytest.raises(slicer.SlicerError, match="larger than"):
        slicer.fit_to_bed(trimesh.creation.box((230, 10, 10)))


def _fake_profile():
    from app.server.core.export.cura_settings import Resolved
    return Resolved(
        {"layer_height": 0.12, "machine_start_gcode": "G28\nM420 S1\nM109 S{temp}", "temp": 200.0},
        {"line_width": 0.45, "gap": 5}, {"layer_height": None, "line_width": 0.4, "temp": None, "gap": 5})


def test_engine_command_passes_resolved_settings(monkeypatch):
    monkeypatch.setattr(slicer, "LEVEL_EVERY_PRINT", True)
    cmd = slicer.engine_command(FAKE_PATHS, "a.stl", "a.gcode", profile=_fake_profile(),
                                defs_dir="D")
    assert cmd[:2] == ["X/CuraEngine.exe", "slice"]
    assert cmd[cmd.index("-j") + 1].replace("\\", "/").endswith("D/creality_ender3v3se.def.json")
    e0 = cmd.index("-e0")
    assert "layer_height=0.12" in cmd[:e0] and "layer_height=0.12" not in cmd[e0:]
    assert "line_width=0.45" in cmd[e0:] and "line_width=0.45" in cmd[:e0]   # per-extruder: both
    assert not any(a.startswith("gap=") for a in cmd)                       # equals default: unsent
    start = next(a for a in cmd if a.startswith("machine_start_gcode="))
    assert "M109 S200" in start and "G29" in start and "\n" in start       # tokens + probe
    assert cmd[-4:] == ["-l", "a.stl", "-o", "a.gcode"]


def test_probe_before_printing_is_idempotent():
    src = "G28 ;Home\nM420 S1; Use saved mesh\nG92 E0"
    out = slicer.probe_before_printing(src)
    assert out.index("G29") < out.index("M420 S1") and out.count("M420 S1") == 1
    assert slicer.probe_before_printing(out) == out            # G29 already there
    assert slicer.probe_before_printing("G28\nG92 E0") == "G28\nG92 E0"   # no marker


@pytest.mark.skipif(slicer.cura_paths() is None, reason="Cura not installed")
def test_real_profile_is_the_v3se():
    r = slicer.resolve_profile(slicer.cura_paths())
    v = r.all_values
    assert (v["machine_width"], v["machine_depth"], v["machine_height"]) == (220, 220, 250)
    assert v["layer_height"] == 0.2 and v["top_layers"] == 4 and v["speed_print"] > 100
    assert v["material_print_temperature_layer_0"] == 200 and not r.failed


def test_slice_unknown_task_404(client):
    r = client.post("/api/print/slice", json={"task_id": "nope", "piece": "r0c0"})
    assert r.status_code == 404 and "error" in r.json()


def test_slice_501_without_cura(client, task, monkeypatch):
    monkeypatch.setattr(slicer, "cura_paths", lambda: None)
    r = client.post("/api/print/slice", json={"task_id": "print-test", "piece": "r0c0"})
    assert r.status_code == 501


def test_slice_unknown_piece_400(client, task, monkeypatch):
    monkeypatch.setattr(slicer, "cura_paths", lambda: FAKE_PATHS)
    r = client.post("/api/print/slice", json={"task_id": "print-test", "piece": "r9c9"})
    assert r.status_code == 400 and "r0c0" in r.json()["error"]
    # "model" with two pieces and no city model is ambiguous
    r = client.post("/api/print/slice", json={"task_id": "print-test", "piece": "model"})
    assert r.status_code == 400


def test_slice_job_status_and_gcode(client, task, monkeypatch):
    monkeypatch.setattr(slicer, "cura_paths", lambda: FAKE_PATHS)
    stats = {"print_time_s": 635, "filament_mm": 668.7, "filament_g": 1.99,
             "layer_count": 49, "seconds": 0.1}

    def fake_slice(mesh, out, progress=None, cancel=None, **_):
        progress(50, "Slicing")
        assert len(mesh.faces) == 12
        open(out, "wb").write(SYNTH_GCODE.encode())
        return stats

    monkeypatch.setattr(slicer, "slice_mesh", fake_slice)
    job_id = client.post("/api/print/slice",
                         json={"task_id": "print-test", "piece": "r0c0"}).json()["job_id"]
    for _ in range(100):
        st = client.get(f"/api/print/status/{job_id}").json()
        if st["done"] or st["status"] == "error":
            break
        time.sleep(0.05)
    assert st["status"] == "complete" and st["stats"] == stats and st["progress"] == 100
    r = client.get(f"/api/print/gcode/{job_id}")
    assert r.text == SYNTH_GCODE and r.headers["content-type"].startswith("text/plain")
    assert "attachment" not in r.headers.get("content-disposition", "")
    r = client.get(f"/api/print/gcode/{job_id}?download=1")
    assert 'filename="Breck_Puzzle_r0c0.gcode"' in r.headers["content-disposition"]
    assert client.get(f"/api/print/gcode/{job_id}").status_code == 200   # job kept
    assert client.get("/api/print/status/zzz").status_code == 404


def test_slice_error_reported(client, task, monkeypatch):
    monkeypatch.setattr(slicer, "cura_paths", lambda: FAKE_PATHS)

    def boom(*a, **k):
        raise slicer.SlicerError("too big")

    monkeypatch.setattr(slicer, "slice_mesh", boom)
    job_id = client.post("/api/print/slice",
                         json={"task_id": "print-test", "piece": "r0c0"}).json()["job_id"]
    for _ in range(100):
        st = client.get(f"/api/print/status/{job_id}").json()
        if st["status"] != "running":
            break
        time.sleep(0.05)
    assert st["status"] == "error" and st["error"] == "too big" and st["done"] is False
    assert client.get(f"/api/print/gcode/{job_id}").status_code == 409


def test_open_in_cura_403_off_localhost(task):
    remote = TestClient(app, client=("192.168.1.5", 1234))
    r = remote.post("/api/print/open-in-cura", json={"task_id": "print-test", "piece": "r0c0"})
    assert r.status_code == 403


def test_open_in_cura_errors(client, task, monkeypatch):
    body = {"task_id": "print-test", "piece": "r0c0"}
    monkeypatch.setattr(slicer, "cura_paths", lambda: None)
    assert client.post("/api/print/open-in-cura", json=body).status_code == 501
    monkeypatch.setattr(slicer, "cura_paths", lambda: FAKE_PATHS)
    assert client.post("/api/print/open-in-cura",
                       json={**body, "task_id": "nope"}).status_code == 404
    assert client.post("/api/print/open-in-cura",
                       json={**body, "piece": "zz"}).status_code == 400


def test_open_in_cura_launches_with_popen(client, task, tmp_path, monkeypatch):
    monkeypatch.setattr(slicer, "cura_paths", lambda: FAKE_PATHS)
    monkeypatch.setattr(print_router, "CURA_EXPORT_DIR", tmp_path / "cura")
    calls = []
    monkeypatch.setattr(slicer.subprocess, "Popen", lambda args, **kw: calls.append((args, kw)))
    r = client.post("/api/print/open-in-cura", json={"task_id": "print-test", "piece": "r0c0"})
    assert r.status_code == 200
    path = r.json()["path"]
    assert path.endswith("Breck_Puzzle_r0c0.3mf") and (tmp_path / "cura").is_dir()
    import zipfile
    assert "<triangle" in zipfile.ZipFile(path).read("3D/3dmodel.model").decode()
    (args, kw), = calls
    assert args == ["X/UltiMaker-Cura.exe", path]
    assert "shell" not in kw or kw["shell"] is False


@pytest.mark.skipif(slicer.cura_paths() is None, reason="Cura is not installed")
def test_real_cube_slice(tmp_path):
    out = tmp_path / "cube.gcode"
    steps = []
    stats = slicer.slice_mesh(trimesh.creation.box((20, 20, 20)), out,
                              progress=lambda p, m: steps.append(p))
    assert out.stat().st_size > 10_000
    assert 95 <= stats["layer_count"] <= 105   # 20 mm / 0.2 mm, so the base sits on the bed
    assert 600 < stats["print_time_s"] < 4000
    assert 1 < stats["filament_g"] < 12 and stats["filament_mm"] > 100
    assert steps[-1] == 100 and max(steps[:-1]) < 100


def test_print_profiles_and_unknown_profile():
    from app.server.core.export import slicer
    assert slicer.DEFAULT_PRINT_PROFILE in slicer.PRINT_PROFILES
    lightning = slicer.profile_overrides("map_open")
    assert lightning["infill_pattern"] == "lightning" and lightning["bottom_layers"] == 0
    assert slicer.profile_overrides("standard") == {}
    assert slicer.profile_overrides("") == lightning
    with pytest.raises(ValueError):
        slicer.profile_overrides("nope")


@pytest.mark.skipif(__import__("app.server.core.export.slicer", fromlist=["x"]).cura_paths() is None,
                    reason="Cura not installed")
def test_every_profile_key_is_a_cura_setting():
    from app.server.core.export import slicer
    known = slicer.resolve_profile(slicer.cura_paths()).all_values
    for name, prof in slicer.PRINT_PROFILES.items():
        missing = [k for k in prof["overrides"] if k not in known]
        assert not missing, (name, missing)


def test_profiles_endpoint_and_bad_profile_400(client):
    j = client.get("/api/print/profiles").json()
    assert j["default"] == "map_open" and {p["id"] for p in j["profiles"]} >= {"map_open", "standard"}
    r = client.post("/api/print/slice", json={"task_id": "nope", "piece": "model", "profile": "bad"})
    assert r.status_code in (400, 404)
