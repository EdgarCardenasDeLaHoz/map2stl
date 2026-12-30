"""Layer styles, priorities and trail-kind filtering."""

from __future__ import annotations

from dataclasses import dataclass, replace

from city2stl.citymodel.scale import MAX_SLENDERNESS, PRINT_MIN_WIDTH_MM, Mode


@dataclass(frozen=True)
class LayerStyle:
    """How one OSM layer becomes geometry."""

    mode: Mode
    enabled: bool = True
    height_scale: float = 1.0     # extrude: multiplier on height_m x z_mm_per_m
    offset_mm: float = 0.4        # raised: height above terrain; engraved/water: depth
    line_width_m: float = 4.0     # buffer width for line features without their own width
    min_height_mm: float = 0.4    # extrude: never thinner than this
    min_width_mm: float = PRINT_MIN_WIDTH_MM   # narrower features are widened to this
    max_slenderness: float = MAX_SLENDERNESS   # extrude: height cap as a multiple of width (0 = off)
    # extrude: print-scale reduction of flat roofs (merge_flat_roofs). Touching buildings
    # whose tops round to the same print layer become one solid. The outline stays as
    # drawn by default (user, 2026-10-02: "Keep gaps as drawn"); min_gap_mm > 0 also
    # closes narrower gaps and outline_tol_mm > 0 simplifies the merged outline.
    merge_flat: bool = True
    layer_height_mm: float = 0.1  # print layer: tops closer than this print as one
    min_gap_mm: float = 0.0       # 0: only touching footprints merge, no gap is closed
    outline_tol_mm: float = 0.0   # 0: merged outlines are not simplified further
    # Lines buffered with round caps and joins instead of flat / mitre: a river
    # network's reaches then meet without notches or spikes at the confluences.
    round_lines: bool = False
    # engraved: > 0 cuts each feature to its own ``depth_mm`` property, rounded to a
    # multiple of this step (never less than one step); features of one depth class
    # are united before they are cut. 0: every feature is cut offset_mm deep.
    depth_step_mm: float = 0.0


DEFAULT_LAYERS: dict[str, LayerStyle] = {
    "buildings":      LayerStyle("extrude"),
    "fortifications": LayerStyle("extrude", line_width_m=4.0),
    "walls":          LayerStyle("extrude", line_width_m=3.0),
    "towers":         LayerStyle("extrude", line_width_m=3.0),
    "churches":       LayerStyle("extrude"),
    "roads":          LayerStyle("raised", offset_mm=0.4, line_width_m=7.0),
    "railways":       LayerStyle("raised", offset_mm=0.3, line_width_m=4.0),
    # Optional (off unless a request enables it): hiking paths and tracks outside
    # town (geo2stl.trails, filter_trails); the Mountain preset turns it on.
    "trails":         LayerStyle("raised", enabled=False, offset_mm=0.3, line_width_m=3.0),
    "green":          LayerStyle("raised", offset_mm=0.2),
    # OSM landuse residential / commercial / retail / industrial as a flat plateau under
    # the buildings (they extrude on top). Off unless a request enables it; the city
    # model task turns it on by itself on models finer than 1:5000 (builtup_for_scale).
    "builtup":        LayerStyle("raised", enabled=False, offset_mm=0.5),
    "waterways":      LayerStyle("water", offset_mm=1.0, line_width_m=6.0),
    # Vector rivers (HydroRIVERS / Natural Earth reaches from the mesh export's
    # river_features, not from OSM): each reach cut to its own print depth
    # (``depth_mm``) along the terrain, in 0.05 mm classes; 0.5 mm wide at least,
    # as the raster carve (app.server.core.export.export.RIVER_MIN_WIDTH_MM).
    "rivers":         LayerStyle("engraved", offset_mm=0.5, line_width_m=20.0,
                                 min_width_mm=0.5, round_lines=True, depth_step_mm=0.05),
    # Lidar tree canopy (city2stl.canopy): built only when the caller passes a canopy layer
    # to build_on_terrain (no OSM features; off where no survey covers the box).
    "trees":          LayerStyle("canopy"),
}
# Earlier layers win where layers overlap in the multi-part output.
LAYER_PRIORITY = ["buildings", "fortifications", "walls", "towers", "churches",
                  "waterways", "rivers", "roads", "railways", "trails", "green", "builtup", "trees"]

# Layers whose *polygons* print as their outline ring (exterior and interior rings
# buffered by the layer's line width), not as a filled area: a castle precinct or a
# walled enclosure mapped as an area is a wall around open ground. Filled, Granada's
# Alhambra (a 10 ha fortification polygon) became one slab over 93 of its 94
# buildings (user, 2026-10-14: "Outline ring only"). Towers stay filled: solid.
# These layers' footprints (rings and buffered lines alike) are also extruded in
# WALL_PIECE_MM pieces (split_on_ground), each on the ground under it.
RING_LAYERS = ("walls", "fortifications")
WALL_PIECE_MM = 2.0   # grid cell a wall is cut into, so its top steps with the ground

# OSM waterway class -> typical channel width (m) when the feature has no width tag.
_WATERWAY_WIDTH_M = {"river": 20.0, "canal": 12.0, "stream": 4.0, "drain": 2.0, "ditch": 1.5}

# A downhill run mapped only as a centre line is buffered this wide (m), not by the 3 m of a
# footpath: a run is an open slope about this wide, 2 mm on the print at 1:15,000 (F-PISTES).
# Pistes mapped as areas keep their outline; nordic / skitour lines and paths stay 3 m.
PISTE_LINE_WIDTH_M = 30.0


def is_downhill_piste(props: dict) -> bool:
    """A downhill ski run: ``piste:type=downhill``, or, with no ``piste:type``, a
    ``route=piste|ski`` relation."""
    def tag(key: str) -> str:
        v = props.get(key)
        return v.strip().lower() if isinstance(v, str) else ""
    ptype = tag("piste:type")
    if ptype:
        return ptype == "downhill"
    return tag("route") in ("piste", "ski")


def trail_kind(props: dict) -> str:
    """``"ski"`` for a ski feature (any ``piste:*`` tag, ``route=piste|ski``,
    ``landuse=winter_sports``), else ``"hiking"``."""
    def tag(key: str) -> str:
        v = props.get(key)
        return v.strip().lower() if isinstance(v, str) else ""
    if any(str(k).startswith("piste:") and v not in (None, "") for k, v in props.items()):
        return "ski"
    if tag("route") in ("piste", "ski") or tag("landuse") == "winter_sports":
        return "ski"
    return "hiking"


def filter_trail_kinds(features: list[dict], kinds: dict | None) -> list[dict]:
    """The trail features the ``{ski, hiking, areas}`` switches keep (a missing or
    non-False key keeps all of that kind). ``areas`` False drops Polygon/MultiPolygon
    features; ski runs mapped as lines stay."""
    k = kinds if isinstance(kinds, dict) else {}
    ski, hiking, areas = (k.get(n) is not False for n in ("ski", "hiking", "areas"))
    if ski and hiking and areas:
        return list(features)
    out = []
    for f in features:
        if not (ski if trail_kind(f.get("properties") or {}) == "ski" else hiking):
            continue
        if not areas and (f.get("geometry") or {}).get("type") in ("Polygon", "MultiPolygon"):
            continue
        out.append(f)
    return out


def resolve_layers(overrides: dict | None) -> dict[str, LayerStyle]:
    """DEFAULT_LAYERS updated with {layer: {field: value}} overrides from a request."""
    layers = dict(DEFAULT_LAYERS)
    for name, fields in (overrides or {}).items():
        base = layers.get(name, LayerStyle("raised"))
        allowed = {k: v for k, v in fields.items() if k in LayerStyle.__dataclass_fields__}
        layers[name] = replace(base, **allowed)
    return layers
