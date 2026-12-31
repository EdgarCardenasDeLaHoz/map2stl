"""``TerrainSession`` mixin: server settings and region selection. Part of ``app.session.terrain_session`` (split by concern); the class is assembled there."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import pandas as pd

from app.api_models.regions import RegionList, RegionSaved, RegionSettings
from app.api_models.settings import AllSettings

from ._constants import (
    default_settings,
    valid_dem_sources,
)

if TYPE_CHECKING:
    from ..terrain_session import TerrainSession

logger = logging.getLogger("app.session.terrain_session")


class _RegionsMixin:
    """Methods of ``TerrainSession``: server settings and region selection."""

    # ------------------------------------------------------------------ #
    # Region selection                                                      #
    # ------------------------------------------------------------------ #

    def server_settings(self) -> dict:
        """GET /api/settings — return server-authoritative configuration.

        Fetches all available configuration at once: projections, colormaps, and datasets.
        This is the convenience endpoint for SDK initialization; fine-grained clients
        can use the individual endpoints (/api/settings/projections, etc.) instead.
        """
        data = self._api_request("get", "/api/settings", timeout=10, model=AllSettings)
        logger.info(f"Projections  : {[p['id'] for p in data.get('projections', [])]}")
        logger.info(f"Colormaps    : {[c['id'] for c in data.get('colormaps', [])]}")
        logger.info(f"Datasets     : {[d['id'] for d in data.get('datasets', [])]}")
        return data

    def regions(self, filter_col: str | None = None,
                filter_val: str | None = None) -> pd.DataFrame:
        """GET /api/regions — list saved regions as a DataFrame.

        Use this before select() when the notebook needs to discover available
        region names or filter the catalog by metadata.
        """
        raw = self._api_request("get", "/api/regions", model=RegionList)["regions"]
        df = pd.DataFrame([{
            "name":      r["name"],
            "continent": r.get("continent"),
            "source":    r.get("source"),
            "city":      r.get("city"),
            "north": r["north"], "south": r["south"],
            "east":  r["east"],  "west":  r["west"],
        } for r in raw])
        if filter_col and filter_val:
            df = df[df[filter_col] == filter_val].reset_index(drop=True)
        from IPython.display import display  # notebook-only; ~1 s to import
        display(df)
        logger.info("Showing %d regions", len(df))
        return df

    def select(self, name: str) -> TerrainSession:
        """Select a region by name and hydrate bbox plus saved settings.

        Reads the region list from GET /api/regions and then loads persisted
        panel settings from GET /api/regions/{name}/settings. A region with no saved
        settings gets the defaults; a failed settings request raises (``RuntimeError``)
        instead of silently reverting the region to defaults (PA-17), and the session
        keeps its previous region.
        """
        raw = self._api_request("get", "/api/regions", model=RegionList)["regions"]
        region = next((r for r in raw if r["name"] == name), None)
        if region is None:
            raise ValueError(f"Region '{name}' not found")
        bbox = {k: region[k] for k in ("north", "south", "east", "west")}
        saved = self._saved_region_settings(name)

        self.region_name = name
        self.bbox = bbox
        self.settings = default_settings(self._base)
        # Overlay saved region settings.
        # Supports both the new grouped dict ({"dem": {...}, "view": {...}, ...})
        # and the legacy flat dict ({"dim": 800, "colormap": "terrain", ...}).
        if saved:
            first_val = next(iter(saved.values()), None)
            if isinstance(first_val, dict):
                # Grouped format — merge each group into self.settings
                for group, group_vals in saved.items():
                    if group in self.settings and isinstance(group_vals, dict):
                        self.settings[group].update(group_vals)
            else:
                # Legacy flat format — find the group by key name
                for api_key, val in saved.items():
                    for group in self.settings:
                        if api_key in self.settings[group]:
                            self.settings[group][api_key] = val
                            break

        self.dem_source_note = None
        stale = self.settings["dem"].get("dem_source")
        if stale and stale not in valid_dem_sources():
            default = default_settings(self._base)["dem"]["dem_source"]
            self.settings["dem"]["dem_source"] = default
            self.dem_source_note = (
                f"The saved DEM source {stale!r} no longer exists; using {default} instead.")
            logger.warning(f"Region '{name}': {self.dem_source_note}")

        logger.info(f"Region : {name}")
        logger.info(f"BBox   : {self.bbox}")
        return self

    def _saved_region_settings(self, name: str) -> dict:
        """The region's saved panel settings (``{}`` when none are saved).

        The server answers ``{"settings": {}}`` for a region with no saved settings; a 404
        (an older server without the route) means the same. Anything else - the server
        unreachable, a 500 - raises, naming the region.
        """
        try:
            resp = self._api_request("get", f"/api/regions/{name}/settings", model=RegionSettings)
        except Exception as exc:  # requests / httpx HTTP errors, connection errors
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status == 404:
                return {}
            raise RuntimeError(
                f"Could not load saved settings for region '{name}': {exc}") from exc
        return resp.get("settings") or {}

    def create_region(self, name: str, north: float, south: float,
                      east: float, west: float,
                      description: str | None = None,
                      continent: str | None = None,
                      source: str | None = None) -> TerrainSession:
        """POST /api/regions — create a new named region in the database.

        Also selects the new region (sets self.region_name and self.bbox).
        """
        self.region_name = name
        self.bbox = {"north": north, "south": south,
                     "east": east, "west": west}

        payload = self._build_region_payload(name, north, south, east, west,
                                             description=description,
                                             continent=continent,
                                             source=source)
        self._api_request("post", "/api/regions", json=payload, model=RegionSaved)
        logger.info(f"Created region: {name}")
        return self

    def update_region(self, north: float | None = None, south: float | None = None,
                      east: float | None = None, west: float | None = None,
                      description: str | None = None,
                      continent: str | None = None,
                      source: str | None = None) -> TerrainSession:
        """PUT /api/regions/{name} — update the current region's metadata or bbox.

        Any argument left as None keeps the existing value from self.bbox.
        """
        if not self.region_name:
            raise RuntimeError("Call select() or create_region() first")

        payload = self._build_region_payload(None, north, south, east, west,
                                             description=description,
                                             continent=continent,
                                             source=source)
        self._api_request(
            "put", f"/api/regions/{self.region_name}", json=payload, model=RegionSaved)

        # Reflect bbox changes locally
        self.bbox = {
            "north": payload["north"], "south": payload["south"],
            "east":  payload["east"],  "west":  payload["west"],
        }
        logger.info(f"Updated region: {self.region_name}")
        return self

    def delete_region(self, name: str | None = None) -> TerrainSession:
        """DELETE /api/regions/{name} — remove a region from the database.

        Defaults to the currently selected region. Clears selection if it
        matches the deleted region.
        """
        target = name or self.region_name
        if not target:
            raise RuntimeError("Provide a region name or call select() first")
        self._api_request("delete", f"/api/regions/{target}")
        logger.info(f"Deleted region: {target}")
        if target == self.region_name:
            self.region_name = None
            self.bbox = {}
        return self

    def save_settings(self) -> TerrainSession:
        """PUT /api/regions/{name}/settings — persist current settings to the database.

        Sends the full grouped settings dict (dem, projection, view, water,
        satellite, city, export, split, hydrology) as a JSON blob.  On next
        select() the same grouped dict is read back and merged into self.settings.
        """
        if not self.region_name:
            raise RuntimeError("Call select() or create_region() first")

        payload = self._extract_flat_settings()
        self._api_request(
            "put", f"/api/regions/{self.region_name}/settings", json=payload)
        logger.info(f"Settings saved for: {self.region_name}")
        return self
