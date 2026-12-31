"""
core/export/cura_settings.py — resolve a Cura printer profile into the flat setting list CuraEngine needs.

The CuraEngine CLI loads definition files but never evaluates their ``value`` formulas (Python
expressions over other settings), so a bare ``-j printer.def.json`` slices with the literal
``default_value`` of every formula setting. This module does what Cura's front end does: it reads
the definition chain (``inherits`` + ``overrides``), applies the quality ``.inst.cfg`` values, the
material and the caller's overrides, and evaluates every formula in dependency order.

- ``resolve_settings``   machine def + extruder def (+ quality, material, overrides) -> ``Resolved``
- ``load_definition``    one def.json with its ``inherits`` chain flattened
- ``read_quality_cfg``   ``[values]`` of one or more quality ``.inst.cfg`` files
- ``read_material``      the settings of a ``.xml.fdm_material`` for one printer
- ``to_engine_value``    a resolved value as the string CuraEngine's ``-s`` expects
- ``fill_placeholders``  expands ``{setting}`` in start/end G-code (Cura's front end does this too)

Precedence, low to high: definition ``default_value`` / ``value`` formula, material, quality,
caller overrides. A formula that raises (or loops) leaves the setting at its ``default_value`` and
is listed in ``Resolved.failed``.
"""

from __future__ import annotations

import configparser
import json
import math
import re
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from geo2stl.errors import InputError

_MATERIAL_KEYS = {
    "print temperature": "default_material_print_temperature",
    "heated bed temperature": "default_material_bed_temperature",
    "standby temperature": "material_standby_temperature",
    "print cooling": "cool_fan_speed",
    "retraction amount": "retraction_amount",
    "retraction speed": "retraction_speed",
    "adhesion tendency": "material_adhesion_tendency",
    "surface energy": "material_surface_energy",
    "build volume temperature": "build_volume_temperature",
    "flow": "material_flow",
    "density": "material_density",
}

_SAFE_BUILTINS = {
    "min": min, "max": max, "round": round, "sum": sum, "any": any, "all": all, "len": len,
    "int": int, "float": float, "str": str, "bool": bool, "abs": abs, "map": map,
    "list": list, "sorted": sorted, "True": True, "False": False, "None": None,
}


class FormulaError(InputError):
    """A formula could not be evaluated (message says why)."""

    http_status = 400


@dataclass
class Resolved:
    """Output of :func:`resolve_settings`."""
    global_values: dict          # settings that are not per-extruder
    extruder_values: dict        # settable_per_extruder settings (+ extruder-def-only keys)
    defaults: dict               # key -> the plain default_value an engine loading the defs sees
    failed: list = field(default_factory=list)   # [(key, reason)] formulas that fell back
    formulas: int = 0            # number of settings that carry a formula

    @property
    def all_values(self) -> dict:
        return {**self.global_values, **self.extruder_values}


# --------------------------------------------------------------------------- loading

def _find(name: str, search_dirs: list[Path]) -> Path:
    for d in search_dirs:
        p = Path(d) / f"{name}.def.json"
        if p.is_file():
            return p
    raise FileNotFoundError(f"definition {name!r} not found in {[str(d) for d in search_dirs]}")


def _flatten(tree: dict, into: dict, inherit: dict | None = None) -> None:
    """Flatten a ``settings`` tree: key -> property dict. Children inherit the per-extruder /
    per-mesh flags of their parent when they do not set them."""
    for key, node in tree.items():
        props = {k: v for k, v in node.items() if k != "children"}
        for flag in ("settable_per_extruder", "settable_per_mesh", "settable_per_meshgroup"):
            if flag not in props and inherit and flag in inherit:
                props[flag] = inherit[flag]
        into[key] = props
        if "children" in node:
            _flatten(node["children"], into, props)


def load_definition(path, search_dirs=None) -> dict:
    """``{"name", "metadata", "settings": {key: props}}`` of a def.json with its inheritance chain
    applied (parents first; ``overrides`` replace individual properties)."""
    path = Path(path)
    dirs = [Path(d) for d in (search_dirs or [])] + [path.parent]
    chain = []
    cur = path
    while True:
        data = json.loads(cur.read_text(encoding="utf-8"))
        chain.append(data)
        parent = data.get("inherits")
        if not parent:
            break
        cur = _find(parent, dirs)
    settings: dict[str, dict] = {}
    metadata: dict = {}
    for data in reversed(chain):
        if "settings" in data:
            part: dict[str, dict] = {}
            for cat in data["settings"].values():
                part_cat = {k: v for k, v in cat.items() if k != "children"}
                _flatten(cat.get("children", {}), part, part_cat)
            for k, props in part.items():
                settings.setdefault(k, {}).update(props)
        for k, props in data.get("overrides", {}).items():
            settings.setdefault(k, {}).update(props)
        metadata.update(data.get("metadata", {}))
    return {"name": chain[0].get("name", path.stem), "id": path.name.removesuffix(".def.json"),
            "metadata": metadata, "settings": settings}


def read_quality_cfg(*paths) -> dict[str, str]:
    """Merged ``[values]`` of quality ``.inst.cfg`` files (later files win); strings, formulas
    keep their leading ``=``."""
    out: dict[str, str] = {}
    for p in paths:
        cp = configparser.RawConfigParser(delimiters=("=",), interpolation=None)
        cp.optionxform = str
        cp.read(p, encoding="utf-8")
        if cp.has_section("values"):
            # RawConfigParser splits at the first "="; a formula value then starts with "=".
            out.update({k: v.strip() for k, v in cp.items("values")})
    return out


def read_material(path, product: str | None = None) -> dict[str, str]:
    """Setting key -> value from an XML material: the global ``<settings>`` plus the block of the
    ``<machine>`` whose ``machine_identifier product`` equals *product* (the definition id)."""
    root = ET.parse(path).getroot()
    ns = {"m": "http://www.ultimaker.com/material"}
    out: dict[str, str] = {}

    def take(parent):
        for s in parent.findall("m:setting", ns):
            key = _MATERIAL_KEYS.get(s.get("key", ""))
            if key and s.text is not None:
                out[key] = s.text.strip()

    settings = root.find("m:settings", ns)
    props = root.find("m:properties", ns)
    if props is not None:
        for tag, key in (("density", "material_density"), ("diameter", "material_diameter")):
            e = props.find(f"m:{tag}", ns)
            if e is not None and e.text:
                out[key] = e.text.strip()
    if settings is not None:
        take(settings)
        for mach in settings.findall("m:machine", ns):
            ids = [i.get("product") for i in mach.findall("m:machine_identifier", ns)]
            if product and product in ids and not mach.findall("m:hotend", ns):
                take(mach)
    return out


# --------------------------------------------------------------------------- evaluation

def _coerce(raw, props: dict):
    """A quality/override string -> the Python value its setting type wants."""
    if not isinstance(raw, str):
        return raw
    t = props.get("type")
    s = raw.strip()
    try:
        if t == "float":
            return float(s)
        if t == "int":
            return int(float(s))
        if t == "bool":
            return s.lower() in ("true", "1", "yes", "on")
        if t in ("str", "enum", "extruder", "optional_extruder"):
            return raw
        return json.loads(s)
    except ValueError:
        return raw


class _Env(Mapping):
    """Name lookup for ``eval``: setting keys resolve through the resolver, others raise KeyError."""

    def __init__(self, resolver):
        self.r = resolver

    def __getitem__(self, key):
        if key in self.r.props:
            return self.r.get(key)
        raise KeyError(key)

    def __iter__(self):
        return iter(self.r.props)

    def __len__(self):
        return len(self.r.props)


class _Resolver:
    def __init__(self, props: dict, layered: dict):
        self.props = props
        self.layered = layered          # key -> raw value from material/quality/overrides
        self.memo: dict = {}
        self.busy: list[str] = []
        self.failed: dict[str, str] = {}
        helpers = {
            "math": math,
            "extruderValue": lambda i, key: self.get(key),
            "extruderValues": lambda key: [self.get(key)],
            "resolveOrValue": lambda key: self.get(key),
            "defaultExtruderPosition": lambda: "0",
            "valueFromContainer": lambda key, idx=None: self.get(key),
            "anyExtruderWithMaterial": lambda key: bool(self.get(key)),
            "extruderValueFromContainer": lambda i, key, idx=None: self.get(key),
        }
        self.globals = {"__builtins__": _SAFE_BUILTINS, **helpers}

    def evaluate(self, expr: str):
        if "__" in expr:
            raise FormulaError("dunder access refused")
        try:
            return eval(compile(expr, "<formula>", "eval"), self.globals, _Env(self))  # noqa: S307
        except FormulaError:
            raise
        except RecursionError as exc:
            raise FormulaError("recursion") from exc
        except Exception as exc:
            raise FormulaError(f"{type(exc).__name__}: {exc}") from exc

    def get(self, key: str):
        if key in self.memo:
            return self.memo[key]
        if key in self.busy:
            raise FormulaError("cycle: " + " -> ".join([*self.busy[self.busy.index(key):], key]))
        props = self.props[key]
        self.busy.append(key)
        try:
            raw = self.layered.get(key)
            if raw is not None:
                expr = raw[1:] if isinstance(raw, str) and raw.startswith("=") else None
                value = self._try(key, expr, props) if expr is not None else _coerce(raw, props)
            elif isinstance(props.get("value"), str):
                value = self._try(key, props["value"], props)
            elif "value" in props:        # non-string literal ``value`` (number / bool)
                value = props["value"]
            else:
                value = props.get("default_value")
        finally:
            self.busy.pop()
        self.memo[key] = value
        return value

    def _try(self, key, expr, props):
        try:
            return self.evaluate(expr)
        except FormulaError as exc:
            self.failed[key] = str(exc)
            return props.get("default_value")


def _normalize(value, props: dict):
    t = props.get("type")
    if t == "int" and isinstance(value, float) and value == int(value):
        return int(value)
    if t == "float" and isinstance(value, int) and not isinstance(value, bool):
        return float(value)
    return value


def resolve_settings(machine_def, extruder_def, quality_cfg=None, material=None,
                     overrides: dict | None = None, search_dirs=None) -> Resolved:
    """Resolve every setting of a printer profile.

    *machine_def* / *extruder_def*: def.json paths (``inherits`` found beside them or in
    *search_dirs*). *quality_cfg*: path or list of paths of quality ``.inst.cfg`` files.
    *material*: a ``.xml.fdm_material`` path, or a ``{key: value}`` dict. *overrides*: caller
    values (numbers, bools, strings; a string starting ``=`` is a formula).
    """
    mach = load_definition(machine_def, search_dirs)
    ext = load_definition(extruder_def, search_dirs)
    props: dict[str, dict] = {k: dict(v) for k, v in mach["settings"].items()}
    ext_only: set[str] = set()
    for k, p in ext["settings"].items():
        if k not in props:
            ext_only.add(k)
            props[k] = dict(p)
        elif "default_value" in p:
            # the extruder definition's defaults (nozzle size, diameter) beat the machine's
            props[k]["default_value"] = p["default_value"]
    layered: dict = {}
    if isinstance(material, Mapping):
        layered.update(material)
    elif material:
        layered.update(read_material(material, mach["id"]))
    if quality_cfg:
        paths = [quality_cfg] if isinstance(quality_cfg, (str, Path)) else list(quality_cfg)
        layered.update(read_quality_cfg(*paths))
    layered.update(overrides or {})
    layered = {k: v for k, v in layered.items() if k in props}

    res = _Resolver(props, layered)
    values = {}
    for key, p in props.items():
        if p.get("type") == "category":
            continue
        values[key] = _normalize(res.get(key), p)
    # what an engine loading the defs sees: a setting that has a ``value`` entry is not read from
    # its default_value by the engine (it reports "no [default_]value"), so it counts as unset
    defaults = {k: (None if "value" in props[k] else _normalize(props[k].get("default_value"),
                                                                props[k]))
                for k in values}
    glob, extr = {}, {}
    for k, v in values.items():
        if v is None:
            continue
        per_ext = props[k].get("settable_per_extruder", True) is not False or k in ext_only
        (extr if per_ext else glob)[k] = v
    formulas = sum(isinstance(p.get("value"), str) for p in props.values())
    return Resolved(glob, extr, defaults, sorted(res.failed.items()), formulas)


# --------------------------------------------------------------------------- output

def to_engine_value(value) -> str:
    """The string form CuraEngine's ``-s key=value`` parses."""
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, float):
        return repr(int(value)) if value == int(value) and abs(value) < 1e12 else repr(value)
    if isinstance(value, (list, dict)):
        return json.dumps(value)
    return str(value)


_TOKEN = re.compile(r"\{([A-Za-z_][A-Za-z_0-9]*)\}")


def fill_placeholders(text: str, values: dict) -> str:
    """Replace ``{key}`` in start/end G-code with the resolved value; unknown tokens stay."""
    return _TOKEN.sub(lambda m: to_engine_value(values[m.group(1)])
                      if m.group(1) in values else m.group(0), text)
