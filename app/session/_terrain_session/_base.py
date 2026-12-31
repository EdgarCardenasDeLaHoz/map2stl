"""``TerrainSession`` mixin: HTTP helpers and request payloads. Part of ``app.session.terrain_session`` (split by concern); the class is assembled there."""

from __future__ import annotations

import logging
import warnings
from typing import TYPE_CHECKING, Any

import matplotlib.pyplot as plt
import numpy as np
import requests
from pydantic import BaseModel, ValidationError

from ._constants import (
    _ALLOWED_HTTP_METHODS,
)

if TYPE_CHECKING:
    pass

logger = logging.getLogger("app.session.terrain_session")


def problem_message(response) -> str:
    """The message of an error response: ``detail`` of the problem details, else ``error``, else the text."""
    try:
        body = response.json()
    except ValueError:
        return response.text
    if isinstance(body, dict):
        for key in ("detail", "error"):
            if isinstance(body.get(key), str) and body[key]:
                return body[key]
    return response.text


class ResponseMismatchWarning(UserWarning):
    """A server response did not fit its ``app.api_models`` model (the SDK still returns it)."""


def _check(model: type[BaseModel], payload: Any, route: str = "") -> Any:
    """Validate *payload* against *model* and return it unchanged.

    A response that does not fit (a field missing, or of the wrong type) is logged and raised
    as a :class:`ResponseMismatchWarning`, naming *route*; it is never an error here (an older or
    newer server still works). ``tests/test_session/test_session_contract.py`` runs with that
    warning turned into an error.
    """
    try:
        model.model_validate(payload)
    except ValidationError as exc:
        first = exc.errors()[0]
        msg = (f"{route or model.__name__}: response does not match {model.__name__} "
               f"({exc.error_count()} problem(s); first: {'.'.join(map(str, first['loc']))}: {first['msg']})")
        logger.warning(msg)
        warnings.warn(msg, ResponseMismatchWarning, stacklevel=3)
    return payload


class _BaseMixin:
    """Methods of ``TerrainSession``: HTTP helpers and request payloads."""

    # ================================================================== #
    # ─────────────────────── Helper Methods ─────────────────────────── #
    # ================================================================== #

    def _send_request(self, method: str, endpoint: str, **kwargs):
        """Dispatch an HTTP request after validating the method name."""
        method_lc = method.strip().lower()
        if method_lc not in _ALLOWED_HTTP_METHODS:
            raise ValueError(
                f"Unsupported HTTP method '{method}'. "
                f"Allowed methods: {sorted(_ALLOWED_HTTP_METHODS)}"
            )

        url = f"{self._base}{endpoint}"
        request_fn = getattr(requests, method_lc)
        response = request_fn(url, **kwargs)
        return method_lc, response

    def _api_request(self, method: str, endpoint: str, **kwargs) -> dict:
        """Unified HTTP request with error handling.

        Parameters
        ----------
        method : str
            HTTP method: 'get', 'post', 'put', 'delete'
        endpoint : str
            API endpoint path (e.g., '/api/regions')
        model : pydantic model class, optional
            ``app.api_models`` model the response is checked against (a mismatch warns, see ``_check``)
        **kwargs
            Additional arguments passed to requests (params, json, timeout, etc.)

        Returns
        -------
        dict
            Parsed JSON response

        Raises
        ------
        HTTPError
            If response status is not OK
        """
        model = kwargs.pop("model", None)
        method_lc, r = self._send_request(method, endpoint, **kwargs)
        if not r.ok:
            message = problem_message(r)
            logger.warning(f"ERROR {r.status_code}: {message}")
            raise requests.HTTPError(f"{r.status_code} {r.reason} for {r.url}: {message}", response=r)
        if r.status_code == 204 or not r.content:      # a DELETE answers 204 with no body
            return {}
        try:
            data = r.json()
        except ValueError as exc:
            raise RuntimeError(
                f"Non-JSON response for {method_lc.upper()} {endpoint}"
            ) from exc
        if model is not None:
            _check(model, data, f"{method_lc.upper()} {endpoint}")
        return data

    def _api_request_raw(self, method: str, endpoint: str, **kwargs):
        """Unified HTTP request that returns the raw response object.

        Use this for endpoints that return binary data or when callers need
        direct access to headers/content or want to inspect specific status
        codes before raising.
        """
        _, response = self._send_request(method, endpoint, **kwargs)
        if not response.ok:
            logger.warning(f"ERROR {response.status_code}: {response.text}")
        return response

    def _ensure_bbox(self) -> None:
        """Raise if region not selected."""
        required = {"north", "south", "east", "west"}
        if not self.bbox or not required.issubset(self.bbox):
            raise RuntimeError(
                "Region bbox is not available. Run s.select(...) successfully before this operation. "
                "If the selection step failed, verify the API server is running on the expected port."
            )

    def _get_extent(self) -> list:
        """Return geographic extent as [west, east, south, north] for matplotlib."""
        return [self.bbox["west"], self.bbox["east"],
                self.bbox["south"], self.bbox["north"]]

    def _require_attribute(self, attr_name: str, method_name: str) -> None:
        """Raise RuntimeError if attribute is None."""
        if getattr(self, attr_name) is None:
            raise RuntimeError(f"Call {method_name}() first")

    def _extract_flat_settings(self) -> dict:
        """Return the full grouped settings dict for API persistence.

        Returns a deep copy of self.settings with None values stripped
        so the stored JSON stays clean.  The structure mirrors
        ``app.defaults.REGION_DEFAULTS`` (dem, projection, view, water,
        satellite, city, export, split, hydrology, ...).
        """
        import copy

        def _strip_none(obj):
            if isinstance(obj, dict):
                return {k: _strip_none(v) for k, v in obj.items() if v is not None}
            if isinstance(obj, list):
                return [_strip_none(i) for i in obj]
            return obj

        return _strip_none(copy.deepcopy(self.settings))

    def _build_region_payload(self,
                              name: str | None = None,
                              north: float | None = None,
                              south: float | None = None,
                              east: float | None = None,
                              west: float | None = None,
                              **metadata) -> dict:
        """Build region creation/update payload.

        Fills in bbox from current selection if not provided.
        Metadata keys are passed through as-is (description, continent, source).
        """
        return {
            "name":        name or self.region_name,
            "north":       north if north is not None else self.bbox.get("north"),
            "south":       south if south is not None else self.bbox.get("south"),
            "east":        east if east is not None else self.bbox.get("east"),
            "west":        west if west is not None else self.bbox.get("west"),
            **{k: v for k, v in metadata.items() if v is not None}
        }

    def _plot_geo_image(self,
                        arr: np.ndarray,
                        title: str,
                        cmap: str | None = None,
                        vmin: float | None = None,
                        vmax: float | None = None,
                        legend_handles: list | None = None,
                        figsize: tuple = (8, 8),
                        **imshow_kwargs) -> None:
        """Generic geographic extent image plotter with optional legend.

        Parameters
        ----------
        arr : ndarray
            Image array (2-D grayscale or 3-D RGB)
        title : str
            Plot title
        cmap : str, optional
            Matplotlib colormap (only used for 2-D arrays)
        vmin, vmax : float, optional
            Value range for colormap scaling
        legend_handles : list, optional
            List of matplotlib patches for legend
        figsize : tuple, optional
            Figure size (default (8, 8))
        **imshow_kwargs : dict
            Additional arguments passed to ax.imshow()
        """
        fig, ax = plt.subplots(figsize=figsize)
        extent = self._get_extent()

        ax.imshow(arr, origin="upper", extent=extent, aspect="equal",
                  cmap=cmap, vmin=vmin, vmax=vmax, **imshow_kwargs)
        ax.set_title(title)
        ax.axis("off")
        if legend_handles:
            ax.legend(handles=legend_handles, loc="lower right", fontsize=7,
                      framealpha=0.8, ncol=2)
        plt.tight_layout()
        plt.show()
