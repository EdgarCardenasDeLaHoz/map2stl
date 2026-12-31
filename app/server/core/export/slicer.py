"""
core/export/slicer.py — slice a mesh with CuraEngine and open meshes in the Cura app (F-VIEWMODES Phase C).

Finds an UltiMaker Cura install (``MAP2STL_CURA_DIR`` overrides the default folder) and runs its
``CuraEngine.exe`` on one mesh with the Creality Ender-3 V3 SE profile: Cura's own definition chain,
its default quality (Standard, 0.4 mm nozzle) and generic PLA, with every ``value`` formula
evaluated by ``core/export/cura_settings.py`` (the engine CLI does not evaluate them). Returns the print
time, filament and layer count. Decisions: docs/decisions/mesh-pipeline.md (2026-12-05). The
gcode's own ``;TIME:`` header is a placeholder; the time comes from the engine's "Print time (s)".

- ``cura_paths``      the install's engine, app and definition paths, or None
- ``resolve_profile`` the resolved printer profile (cached) -> ``cura_settings.Resolved``
- ``slice_mesh``      mesh -> gcode file + stats (blocking: run it in a job thread)
- ``engine_command``  the CuraEngine argument list for a resolved profile
- ``probe_before_printing``  rewrites the start gcode's ``M420 S1`` into ``G29`` + ``M420 S1``
- ``parse_engine_log`` / ``parse_gcode_header``  the stats parsers
- ``launch_cura``     start the Cura app on a file (detached, no wait)
"""

from __future__ import annotations

import logging
import math
import os
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

from app.server import settings as _settings
from geo2stl.errors import UnavailableError

#: Ender-3 V3 SE build volume (X, Y, Z in mm); the real value is read from the definition.
BED_MM = (220.0, 220.0, 250.0)
PLA_G_PER_CM3 = 1.24
FILAMENT_DIAMETER_MM = 1.75
#: The printer (M115 on COM8: "Ender-3 V3 SE", Marlin, 2026-12-05) and the Cura profile files.
PRINTER_DEF = "creality_ender3v3se"
EXTRUDER_DEF = "creality_base_extruder_0"
QUALITY_FILES = ("base_global_standard.inst.cfg", "base_0.4_PLA_standard.inst.cfg")
MATERIAL_FILE = "generic_pla_175.xml.fdm_material"
#: The V3 SE start gcode follows G28 with "M420 S1" (use the stored bed mesh, ~1.7 mm tilt on this
#: machine). True makes the gcode probe the bed first; see ``probe_before_printing``.
LEVEL_EVERY_PRINT = True
#: Sent even when equal to the definition default: CuraEngine 5.12.1 does not find these in the
#: definitions and exits ("Trying to retrieve setting with no value given") once support is on.
ALWAYS_SEND = ("support_z_seam_away_from_model",)

#: Print profiles offered by the Print view: overrides on top of the resolved V3 SE profile.
#: "map_open" is the lightning test of 2026-12-05 (variant B, decisions/mesh-pipeline.md): open
#: back (no bottom layers), lightning infill that only holds up the top surface, no support,
#: 0.3 mm adaptive layers. Against the user's Cura 4.8 "Maps_fast" it printed 40-60% faster
#: (Philadelphia 1_4: 4.2 h / 22.0 m vs 9.7 h / 27.8 m; WestAmerica 1_4: 4.7 h / 27.9 m vs
#: 10.9 h / 41.2 m; Breckenridge r1c2: 8.3 h / 39.4 m vs ~20 h on Standard).
PRINT_PROFILES: dict[str, dict] = {
    "map_open": {
        "label": "Map: fast, open back",
        "note": "Lightning infill, no bottom, 0.3 mm adaptive layers",
        "overrides": {
            "infill_pattern": "lightning", "infill_sparse_density": 12,
            "lightning_infill_support_angle": 45,
            "bottom_layers": 0, "bottom_thickness": 0, "top_layers": 3,
            "support_enable": False,
            "adaptive_layer_height_enabled": True, "layer_height": 0.3, "layer_height_0": 0.2,
            "speed_wall_0": 50, "speed_print_layer_0": 20,
            "adhesion_type": "brim", "brim_line_count": 4,
            "material_print_temperature": 220, "material_bed_temperature": 60,
        },
    },
    "standard": {
        "label": "Standard (Cura)",
        "note": "Cura's own V3 SE profile: 0.2 mm, 20% infill, solid bottom",
        "overrides": {},
    },
}
DEFAULT_PRINT_PROFILE = "map_open"


def profile_overrides(name: str | None) -> dict:
    """The settings overrides of print profile *name* (default ``DEFAULT_PRINT_PROFILE``)."""
    key = name or DEFAULT_PRINT_PROFILE
    if key not in PRINT_PROFILES:
        raise ValueError(f"Unknown print profile {key!r} (have: {', '.join(PRINT_PROFILES)})")
    return dict(PRINT_PROFILES[key]["overrides"])
#: Applied under every caller's overrides. Cura's V3 SE definition keeps the generic 500 mm/s^2;
#: the printer's firmware runs 2500 (M201/M204, Phoenix ``docs/printer.md``), so print-time
#: estimates use the machine's value (user choice 2026-12-05).
MACHINE_OVERRIDES = {"machine_acceleration": 2500}

#: CuraEngine's ``Progress: <stage> accomplished`` lines -> percent done.
_STAGES = {"slice": 10, "layerparts": 25, "inset+skin": 55, "support": 70,
           "export": 85, "process": 95}

_log = logging.getLogger(__name__)
ProgressCb = Callable[[int, str], None]


class SlicerError(RuntimeError, UnavailableError):
    """The slice could not run or failed (message is shown to the user)."""

    http_status = 503


def _candidate_dirs() -> list[Path]:
    env = _settings.current().cura_dir
    if env:
        return [Path(env)]
    found: list[Path] = []
    for root in (os.environ.get("ProgramFiles"), "C:/Program Files"):
        if root and Path(root).is_dir():
            found += sorted(Path(root).glob("UltiMaker Cura*"), reverse=True)
    return found


def cura_paths() -> dict | None:
    """``{dir, engine, app, resources, definition, search_path}`` of the Cura install, or None.

    ``app`` is None when only the engine exists; ``definition`` is the Ender-3 V3 SE file.
    """
    for d in _candidate_dirs():
        engine = d / "CuraEngine.exe"
        if not engine.is_file():
            continue
        res = d / "share" / "cura" / "resources"
        app = d / "UltiMaker-Cura.exe"
        return {
            "dir": str(d), "engine": str(engine),
            "app": str(app) if app.is_file() else None, "resources": str(res),
            "definition": str(res / "definitions" / f"{PRINTER_DEF}.def.json"),
            "search_path": os.pathsep.join([str(res / "definitions"), str(res / "extruders")]),
        }
    return None


def probe_before_printing(text: str, marker: str = "M420 S1") -> str:
    """Turn the start gcode's "use the saved mesh" into "probe the bed now" (G29 then M420 S1).

    Marlin's G28 clears levelling; a print from the printer's SD menu probes first, a streamed or
    copied file reusing a stale mesh lays the first layer against the bed's tilt. Idempotent, and a
    no-op when the marker is absent or a G29 is already there.
    """
    if marker not in text or "G29" in text:
        return text
    return text.replace(marker, "G29 ; probe the bed now rather than trusting the saved mesh\n"
                        "M420 S1 ; and use what was just measured", 1)


_PROFILE_CACHE: dict = {}


def resolve_profile(paths: dict, overrides: dict | None = None):
    """The resolved Ender-3 V3 SE / Standard / generic PLA profile (``cura_settings.Resolved``),
    with ``MACHINE_OVERRIDES`` then *overrides* (``{key: value}``, e.g. ``layer_height``) applied;
    cached per override set."""
    from app.server.core.export import cura_settings as cs  # lazy: startup app.server.core.export
    res = Path(paths["resources"])
    overrides = {**MACHINE_OVERRIDES, **(overrides or {})}
    cache_key = (paths["resources"], tuple(sorted((overrides or {}).items())))
    if cache_key not in _PROFILE_CACHE:
        q = res / "quality" / "creality" / "base"
        _PROFILE_CACHE[cache_key] = cs.resolve_settings(
            res / "definitions" / f"{PRINTER_DEF}.def.json",
            res / "extruders" / f"{EXTRUDER_DEF}.def.json",
            [q / f for f in QUALITY_FILES], res / "materials" / MATERIAL_FILE,
            overrides, search_dirs=[res / "definitions", res / "extruders"])
    return _PROFILE_CACHE[cache_key]


def _flat_defs(paths: dict) -> Path:
    """Folder holding the definition chain flat: the engine searches ONE folder, and the machine
    def (definitions/) names an extruder def that lives in extruders/."""
    res = Path(paths["resources"])
    out = Path(tempfile.gettempdir()) / "map2stl_cura_defs"
    out.mkdir(exist_ok=True)
    for sub in ("definitions", "extruders"):
        for name in ("fdmprinter", "fdmextruder", "creality_base", PRINTER_DEF, EXTRUDER_DEF):
            src = res / sub / f"{name}.def.json"
            dst = out / src.name
            if src.is_file() and (not dst.is_file() or dst.stat().st_size != src.stat().st_size):
                shutil.copy2(src, dst)
    return out


def parse_engine_log(text: str) -> dict:
    """``{print_time_s, filament_mm3, filament_m}`` from CuraEngine's output (None when absent)."""
    import re
    out: dict = {"print_time_s": None, "filament_mm3": None, "filament_m": None}
    m = re.search(r"Print time \(s\):\s*(\d+)", text)
    if m:
        out["print_time_s"] = int(m.group(1))
    m = re.search(r"Filament \(mm\^3\):\s*([\d.]+)", text)
    if m:
        out["filament_mm3"] = float(m.group(1))
    m = re.search(r"^;Filament used:\s*([\d.]+)m", text, re.M)
    if m:
        out["filament_m"] = float(m.group(1))
    return out


def parse_gcode_header(text: str) -> dict:
    """``{layer_count, filament_m}`` from gcode text: ``;LAYER_COUNT:`` (else the number of
    ``;LAYER:`` lines) and ``;Filament used:`` (CuraEngine leaves 0 there; it prints the real
    value to its log). ``;TIME:`` is a placeholder and is ignored."""
    import re
    m = re.search(r"^;LAYER_COUNT:(\d+)", text, re.M)
    layers = int(m.group(1)) if m else len(re.findall(r"^;LAYER:", text, re.M))
    m = re.search(r"^;Filament used:\s*([\d.]+)m", text, re.M)
    return {"layer_count": layers, "filament_m": float(m.group(1)) if m else None}


def _combine(meshes):
    """One trimesh from a mesh, a dict of meshes or a list of meshes."""
    import trimesh
    if isinstance(meshes, dict):
        meshes = list(meshes.values())
    if not isinstance(meshes, (list, tuple)):
        meshes = [meshes]
    meshes = [m for m in meshes if len(m.faces)]
    if not meshes:
        raise SlicerError("The model has no triangles to slice")
    return meshes[0].copy() if len(meshes) == 1 else trimesh.util.concatenate(meshes)


def fit_to_bed(mesh, bed=BED_MM):
    """Copy of *mesh* centred in XY on the origin with its base at z=0; raises SlicerError when
    it does not fit the printer bed. CuraEngine puts the origin at the bed centre."""
    m = mesh.copy()
    lo, hi = m.bounds
    size = hi - lo
    if any(s > b + 1e-6 for s, b in zip(size, bed, strict=True)):
        raise SlicerError(
            f"The model is {size[0]:.0f} x {size[1]:.0f} x {size[2]:.0f} mm, larger than the "
            f"{bed[0]:.0f} x {bed[1]:.0f} x {bed[2]:.0f} mm bed. Slice a smaller piece.")
    m.apply_translation([-(lo[0] + hi[0]) / 2, -(lo[1] + hi[1]) / 2, -lo[2]])
    return m


def profile_args(profile, level_every_print: bool = True) -> tuple[list[str], list[str], int]:
    """``(global -s args, extruder -s args, settings passed)`` for a resolved profile.

    Only values that differ from the plain ``default_value`` the engine already loads from the
    definitions (plus ``ALWAYS_SEND``) are sent: that is every formula result and override, and it keeps the command line
    under Windows' 32k limit (the full list is ~50k). Per-extruder settings go to both scopes (the
    engine reads mesh-group keys such as layer height from the global one), the rest to global.
    Start/end gcode have their ``{setting}`` tokens expanded here, as Cura's front end does.
    """
    from app.server.core.export import cura_settings as cs  # lazy: startup app.server.core.export
    values = profile.all_values
    for key in ("machine_start_gcode", "machine_end_gcode"):
        if key in values:
            values[key] = cs.fill_placeholders(values[key], values)
    if level_every_print and "machine_start_gcode" in values:
        values["machine_start_gcode"] = probe_before_printing(values["machine_start_gcode"])
    changed = {k: v for k, v in values.items()
               if v != profile.defaults.get(k) or k in ALWAYS_SEND}
    glob, ext = [], []
    for k, v in changed.items():
        arg = ("-s", f"{k}={cs.to_engine_value(v)}")
        glob += arg
        if k in profile.extruder_values:
            ext += arg
    return glob, ext, len(changed)


def engine_command(paths: dict, stl: str, gcode: str, overrides: dict | None = None,
                   profile=None, defs_dir: str | None = None) -> list[str]:
    """The CuraEngine argument list (an argv list: gcode with newlines needs no shell quoting)."""
    profile = profile or resolve_profile(paths, overrides)
    defs = defs_dir or str(_flat_defs(paths))
    glob, ext, _ = profile_args(profile, LEVEL_EVERY_PRINT)
    return [paths["engine"], "slice", "-p", "-j", str(Path(defs) / f"{PRINTER_DEF}.def.json"),
            *glob, "-e0", *ext, "-l", stl, "-o", gcode]


def slice_mesh(mesh_or_meshes, out_gcode, progress: ProgressCb | None = None,
               settings_overrides: dict | None = None,
               cancel: threading.Event | None = None) -> dict:
    """Slice a mesh (or dict/list of meshes, merged) to ``out_gcode``.

    Returns ``{print_time_s, filament_mm, filament_g, layer_count, seconds}``. Blocking: run it
    in a job thread. Raises ``SlicerError`` when Cura is absent, the model exceeds the bed, the
    engine fails, or *cancel* is set.
    """
    paths = cura_paths()
    if paths is None:
        raise SlicerError("Cura is not installed (set MAP2STL_CURA_DIR)")
    t0 = time.time()
    say = progress or (lambda pct, msg: None)
    say(2, "Preparing mesh")
    profile = resolve_profile(paths, settings_overrides)
    av = profile.all_values
    bed = (av["machine_width"], av["machine_depth"], av["machine_height"])
    mesh = fit_to_bed(_combine(mesh_or_meshes), bed)
    with tempfile.TemporaryDirectory(prefix="map2stl_slice_") as tmp:
        stl = str(Path(tmp) / "model.stl")
        mesh.export(stl)
        defs = _flat_defs(paths)
        cmd = engine_command(paths, stl, str(out_gcode), profile=profile, defs_dir=str(defs))
        _log.info("CuraEngine: %d settings passed (%d formulas, %d failed)",
                 profile_args(profile, LEVEL_EVERY_PRINT)[2], profile.formulas, len(profile.failed))
        env = {**os.environ, "CURA_ENGINE_SEARCH_PATH": str(defs)}
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        say(5, "Slicing")
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors="replace", env=env, creationflags=flags)
        lines: list[str] = []
        for line in proc.stdout:
            lines.append(line)
            if "Progress:" in line and "accomplished" in line:
                stage = line.split("Progress:", 1)[1].split("accomplished")[0].strip()
                if stage in _STAGES:
                    say(_STAGES[stage], f"Slicing: {stage}")
            if cancel is not None and cancel.is_set():
                proc.kill()
                break
        proc.wait()
    log = "".join(lines)
    if cancel is not None and cancel.is_set():
        raise SlicerError("Cancelled")
    if proc.returncode != 0 or not Path(out_gcode).is_file():
        tail = " | ".join(ln.strip() for ln in lines[-5:] if ln.strip())[:300]
        raise SlicerError(f"CuraEngine failed (exit {proc.returncode}): {tail}")
    eng = parse_engine_log(log)
    head = parse_gcode_header(Path(out_gcode).read_text(errors="replace"))
    area = math.pi * (FILAMENT_DIAMETER_MM / 2) ** 2
    mm3 = eng["filament_mm3"]
    fil_m = eng["filament_m"] if eng["filament_m"] is not None else head["filament_m"]
    if mm3 is None and fil_m:
        mm3 = fil_m * 1000 * area
    filament_mm = (fil_m * 1000) if fil_m else (mm3 / area if mm3 else 0.0)
    if eng["print_time_s"] is None:
        raise SlicerError("CuraEngine reported no print time")
    say(100, "Done")
    return {"print_time_s": eng["print_time_s"], "filament_mm": round(filament_mm, 1),
            "filament_g": round((mm3 or 0.0) * PLA_G_PER_CM3 / 1000, 2),
            "layer_count": head["layer_count"], "seconds": round(time.time() - t0, 2)}


def launch_cura(file_path: str) -> None:
    """Start the Cura app on *file_path* (detached, no shell, no wait). SlicerError if absent."""
    paths = cura_paths()
    if paths is None or not paths["app"]:
        raise SlicerError("Cura is not installed (set MAP2STL_CURA_DIR)")
    flags = (getattr(subprocess, "DETACHED_PROCESS", 0)
             | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    subprocess.Popen([paths["app"], str(file_path)], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     close_fds=True, creationflags=flags)
