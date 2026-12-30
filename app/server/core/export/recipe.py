"""
core/export/recipe.py - F-CUT: the recipe saved with every export, and its loader.

A recipe is the JSON that recreates a model: the region, the cut, the settings and what was
exported. Exports carry it as ``<name>.json`` (city and puzzle zips), as
``Metadata/map2stl_recipe.json`` inside every 3MF written by an export, and, for the sync
single-file downloads, base64url JSON in the ``X-Recipe`` header (the client saves a sidecar).
``POST /api/recipes/import`` (routers/recipes.py) reads one back through :func:`load_recipe`.

Schema 1::

    {"schema": 1, "app": "map2stl", "created": iso8601,
     "region": {"name", "bbox"}, "cut": {id, name, shape} | null,
     "settings": {...}, "export": {"format", "size_mm": [w, d, z|null], "mm_per_m"}}

The loader ignores unknown keys, so later schema-1 additions do not break old readers.
"""

from __future__ import annotations

import base64
import datetime as _dt
import json
import os
import tempfile
import zipfile

SCHEMA = 1
RECIPE_PATH_IN_3MF = "Metadata/map2stl_recipe.json"

# Request keys that are not settings: the grid itself, handles, and things the recipe stores elsewhere.
_NOT_SETTINGS = frozenset({
    "dem_values", "dem_id", "height", "width", "layer_data", "cut", "region_settings",
    "format", "region_name",
})


def build_recipe(data: dict, ctx, fmt: str, z_mm: float | None = None) -> dict:
    """The recipe of an export request ``data`` parsed into ``ctx`` (an ExportContext).

    ``settings`` is the body's ``region_settings`` when it carries them, else the body's own
    settings (without the grid and handles). ``z_mm`` is the model height when known.
    """
    from geo2stl.geo import GeoGrid
    region_bbox = ctx.region_bbox or ctx.bbox
    region_name = data.get("region_name") or data.get("name") or "terrain"
    settings = data.get("region_settings")
    if not isinstance(settings, dict):
        settings = {k: v for k, v in data.items() if k not in _NOT_SETTINGS}
    s = float(ctx.mm_per_pixel)
    mm_per_m = None
    if ctx.bbox and ctx.height and ctx.width:
        mm_per_m = s / GeoGrid(ctx.bbox, (ctx.height, ctx.width)).m_per_px
    return {
        "schema": SCHEMA,
        "app": "map2stl",
        "created": _dt.datetime.now(_dt.UTC).isoformat(timespec="seconds"),
        "region": {"name": region_name, "bbox": dict(region_bbox) if region_bbox else None},
        "cut": ctx.cut.to_dict() if ctx.cut is not None else None,
        "settings": settings,
        "export": {"format": fmt,
                   "size_mm": [round((ctx.width - 1) * s, 2), round((ctx.height - 1) * s, 2),
                               None if z_mm is None else round(float(z_mm), 2)],
                   "mm_per_m": mm_per_m},
    }


def recipe_bytes(recipe: dict) -> bytes:
    return json.dumps(recipe, indent=2, default=str).encode("utf-8")


def recipe_header(recipe: dict) -> dict:
    """The ``X-Recipe`` response header (compact JSON, base64url) and its CORS exposure."""
    raw = json.dumps(recipe, separators=(",", ":"), default=str).encode("utf-8")
    return {"X-Recipe": base64.urlsafe_b64encode(raw).decode("ascii")}


def embed_in_3mf(path: str, recipe: dict) -> None:
    """Add the recipe to a finished 3MF as ``Metadata/map2stl_recipe.json`` (and a ``json``
    default to its [Content_Types].xml). Done on the zip itself: numpy2stl is untouched."""
    ctype = '<Default Extension="json" ContentType="application/json" />'
    fd, tmp = tempfile.mkstemp(suffix=".3mf", dir=os.path.dirname(path) or None)
    os.close(fd)
    try:
        with zipfile.ZipFile(path) as src, zipfile.ZipFile(
                tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as dst:
            for item in src.infolist():
                if item.filename == RECIPE_PATH_IN_3MF:
                    continue
                if item.filename == "[Content_Types].xml":
                    xml = src.read(item).decode("utf-8")
                    if 'Extension="json"' not in xml:
                        xml = xml.replace("</Types>", ctype + "\n</Types>")
                    dst.writestr(item.filename, xml)
                    continue
                with src.open(item) as fin, dst.open(item, "w", force_zip64=True) as fout:
                    while chunk := fin.read(1 << 20):
                        fout.write(chunk)
            dst.writestr(RECIPE_PATH_IN_3MF, recipe_bytes(recipe))
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _validate(recipe) -> dict:
    if not isinstance(recipe, dict):
        raise ValueError("The recipe is not a JSON object.")
    if recipe.get("app") not in (None, "map2stl"):
        raise ValueError("This file is not a map2stl recipe.")
    schema = recipe.get("schema")
    if not isinstance(schema, int) or isinstance(schema, bool):
        raise ValueError("The recipe has no schema number.")
    if schema != SCHEMA:
        raise ValueError(f"Recipe schema {schema} is not supported (this app reads schema {SCHEMA}).")
    region = recipe.get("region")
    if not isinstance(region, dict) or not isinstance(region.get("bbox"), dict) or not all(
            isinstance(region["bbox"].get(k), (int, float)) for k in
            ("north", "south", "east", "west")):
        raise ValueError("The recipe has no region bbox.")
    cut = recipe.get("cut")
    if cut is not None and not (isinstance(cut, dict) and isinstance(cut.get("shape"), dict)):
        raise ValueError("The recipe's cut is malformed.")
    settings = recipe.get("settings")
    if settings is not None and not isinstance(settings, dict):
        raise ValueError("The recipe's settings are malformed.")
    # Known keys only: anything else in a newer recipe is ignored.
    return {"schema": schema, "app": "map2stl", "created": recipe.get("created"),
            "region": {"name": region.get("name"), "bbox": region["bbox"]},
            "cut": cut, "settings": settings or {},
            "export": recipe.get("export") if isinstance(recipe.get("export"), dict) else {}}


def load_recipe(content: bytes, filename: str = "") -> dict:
    """A recipe from a ``.json`` file or a ``.3mf`` (its ``Metadata/map2stl_recipe.json``).

    Raises ``ValueError`` with a message fit to show the user."""
    import io
    name = (filename or "").lower()
    if name.endswith(".3mf") or content[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as zf:
                try:
                    raw = zf.read(RECIPE_PATH_IN_3MF)
                except KeyError:
                    raise ValueError("This 3MF has no map2stl recipe inside.") from None
        except zipfile.BadZipFile:
            raise ValueError("The file is not a valid 3MF.") from None
    else:
        raw = content
    try:
        return _validate(json.loads(raw.decode("utf-8-sig")))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError("The file is not valid JSON.") from None
