"""Printed-model flag: file-name matching, 3MF dimensions, and GET /api/regions/printed."""

import time
import zipfile

import pytest

from app.server.core.storage import printed_models as pm


@pytest.mark.parametrize("stem,region,ok", [
    ("Whisler", "Whisler", True),
    ("Whisler_RTP", "Whisler", True),
    ("ParkCity2", "ParkCity", True),
    ("Grand Canyon Final", "Grand Canyon", True),
    ("TahEmbossFinal", "Tah", True),
    ("TahEmboss", "Tah", True),
    ("Nepal_Embossed", "Nepal", True),
    ("GreeceCut", "Greece", True),
    ("HawaiiBase", "Hawaii", True),
    ("Lake George Turned-uncut", "Lake George", True),
    ("Lake George Turned_Split2", "Lake George", True),
    ("Delaware Water Gap Turned", "Delaware Water Gap", True),
    ("killington", "Killington", True),
    ("SnowbirdAlta", "Snowbird", False),
    ("Killington Small", "Killington", False),
    ("Zion National Park_Angels_Landing", "Zion", False),
    ("Yosemite", "Yosemite Valley", False),
])
def test_match_name(stem, region, ok):
    assert (pm.match_name(stem, region) is not None) is ok


def test_match_files_longest_region_wins_and_primary():
    files = [{"name": n, "kind": "3mf", "mtime": m, "size_mm": None} for n, m in
             [("Snowbird.3mf", 1), ("Snowbird_RTP.3mf", 9), ("SnowbirdAlta.3mf", 2),
              ("Stray.3mf", 3), ("Okemo_RTP.3mf", 5), ("Okemo2.3mf", 4)]]
    regions, unmatched = pm.match_files(files, ["Snowbird", "SnowbirdAlta", "Okemo"])
    assert regions["Snowbird"]["primary"] == "Snowbird.3mf"
    assert [f["name"] for f in regions["SnowbirdAlta"]["files"]] == ["SnowbirdAlta.3mf"]
    assert regions["Okemo"]["primary"] == "Okemo2.3mf"   # no exact name: newest non-RTP file
    assert unmatched == ["Stray.3mf"]


MODEL = """<?xml version="1.0"?>
<model unit="{unit}" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
 <resources>
  <object id="1" type="model"><mesh>
   <vertices>
    <vertex x="0" y="0" z="0"/><vertex x="10" y="0" z="0"/>
    <vertex x="10" y="5" z="0"/><vertex x="0" y="5" z="2"/>
   </vertices>
   <triangles><triangle v1="0" v2="1" v3="2"/><triangle v1="0" v2="2" v3="3"/></triangles>
  </mesh></object>
 </resources>
 <build><item objectid="1" transform="{t}"/></build>
</model>"""


def _make_3mf(path, unit="millimeter", t="2 0 0 0 3 0 0 0 4 100 200 0"):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("3D/3dmodel.model", MODEL.format(unit=unit, t=t))


def test_3mf_size_applies_transform(tmp_path):
    f = tmp_path / "a.3mf"
    _make_3mf(f)
    assert pm.read_3mf_size(f) == [20.0, 15.0, 8.0]


def test_3mf_size_unit(tmp_path):
    f = tmp_path / "a.3mf"
    _make_3mf(f, unit="centimeter", t="1 0 0 0 1 0 0 0 1 0 0 0")
    assert pm.read_3mf_size(f) == [100.0, 50.0, 20.0]


def test_3mf_fast_and_xml_readers_agree(tmp_path):
    f = tmp_path / "a.3mf"
    _make_3mf(f)
    with zipfile.ZipFile(f) as z:
        data = z.read("3D/3dmodel.model")
    assert pm._read_3mf_size_fast(data) == pm._read_3mf_size_xml(f) == [20.0, 15.0, 8.0]


def test_3mf_other_vertex_layout_falls_back_to_xml(tmp_path):
    f = tmp_path / "a.3mf"
    with zipfile.ZipFile(f, "w") as z:   # attributes out of x, y, z order
        z.writestr("3D/3dmodel.model", MODEL.format(unit="millimeter", t="1 0 0 0 1 0 0 0 1 0 0 0")
                   .replace('x="10" y="5" z="0"', 'z="0" y="5" x="10"'))
    with zipfile.ZipFile(f) as z:
        data = z.read("3D/3dmodel.model")
    with pytest.raises(ValueError):
        pm._read_3mf_size_fast(data)
    assert pm.read_3mf_size(f) == [10.0, 5.0, 2.0]


def test_3mf_bad_zip(tmp_path):
    f = tmp_path / "a.3mf"
    f.write_bytes(b"nope")
    assert pm.read_3mf_size(f) is None


def test_stl_size(tmp_path):
    f = tmp_path / "a.stl"
    f.write_text("solid x\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 3 0 0\n"
                 "vertex 0 4 5\nendloop\nendfacet\nendsolid x\n")
    assert pm.read_stl_size(f) == [3.0, 4.0, 5.0]


@pytest.fixture()
def printed_dir(tmp_path, monkeypatch):
    d = tmp_path / "printed"
    d.mkdir()
    _make_3mf(d / "TestRegion.3mf")
    _make_3mf(d / "TestRegion_RTP.3mf")
    _make_3mf(d / "Nothing Here.3mf")
    (d / "TestRegion.gcode").write_text("G1")
    (d / "notes.txt").write_text("x")
    monkeypatch.setenv("MAP2STL_PRINTED_DIRS", str(d))
    monkeypatch.setenv("MAP2STL_GCODE_DIRS", str(tmp_path / "no-gcode"))
    pm._cache.clear()
    pm._state.update(status="idle", files=[], sig=None)
    return d


def test_route_matched_and_unmatched(client, printed_dir):
    client.post("/api/regions", json={"name": "TestRegion", "north": 46.1, "south": 45.9,
                                      "east": 8.1, "west": 7.9})
    for _ in range(100):
        body = client.get("/api/regions/printed").json()
        if body["status"] == "done":
            break
        time.sleep(0.05)
    assert body["status"] == "done"
    reg = body["regions"]["TestRegion"]
    assert reg["primary"] == "TestRegion.3mf"
    assert {f["name"] for f in reg["files"]} == {"TestRegion.3mf", "TestRegion_RTP.3mf",
                                                  "TestRegion.gcode"}
    primary = next(f for f in reg["files"] if f["name"] == reg["primary"])
    assert primary["size_mm"] == [20.0, 15.0, 8.0] and primary["kind"] == "3mf"
    assert body["unmatched"] == ["Nothing Here.3mf"]


def test_gcode_tile_folders_count_as_printed(tmp_path, monkeypatch):
    maps = tmp_path / "Map_files"
    (maps / "GrandCanyon").mkdir(parents=True)
    (maps / "GrandCanyon" / "CE3_GrandCanyon_1_1.gcode").write_text(";G")
    (maps / "GrandCanyon" / "CE3_GrandCanyon_1_2.gcode").write_text(";G")
    (maps / "NorthNJ" / "deep").mkdir(parents=True)
    (maps / "NorthNJ" / "deep" / "CE3_NorthNJ_1_1.gcode").write_text(";G")
    (maps / "alps").mkdir()
    (maps / "alps" / "alps.stl").write_text("solid x\nendsolid x\n")
    monkeypatch.setenv("MAP2STL_GCODE_DIRS", str(maps))
    monkeypatch.setenv("MAP2STL_PRINTED_DIRS", str(tmp_path / "none"))
    groups = pm._gcode_groups()
    assert sorted(g["match"] for g in groups) == ["Grand Canyon".replace(" ", "") , "North Jersey"] or \
        sorted(g["match"] for g in groups) == ["GrandCanyon", "North Jersey"]
    regions, unmatched = pm.match_files(groups, ["Grand Canyon", "North Jersey", "Alps"])
    assert set(regions) == {"Grand Canyon", "North Jersey"}
    assert regions["Grand Canyon"]["files"][0]["tiles"] == 2
    assert "match" not in regions["Grand Canyon"]["files"][0]
    assert unmatched == []


def test_primary_prefers_file_with_dimensions():
    files = [{"name": "Map_files/Hawaii (9 G-code tiles)", "kind": "gcode", "mtime": 9,
              "size_mm": None, "match": "Hawaii"},
             {"name": "Hawaii.3mf", "kind": "3mf", "mtime": 1, "size_mm": [1, 2, 3]}]
    regions, _ = pm.match_files(files, ["Hawaii"])
    assert regions["Hawaii"]["primary"] == "Hawaii.3mf"


def test_folder_models_pick_whole_named_models(tmp_path):
    named = tmp_path / "Africa"
    named.mkdir()
    for n in ("Africa.3mf", "Africa.stl", "Africa_cut.3mf", "Other.stl", "CE3_Africa_1_1.gcode"):
        (named / n).write_bytes(b"x")
    assert [p.name for p, *_ in pm._folder_models(named)] == ["Africa.3mf"]
    other = tmp_path / "carbe"
    other.mkdir()
    for n in ("Ocean.stl", "Ocean_flat.3mf", "Ocean_flat.stl", "Ocean_cut.3mf"):
        (other / n).write_bytes(b"x")
    assert sorted(p.name for p, *_ in pm._folder_models(other)) == ["Ocean.stl", "Ocean_flat.3mf"]


def test_listing_tags_folder_models_with_folder_match(tmp_path, monkeypatch):
    maps = tmp_path / "Map_files"
    (maps / "carbe").mkdir(parents=True)
    (maps / "carbe" / "CE3_Ocean_1_1.gcode").write_text(";G")
    (maps / "carbe" / "Ocean.stl").write_bytes(b"x")
    (maps / "nogcode").mkdir()
    (maps / "nogcode" / "nogcode.stl").write_bytes(b"x")
    monkeypatch.setenv("MAP2STL_GCODE_DIRS", str(maps))
    monkeypatch.setenv("MAP2STL_PRINTED_DIRS", str(tmp_path / "none"))
    listing = pm._listing()
    assert [(p.name, m) for p, _, _, m in listing] == [("Ocean.stl", "Caribbean")]
