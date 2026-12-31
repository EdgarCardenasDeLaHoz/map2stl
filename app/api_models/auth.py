"""Response models of ``/api/auth/*`` (service status, API keys, the local tile store)."""

from __future__ import annotations

from app.api_models.base import ApiModel
from app.api_models.errors import Problem


class ServiceStatus(ApiModel):
    authenticated: bool
    error: str | None = None


class AuthStatus(ApiModel):
    """``GET /api/auth/status``."""

    earth_engine: ServiceStatus
    opentopo: ServiceStatus


class KeySaved(ApiModel):
    """``POST /api/auth/opentopo-key``."""

    ok: bool
    applied: bool


class TileStoreStatus(ApiModel):
    """``GET /api/auth/tile-store``, and ``POST`` (which adds ``saved``)."""

    path: str | None = None
    exists: bool
    tile_count: int
    available: bool
    note: str
    saved: bool | None = None


class TileStoreRejected(Problem):
    """``POST /api/auth/tile-store`` answering 400: the folder was not saved."""

    saved: bool


class FolderPicked(ApiModel):
    """``POST /api/auth/tile-store/browse``: ``supported`` is false (501) on a machine with no display."""

    supported: bool
    path: str | None = None
    error: str | None = None


class EarthEngineAuthUrl(ApiModel):
    """``POST /api/auth/earth-engine/start``."""

    auth_url: str


class EarthEngineAuthDone(ApiModel):
    """``POST /api/auth/earth-engine/complete``."""

    ok: bool
    error: str | None = None
