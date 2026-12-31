"""
core/storage/printed_models.py — which saved regions already have a printed model file.

Scans the folders in ``PRINTED_DIRS`` (default: ``3D Maps/Final3mf`` beside the Code folder,
override with ``MAP2STL_PRINTED_DIRS``, os.pathsep-separated) for ``.3mf`` / ``.stl`` / ``.gcode``
files, reads each model's footprint and height in mm, and matches file names to region names.
Also scans the G-code tile folders in ``GCODE_DIRS`` (default ``3D Maps/Map_files``, override with
``MAP2STL_GCODE_DIRS``): every ``<dir>/<folder>/**/*.gcode`` counts as one printed entry for the
region named like ``<folder>`` (``FOLDER_ALIASES`` covers folders whose name differs).
Read-only: never touches ``data.db`` or ``cache/``. Used by ``routers/regions.py``
(``GET /api/regions/printed``).
"""

from __future__ import annotations

import logging
import os
import re
import threading
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import numpy as np

from app.server import settings as _settings

logger = logging.getLogger(__name__)

KINDS = {".3mf": "3mf", ".stl": "stl", ".gcode": "gcode"}

# map2stl/app/server/core/storage/printed_models.py -> parents[4] is the map2stl package folder;
# its parent is ``Code``, whose parent is ``3D Maps``.
_MAP2STL_DIR = Path(__file__).resolve().parents[4]


def _default_dirs() -> list[Path]:
    return [_MAP2STL_DIR.parent.parent / "Final3mf"]


def get_gcode_dirs() -> list[Path]:
    """Tile folders: ``MAP2STL_GCODE_DIRS`` if set, else ``<3D Maps>/Map_files``."""
    env = _settings.current().gcode_dirs
    if env:
        return list(env)
    return [_MAP2STL_DIR.parent.parent / "Map_files"]


#: Map_files folder -> region name, where the folder is not spelled like the region.
FOLDER_ALIASES = {"NorthNJ": "North Jersey", "Ibera": "Iberia",
                  # holds Ocean*.stl/3mf; footprint aspect 1.80 vs the Caribbean box 1.82
                  "carbe": "Caribbean"}


def get_printed_dirs() -> list[Path]:
    """Folders to scan: ``MAP2STL_PRINTED_DIRS`` if set, else ``<3D Maps>/Final3mf``."""
    env = _settings.current().printed_dirs
    if env:
        return list(env)
    return _default_dirs()


# ---------------------------------------------------------------------------
# Name matching
# ---------------------------------------------------------------------------

# Variant suffixes a file may add to the region name, after separators are removed.
_VARIANT = r"(?:rtp|final|emboss(?:ed|final)?|cut|base|turned|uncut|split\d*|\d+)"
_VARIANT_RE = re.compile(rf"^{_VARIANT}+$")
_SEP_RE = re.compile(r"[\s_\-]+")


def _compact(s: str) -> str:
    return _SEP_RE.sub("", s.casefold())


def match_name(stem: str, region: str) -> str | None:
    """Variant remainder when file ``stem`` belongs to ``region``, else None.

    ``""`` means the stem equals the region name. Case and separators are ignored:
    ``Lake George Turned-uncut`` matches ``Lake George``; ``SnowbirdAlta`` does not match
    ``Snowbird`` and ``Killington Small`` does not match ``Killington``.
    """
    s, r = _compact(stem), _compact(region)
    if not r or not s.startswith(r):
        return None
    rest = s[len(r):]
    if rest == "":
        return ""
    return rest if _VARIANT_RE.match(rest) else None


def match_files(files: list[dict], region_names: list[str]) -> tuple[dict, list[str]]:
    """Group ``files`` under region names; return ``(regions, unmatched file names)``.

    A file goes to the region with the longest matching name (``Snowbird`` and
    ``SnowbirdAlta`` both exist); a record's ``match`` key, when set, is matched instead of
    its file stem. ``primary`` prefers files with dimensions, then the exact-name file,
    then the newest non-RTP file, then the newest file.
    """
    by_region: dict[str, list[tuple[str, dict]]] = {}
    unmatched: list[str] = []
    ordered = sorted(region_names, key=lambda n: -len(_compact(n)))
    for f in files:
        stem = f.get("match") or Path(f["name"]).stem
        hit = next(((r, m) for r in ordered if (m := match_name(stem, r)) is not None), None)
        if hit is None:
            unmatched.append(f["name"])
        else:
            by_region.setdefault(hit[0], []).append((hit[1], f))
    out: dict[str, dict] = {}
    for region, items in by_region.items():
        pool = [it for it in items if it[1].get("size_mm")] or items
        exact = [it for it in pool if it[0] == ""]
        non_rtp = [it for it in pool if "rtp" not in it[0]]
        primary = max(exact or non_rtp or pool, key=lambda it: it[1]["mtime"])[1]
        out[region] = {
            "files": sorted(({k: v for k, v in it[1].items() if k != "match"} for it in items),
                            key=lambda f: f["name"].casefold()),
            "primary": primary["name"],
        }
    return out, sorted(unmatched, key=str.casefold)


# ---------------------------------------------------------------------------
# Dimensions
# ---------------------------------------------------------------------------

_UNIT_MM = {"micron": 0.001, "millimeter": 1.0, "centimeter": 10.0,
            "inch": 25.4, "foot": 304.8, "meter": 1000.0}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _parse_matrix(text: str | None):
    """3MF ``transform`` (12 numbers, row-vector convention) as a 4x3 array, or None."""
    if not text:
        return None
    try:
        v = [float(x) for x in text.split()]
    except ValueError:
        return None
    return np.array(v, dtype=float).reshape(4, 3) if len(v) == 12 else None


def _apply(box, m):
    """Axis-aligned box ``(lo, hi)`` after transform ``m`` (corner-wise)."""
    if m is None:
        return box
    lo, hi = box
    corners = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1])
                        for z in (lo[2], hi[2])])
    t = corners @ m[:3] + m[3]
    return t.min(axis=0), t.max(axis=0)


def _union(boxes):
    boxes = [b for b in boxes if b is not None]
    if not boxes:
        return None
    return (np.min([b[0] for b in boxes], axis=0), np.max([b[1] for b in boxes], axis=0))


_OBJ_ID = re.compile(rb'\bid="([^"]*)"')
_OBJ_OID = re.compile(rb'\bobjectid="([^"]*)"')
_OBJ_TF = re.compile(rb'\btransform="([^"]*)"')
_COMPONENT = re.compile(rb'<component\b([^>]*)>')
_ITEM = re.compile(rb'<item\b([^>]*)>')
_UNIT_ATTR = re.compile(rb'<model\b[^>]*?\bunit="([^"]+)"')
_VERTEX_XYZ = re.compile(rb'<vertex\s+x="[^"]*"\s+y="[^"]*"\s+z="[^"]*"')


def _attr(rx: re.Pattern, tag: bytes) -> str | None:
    m = rx.search(tag)
    return m.group(1).decode() if m else None


def _read_3mf_size_fast(data: bytes) -> list[float] | None:
    """Bounds from the raw model XML without an XML parser.

    Each ``<vertices>`` block is stripped to its numbers with ``bytes.replace`` /
    ``translate`` and parsed in one numpy call: GreeceCut.3mf (90 MB of XML) 11.7 s with
    iterparse, 0.8 s here. Only the plain ``<vertex x= y= z=>`` layout every writer we
    have uses; anything else (prefixed tags, other attribute order) raises ValueError
    and the caller falls back to the streaming parser.
    """
    m = _UNIT_ATTR.search(data[:4096])
    unit = _UNIT_MM.get(m.group(1).decode() if m else "millimeter", 1.0)
    meshes: dict[str, tuple] = {}
    comps: dict[str, list[tuple[str, object]]] = {}
    pos = 0
    while (start := data.find(b"<object", pos)) >= 0:
        head_end = data.find(b">", start)
        end = data.find(b"</object>", head_end)
        if head_end < 0 or end < 0:
            raise ValueError("unterminated object")
        oid = _attr(_OBJ_ID, data[start:head_end])
        vs = data.find(b"<vertices", head_end, end)
        if vs >= 0:
            vs = data.find(b">", vs) + 1
            ve = data.find(b"</vertices>", vs, end)
            block = data[vs:ve]
            if ve < 0:
                raise ValueError("unterminated vertices")
            n = block.count(b"<vertex")
            # Every vertex must be x, y, z in that order: the numbers are read positionally.
            if n == 0 or len(_VERTEX_XYZ.findall(block)) != n:
                raise ValueError("vertex layout")
            vals = np.array(block.replace(b"<vertex", b" ").translate(None, b'xyz="/>').split(),
                            dtype=float)
            if vals.size != 3 * n:
                raise ValueError("vertex count")
            v = vals.reshape(-1, 3)
            meshes[oid] = (v.min(axis=0), v.max(axis=0))
        cs = data.find(b"<components", head_end, end)
        if cs >= 0:
            for cm in _COMPONENT.finditer(data, cs, end):
                comps.setdefault(oid, []).append(
                    (_attr(_OBJ_OID, cm.group(1)), _parse_matrix(_attr(_OBJ_TF, cm.group(1)))))
        pos = end + 9
    bs = data.find(b"<build", pos)
    items = ([(_attr(_OBJ_OID, im.group(1)), _parse_matrix(_attr(_OBJ_TF, im.group(1))))
              for im in _ITEM.finditer(data, bs)] if bs >= 0 else [])
    return _build_size(meshes, comps, items, unit)


def _build_size(meshes: dict, comps: dict, items: list, unit: float) -> list[float] | None:
    """Size in mm of the build items' union box, following component transforms."""
    def box_of(oid, depth=0):
        if oid in meshes:
            return meshes[oid]
        if depth > 8:
            return None
        return _union([(_apply(b, m) if (b := box_of(c, depth + 1)) is not None else None)
                       for c, m in comps.get(oid, [])])

    box = _union([(_apply(b, m) if (b := box_of(o)) is not None else None) for o, m in items])
    if box is None:
        return None
    size = (box[1] - box[0]) * unit
    return [round(float(v), 1) for v in size]


def read_3mf_size(path: Path) -> list[float] | None:
    """``[width, depth, height]`` in mm of the build in ``3D/3dmodel.model``.

    Tries the numpy reader (``_read_3mf_size_fast``), then streams the XML.
    """
    try:
        with zipfile.ZipFile(path) as zf:
            name = next((n for n in zf.namelist() if n.lower() == "3d/3dmodel.model"), None)
            if name is None:
                return None
            data = zf.read(name)
        return _read_3mf_size_fast(data)
    except (zipfile.BadZipFile, OSError):
        return None
    except ValueError:
        return _read_3mf_size_xml(path)


def _read_3mf_size_xml(path: Path) -> list[float] | None:
    """``read_3mf_size`` by streaming the XML (any layout; about 14x slower)."""
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError):
        return None
    with zf:
        name = next((n for n in zf.namelist() if n.lower() == "3d/3dmodel.model"), None)
        if name is None:
            return None
        meshes: dict[str, tuple] = {}
        comps: dict[str, list[tuple[str, object]]] = {}
        items: list[tuple[str, object]] = []
        unit = 1.0
        cur = None            # object id being read
        lo = hi = None        # running vertex bounds of the current object
        parents = {}          # 'vertices' / 'triangles' elements, cleared as we stream
        n = 0
        with zf.open(name) as fh:
            for ev, el in ET.iterparse(fh, events=("start", "end")):
                tag = _local(el.tag)
                if ev == "start":
                    if tag == "model":
                        unit = _UNIT_MM.get(el.get("unit", "millimeter"), 1.0)
                    elif tag == "object":
                        cur = el.get("id")
                        lo = hi = None
                    elif tag in ("vertices", "triangles"):
                        parents[tag] = el
                    continue
                if tag == "vertex":
                    try:
                        p = (float(el.get("x")), float(el.get("y")), float(el.get("z")))
                    except (TypeError, ValueError):
                        p = None
                    if p:
                        if lo is None:
                            lo, hi = list(p), list(p)
                        else:
                            for i in range(3):
                                if p[i] < lo[i]:
                                    lo[i] = p[i]
                                elif p[i] > hi[i]:
                                    hi[i] = p[i]
                    el.clear()
                    n += 1
                elif tag == "triangle":
                    el.clear()
                    n += 1
                elif tag == "component":
                    comps.setdefault(cur, []).append(
                        (el.get("objectid"), _parse_matrix(el.get("transform"))))
                elif tag == "object":
                    if lo is not None:
                        meshes[cur] = (np.array(lo), np.array(hi))
                    el.clear()
                    cur = None
                elif tag == "item":
                    items.append((el.get("objectid"), _parse_matrix(el.get("transform"))))
                if n >= 50000:
                    n = 0
                    for p_el in parents.values():
                        p_el.clear()

    return _build_size(meshes, comps, items, unit)


def read_stl_size(path: Path) -> list[float] | None:
    """``[x, y, z]`` extent of a binary or ASCII STL, in file units (taken as mm)."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    pts = None
    if len(data) >= 84:
        count = int(np.frombuffer(data[80:84], dtype="<u4")[0])
        if 84 + 50 * count == len(data) and count > 0:
            rec = np.frombuffer(data, dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)),
                                                      ("a", "<u2")]), count=count, offset=84)
            pts = rec["v"].reshape(-1, 3)
    if pts is None:
        vals = re.findall(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)", data)
        if not vals:
            return None
        pts = np.array(vals, dtype=float)
    ext = pts.max(axis=0) - pts.min(axis=0)
    return [round(float(v), 1) for v in ext]


# ---------------------------------------------------------------------------
# Scanning (background, cached)
# ---------------------------------------------------------------------------

_lock = threading.Lock()
_cache: dict[tuple, list[float] | None] = {}   # (path, mtime_ns, size) -> size_mm
_state: dict = {"status": "idle", "files": [], "sig": None}


_PIECE_RE = re.compile(r"cut|split", re.I)


def _folder_models(folder: Path) -> list[tuple[Path, str, os.stat_result]]:
    """Whole-model .3mf/.stl files in a G-code tile folder (cut pieces left out).

    Prefers files named like the folder (``Africa/Africa.3mf``); otherwise every whole
    model in it (``carbe/Ocean_flat.3mf``). A .3mf hides the .stl of the same stem.
    """
    models = []
    for e in os.scandir(folder):
        kind = KINDS.get(os.path.splitext(e.name)[1].lower())
        if kind in ("3mf", "stl") and e.is_file():
            models.append((Path(e.path), kind, e.stat()))
    whole = [m for m in models if not _PIECE_RE.search(m[0].stem)] or models
    named = [m for m in whole if match_name(m[0].stem, folder.name) is not None] or whole
    stems_3mf = {m[0].stem.casefold() for m in named if m[1] == "3mf"}
    return [m for m in named if m[1] == "3mf" or m[0].stem.casefold() not in stems_3mf]


def _listing() -> list[tuple]:
    """``(path, kind, stat, match)``: Final3mf files (match None) plus each G-code tile
    folder's whole models, matched by the folder name so their size drives "differs"."""
    out = []
    for d in get_printed_dirs():
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        for e in entries:
            kind = KINDS.get(os.path.splitext(e.name)[1].lower())
            if kind and e.is_file():
                try:
                    out.append((Path(e.path), kind, e.stat(), None))
                except OSError:
                    pass
    for d in get_gcode_dirs():
        try:
            folders = [Path(e.path) for e in os.scandir(d) if e.is_dir()]
        except OSError:
            continue
        for folder in folders:
            try:
                if not any(t.suffix.lower() == ".gcode" for t in folder.rglob("*")):
                    continue
                match = FOLDER_ALIASES.get(folder.name, folder.name)
                out += [(*m, match) for m in _folder_models(folder)]
            except OSError:
                continue
    return out


def _gcode_groups() -> list[dict]:
    """One record per ``<gcode dir>/<folder>`` holding ``.gcode`` files (searched recursively)."""
    out = []
    for d in get_gcode_dirs():
        try:
            folders = [Path(e.path) for e in os.scandir(d) if e.is_dir()]
        except OSError:
            continue
        for folder in folders:
            try:
                tiles = [t for t in folder.rglob("*") if t.suffix.lower() == ".gcode" and t.is_file()]
                stats = [t.stat() for t in tiles]
            except OSError:
                continue
            if not tiles:
                continue
            out.append({"name": f"{d.name}/{folder.name} ({len(tiles)} G-code tile{'s' * (len(tiles) != 1)})",
                        "kind": "gcode", "mtime": int(max(st.st_mtime for st in stats)),
                        "size_mm": None, "tiles": len(tiles),
                        "match": FOLDER_ALIASES.get(folder.name, folder.name)})
    return out


def _signature(listing) -> tuple:
    return tuple(sorted((str(p), st.st_mtime_ns, st.st_size) for p, _, st, _ in listing))


def _record(path: Path, kind: str, st, match: str | None = None) -> dict:
    key = (str(path), st.st_mtime_ns, st.st_size)
    if key not in _cache:
        try:
            if kind == "3mf":
                _cache[key] = read_3mf_size(path)
            elif kind == "stl":
                _cache[key] = read_stl_size(path)
            else:
                _cache[key] = None
        except Exception as exc:  # a damaged file must not stop the scan  # noqa: BLE001 reason: a damaged file must not stop the scan; size_mm None marks it, logged
            logger.warning("printed_models: %s unreadable: %s", path.name, exc)
            _cache[key] = None
    rec = {"name": path.name, "kind": kind, "mtime": int(st.st_mtime), "size_mm": _cache[key]}
    if match is not None:
        rec["name"] = f"{path.parent.parent.name}/{path.parent.name}/{path.name}"
        rec["match"] = match
    return rec


def _scan(listing, sig) -> None:
    files = [_record(*item) for item in listing]
    with _lock:
        _state.update(status="done", files=files, sig=sig)


def scan_status() -> tuple[str, list[dict]]:
    """``("scanning"|"done", files)``; starts or refreshes the background scan as needed."""
    listing = _listing()
    sig = _signature(listing)
    with _lock:
        if _state["status"] == "scanning":
            return "scanning", []
        if _state["status"] == "done" and _state["sig"] == sig:
            return "done", list(_state["files"])
        _state["status"] = "scanning"
    threading.Thread(target=_scan, args=(listing, sig), daemon=True,
                     name="printed-models-scan").start()
    return "scanning", []


def printed_report(region_names: list[str]) -> dict:
    """Payload of ``GET /api/regions/printed``."""
    status, files = scan_status()
    files = files + _gcode_groups()
    regions, unmatched = match_files(files, region_names)
    return {"status": status, "regions": regions, "unmatched": unmatched}
