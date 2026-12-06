"""
core/slicer.py — slice a mesh with CuraEngine and open meshes in the Cura app (F-VIEWMODES Phase C).

Finds an UltiMaker Cura install (``MAP2STL_CURA_DIR`` overrides the default folder), runs its
``CuraEngine.exe`` on one mesh with the Ender-3 Pro definition and the explicit settings of
``PRINT_SETTINGS``, and returns the print time, filament and layer count. The CuraEngine CLI does
not evaluate Cura's setting formulas, so every derived value is passed by hand (decision:
docs/decisions/mesh-pipeline.md, 2026-12-05). The gcode's own ``;TIME:`` header is a placeholder;
the time comes from the engine's "Print time (s)" log line.

- ``cura_paths``      the install's engine, app and definition paths, or None
- ``slice_mesh``      mesh -> gcode file + stats (blocking: run it in a job thread)
- ``parse_engine_log`` / ``parse_gcode_header``  the stats parsers
- ``launch_cura``     start the Cura app on a file (detached, no wait)
"""

from __future__ import annotations

import math
import os
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

#: Ender-3 Pro build volume (X, Y, Z in mm).
BED_MM = (220.0, 220.0, 250.0)
PLA_G_PER_CM3 = 1.24
FILAMENT_DIAMETER_MM = 1.75
MACHINE_DEFINITION = "creality_ender3pro"

#: Ender-3 Pro, 0.4 mm nozzle, 0.2 mm layers, 15% cubic infill, two 0.45 mm walls, PLA.
#: infill_line_distance = line width * 100 / density * 3 (the cubic factor); top/bottom layers and
#: speeds are the values Cura's formulas give for the Standard profile.
PRINT_SETTINGS: dict[str, str] = {
    "layer_height": "0.2", "layer_height_0": "0.2",
    "line_width": "0.45", "wall_line_width": "0.45", "wall_line_width_0": "0.45",
    "wall_line_width_x": "0.45", "skin_line_width": "0.45", "infill_line_width": "0.45",
    "wall_line_count": "2",
    "infill_sparse_density": "15", "infill_pattern": "cubic", "infill_line_distance": "9",
    "top_layers": "4", "bottom_layers": "4", "initial_bottom_layers": "4",
    "roofing_layer_count": "0", "flooring_layer_count": "0",
    "speed_print": "50", "speed_infill": "50", "speed_wall": "25", "speed_wall_0": "25",
    "speed_wall_x": "50", "speed_topbottom": "25", "speed_print_layer_0": "20",
    "adhesion_type": "skirt",
    "machine_nozzle_size": "0.4", "material_diameter": str(FILAMENT_DIAMETER_MM),
}

#: CuraEngine's ``Progress: <stage> accomplished`` lines -> percent done.
_STAGES = {"slice": 10, "layerparts": 25, "inset+skin": 55, "support": 70,
           "export": 85, "process": 95}

ProgressCb = Callable[[int, str], None]


class SlicerError(RuntimeError):
    """The slice could not run or failed (message is shown to the user)."""


def _candidate_dirs() -> list[Path]:
    env = os.environ.get("MAP2STL_CURA_DIR")
    if env:
        return [Path(env)]
    found: list[Path] = []
    for root in (os.environ.get("ProgramFiles"), "C:/Program Files"):
        if root and Path(root).is_dir():
            found += sorted(Path(root).glob("UltiMaker Cura*"), reverse=True)
    return found


def cura_paths() -> dict | None:
    """``{dir, engine, app, definition, search_path}`` of the Cura install, or None.

    ``app`` is None when only the engine exists; ``definition`` is the Ender-3 Pro file.
    """
    for d in _candidate_dirs():
        engine = d / "CuraEngine.exe"
        if not engine.is_file():
            continue
        res = d / "share" / "cura" / "resources"
        app = d / "UltiMaker-Cura.exe"
        return {
            "dir": str(d), "engine": str(engine),
            "app": str(app) if app.is_file() else None,
            "definition": str(res / "definitions" / f"{MACHINE_DEFINITION}.def.json"),
            "search_path": os.pathsep.join([str(res / "definitions"), str(res / "extruders")]),
        }
    return None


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


def fit_to_bed(mesh):
    """Copy of *mesh* centred in XY on the origin with its base at z=0; raises SlicerError when
    it does not fit the Ender-3 Pro bed. CuraEngine puts the origin at the bed centre."""
    m = mesh.copy()
    lo, hi = m.bounds
    size = hi - lo
    if any(s > b + 1e-6 for s, b in zip(size, BED_MM, strict=True)):
        raise SlicerError(
            f"The model is {size[0]:.0f} x {size[1]:.0f} x {size[2]:.0f} mm, larger than the "
            f"{BED_MM[0]:.0f} x {BED_MM[1]:.0f} x {BED_MM[2]:.0f} mm bed. Slice a smaller piece.")
    m.apply_translation([-(lo[0] + hi[0]) / 2, -(lo[1] + hi[1]) / 2, -lo[2]])
    return m


def engine_command(paths: dict, stl: str, gcode: str, overrides: dict | None = None) -> list[str]:
    """The CuraEngine argument list (settings go to the machine and to extruder 0)."""
    settings = {**PRINT_SETTINGS, **(overrides or {})}
    flat = [a for k, v in settings.items() for a in ("-s", f"{k}={v}")]
    return [paths["engine"], "slice", "-p", "-j", paths["definition"], *flat,
            "-e0", *flat, "-l", stl, "-o", gcode]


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
    mesh = fit_to_bed(_combine(mesh_or_meshes))
    with tempfile.TemporaryDirectory(prefix="map2stl_slice_") as tmp:
        stl = str(Path(tmp) / "model.stl")
        mesh.export(stl)
        cmd = engine_command(paths, stl, str(out_gcode), settings_overrides)
        env = {**os.environ, "CURA_ENGINE_SEARCH_PATH": paths["search_path"]}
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
