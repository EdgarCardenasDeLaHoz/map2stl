"""app/server/core/export/cura_settings.py: definition chain, formulas, quality/material layers."""

import json

import pytest

from app.server.core.export import cura_settings as cs
from app.server.core.export import slicer


def _write(tmp_path):
    base = {"name": "base", "version": 2, "metadata": {}, "settings": {"cat": {
        "type": "category", "children": {
            "layer_height": {"type": "float", "default_value": 0.1, "settable_per_extruder": False},
            "line_width": {"type": "float", "default_value": 0.4, "value": "machine_nozzle_size"},
            "wall_thickness": {"type": "float", "default_value": 1, "value": "line_width * 2",
                               "children": {"wall_count": {
                                   "type": "int", "default_value": 2,
                                   "value": "math.ceil(round(wall_thickness / line_width, 4))"}}},
            "top_layers": {"type": "int", "default_value": 8,
                           "value": "math.ceil(1.0 / resolveOrValue('layer_height'))"},
            "ev": {"type": "float", "default_value": 0,
                   "value": "extruderValue(0, 'line_width') + max(extruderValues('line_width'))"},
            "mode": {"type": "enum", "default_value": "a",
                     "value": "'b' if layer_height > 0.15 else 'a'"},
            "cyc_a": {"type": "float", "default_value": 1, "value": "cyc_b + 1"},
            "cyc_b": {"type": "float", "default_value": 2, "value": "cyc_a + 1"},
            "bad": {"type": "float", "default_value": 7, "value": "no_such_setting * 2"},
            "temp_default": {"type": "float", "default_value": 210},
            "temp": {"type": "float", "default_value": 210, "value": "temp_default"},
        }}}}
    mid = {"name": "mid", "inherits": "base", "overrides": {"layer_height": {"default_value": 0.2}}}
    top = {"name": "top", "inherits": "mid", "overrides": {
        "line_width": {"value": "0.45"}, "temp_default": {"default_value": 200}}}
    ext = {"name": "ext", "inherits": "fdmext", "overrides": {
        "machine_nozzle_size": {"default_value": 0.5}}}
    fdmext = {"name": "fdmext", "settings": {"c": {"type": "category", "children": {
        "machine_nozzle_size": {"type": "float", "default_value": 0.4}}}}}
    for n, d in (("base", base), ("mid", mid), ("top", top), ("ext", ext), ("fdmext", fdmext)):
        (tmp_path / f"{n}.def.json").write_text(json.dumps(d))
    return tmp_path / "top.def.json", tmp_path / "ext.def.json"


def test_inheritance_overrides_and_formulas(tmp_path):
    m, e = _write(tmp_path)
    r = cs.resolve_settings(m, e)
    v = r.all_values
    assert v["layer_height"] == 0.2                      # mid overrides base default
    assert v["line_width"] == 0.45                       # top's value replaces the formula
    assert v["wall_thickness"] == pytest.approx(0.9)     # dependency order: line_width first
    assert v["wall_count"] == 2 and v["top_layers"] == 5
    assert v["ev"] == pytest.approx(0.9)                 # extruderValue + extruderValues
    assert v["machine_nozzle_size"] == 0.5               # extruder def default
    assert v["mode"] == "b"                              # str / enum comparison
    assert v["temp"] == 200
    assert "layer_height" in r.global_values and "line_width" in r.extruder_values


def test_cycle_and_failing_formula_keep_default(tmp_path):
    m, e = _write(tmp_path)
    r = cs.resolve_settings(m, e)
    failed = dict(r.failed)
    assert "bad" in failed and "NameError" in failed["bad"]
    assert any(k.startswith("cyc_") and "cycle" in why for k, why in failed.items())
    assert r.all_values["bad"] == 7                      # default kept


def test_overrides_quality_and_material_layers(tmp_path):
    m, e = _write(tmp_path)
    q = tmp_path / "q.inst.cfg"
    q.write_text("[general]\nname = q\n\n[values]\nlayer_height = 0.12\n"
                 "line_width = =machine_nozzle_size + 0.1\n")
    r = cs.resolve_settings(m, e, q, material={"temp_default": "190"})
    assert r.all_values["temp"] == 190                   # material layer reaches dependants
    assert r.all_values["layer_height"] == 0.12 and r.all_values["top_layers"] == 9
    assert r.all_values["line_width"] == pytest.approx(0.6)   # quality formula
    r2 = cs.resolve_settings(m, e, q, overrides={"layer_height": 0.3})   # caller beats quality
    assert r2.all_values["layer_height"] == 0.3 and r2.all_values["mode"] == "b"


def test_engine_values_and_placeholders():
    assert cs.to_engine_value(True) == "True" and cs.to_engine_value(4.0) == "4"
    assert cs.to_engine_value(0.2) == "0.2" and cs.to_engine_value([[1, 2]]) == "[[1, 2]]"
    assert cs.fill_placeholders("M109 S{t} {x}", {"t": 200.0}) == "M109 S200 {x}"


@pytest.mark.skipif(slicer.cura_paths() is None, reason="Cura not installed")
def test_real_ender3_v3se_values():
    r = slicer.resolve_profile(slicer.cura_paths())
    v = r.all_values
    assert v["machine_width"] == 220 and v["layer_height"] == 0.2
    assert v["speed_print"] == 180 and v["speed_wall_0"] == 90      # formulas followed speed_print
    assert v["infill_pattern"] == "cubic" and v["adhesion_type"] == "skirt"
    assert v["material_print_temperature"] == 200 and v["material_bed_temperature"] == 60
    assert r.formulas > 300 and len(v) > 700 and r.failed == []


@pytest.mark.skipif(slicer.cura_paths() is None, reason="Cura not installed")
def test_machine_acceleration_defaults_to_firmware_value_and_caller_wins():
    paths = slicer.cura_paths()
    assert slicer.resolve_profile(paths).global_values["machine_acceleration"] == 2500
    lowered = slicer.resolve_profile(paths, {"machine_acceleration": 500})
    assert lowered.global_values["machine_acceleration"] == 500


@pytest.mark.skipif(slicer.cura_paths() is None, reason="Cura not installed")
def test_support_seam_key_is_always_sent():
    """CuraEngine 5.12.1 exits when support is on and this key is left to the definitions."""
    glob, ext, _ = slicer.profile_args(slicer.resolve_profile(slicer.cura_paths()))
    assert any(a.startswith("support_z_seam_away_from_model=") for a in ext)
