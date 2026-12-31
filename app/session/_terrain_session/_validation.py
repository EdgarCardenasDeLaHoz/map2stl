"""``TerrainSession`` mixin: settings validation and display. Part of ``app.session.terrain_session`` (split by concern); the class is assembled there."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import pandas as pd

from ._constants import (
    _KNOWN_COLORMAPS,
    _VALID_DEM_SOURCES,
    _VALID_PROJECTIONS,
    CITY_LAYERS,
)

if TYPE_CHECKING:
    pass

logger = logging.getLogger("app.session.terrain_session")


class _ValidationMixin:
    """Methods of ``TerrainSession``: settings validation and display."""

    def _validate_enum_settings(self, errors: list) -> None:
        """Validate enum setting values."""
        p = self.settings["projection"]
        d = self.settings["dem"]
        w = self.settings["water"]
        e = self.settings["export"]

        def _check_enum(val, key, valid_set, label):
            if val is not None and val not in valid_set:
                errors.append(
                    f"  settings['{key}'] = {val!r} is not recognised.\n"
                    f"    {label}: {sorted(valid_set)}"
                )

        _check_enum(p.get("projection"),    "projection.projection",
                    _VALID_PROJECTIONS,  "valid projections")
        _check_enum(d.get("dem_source"),    "dem.dem_source",
                    _VALID_DEM_SOURCES,  "valid dem_source values")
        _check_enum(w.get("dataset"),       "water.dataset",     {
                    "esa", "jrc"},       "valid dataset values")
        _check_enum(e.get("contour_style"), "export.contour_style", {
                    "engraved", "embossed"}, "valid contour_style values")

    def _validate_numeric_ranges(self, errors: list) -> None:
        """Validate numeric setting ranges."""
        d = self.settings["dem"]
        e = self.settings["export"]
        sp = self.settings["split"]
        sat = self.settings["satellite"]
        c = self.settings["city"]
        w = self.settings["water"]

        # satellite.dim range
        sat_dim = sat.get("dim")
        if (sat_dim is not None and isinstance(sat_dim, (int, float))
                and not (1 <= sat_dim <= 4000)):
            errors.append(
                f"  settings['satellite']['dim'] = {sat_dim!r} must be between 1 and 4000")

        # Positive float constraints
        for group_key, pairs in (
            ("dem",    [("dim", d), ("depth_scale", d)]),
            ("export", [("model_height", e), ("base_height", e), ("exaggeration", e),
                        ("contour_interval", e)]),
            ("split",  [("knob_width_mm", sp), ("knob_depth_mm", sp)]),
            ("city",   [("simplify_tolerance", c),
             ("min_area", c), ("building_scale", c)]),
        ):
            for key, src in pairs:
                val = src.get(key)
                if val is not None and (not isinstance(val, (int, float)) or val <= 0):
                    errors.append(
                        f"  settings['{group_key}']['{key}'] = {val!r} must be a positive number")

        # dim range
        dim = d.get("dim")
        if dim is not None and isinstance(dim, (int, float)) and not (1 <= dim <= 2000):
            errors.append(
                f"  settings['dem']['dim'] = {dim!r} must be between 1 and 2000")

        # Non-negative floats
        for key, src, group_key in (
            ("water_scale", d, "dem"),
        ):
            val = src.get(key)
            if val is not None and (not isinstance(val, (int, float)) or val < 0):
                errors.append(
                    f"  settings['{group_key}']['{key}'] = {val!r} must be a non-negative number")

        # dim: integer ≥1
        dd = w.get("dim")
        if dd is not None and (not isinstance(dd, int) or dd < 1):
            errors.append(
                f"  settings['water']['dim'] = {dd!r} must be an integer ≥ 1")

        # Integer constraints
        for key in ("split_rows", "split_cols"):
            val = sp.get(key)
            if val is not None and (not isinstance(val, int) or val < 1):
                errors.append(
                    f"  settings['split']['{key}'] = {val!r} must be an integer ≥ 1")

    def _validate_bool_flags(self, errors: list) -> None:
        """Validate boolean setting flags."""
        p = self.settings["projection"]
        d = self.settings["dem"]
        e = self.settings["export"]
        c = self.settings["city"]

        for key, src, group_key in (
            ("maintain_dimensions", p,  "projection"),
            ("clip_valid_region",  p,  "projection"),
            ("subtract_water",     d,  "dem"),
            ("show_sat",           d,  "dem"),
            ("sea_level_cap",      e,  "export"),
            ("engrave_label",      e,  "export"),
            ("contours",           e,  "export"),
            ("simplify_terrain",   c,  "city"),
        ):
            val = src.get(key)
            if val is not None and not isinstance(val, bool):
                errors.append(
                    f"  settings['{group_key}']['{key}'] = {val!r} must be True or False")

    def _validate_list_layers(self, errors: list) -> None:
        """Validate city layers list."""
        c = self.settings["city"]
        layers = c.get("layers")
        # The layers /api/cities can fetch: city2stl/fetch.py::_layer_jobs
        # (tests/test_session_layers.py keeps the two in step).
        _valid_layers = set(CITY_LAYERS)

        if layers is not None:
            if not isinstance(layers, list):
                errors.append(
                    f"  settings['city']['layers'] = {layers!r} must be a list")
            else:
                bad = [x for x in layers if x not in _valid_layers]
                if bad:
                    errors.append(f"  settings['city']['layers'] contains unknown layers: {bad}. "
                                  f"Valid: {sorted(_valid_layers)}")

    # ------------------------------------------------------------------ #
    # Settings display                                                      #
    # ------------------------------------------------------------------ #

    def settings_table(self) -> None:
        """Display current settings grouped by category."""
        for group, vals in self.settings.items():
            if not isinstance(vals, dict):
                print(f"── {group} ── (unexpected value: {vals!r})")  # noqa: T201 - settings_table prints by design
                continue
            print(f"── {group} ──")  # noqa: T201 - settings_table prints by design
            from IPython.display import display  # notebook-only; ~1 s to import
            display(pd.DataFrame(
                {"value": {k: str(v) if isinstance(
                    v, (list, dict)) else v for k, v in vals.items()}}
            ))

    def _validate_settings(self) -> None:
        """Raise ValueError for invalid settings; print warnings for soft issues."""
        import warnings
        v = self.settings["view"]
        errors = []

        # Delegate to focused validation methods
        self._validate_enum_settings(errors)
        self._validate_numeric_ranges(errors)
        self._validate_bool_flags(errors)
        self._validate_list_layers(errors)

        # Colormap (soft warning — any matplotlib name is technically valid)
        cm = v.get("colormap")
        if cm is not None and cm not in _KNOWN_COLORMAPS:
            warnings.warn(
                f"settings['view']['colormap'] = {cm!r} is not in the known list "
                f"{sorted(_KNOWN_COLORMAPS)}. It will work if it is a valid "
                f"matplotlib colormap name, but may not render correctly in the UI.",
                stacklevel=3,
            )

        if errors:
            raise ValueError("Invalid settings:\n" + "\n".join(errors))
