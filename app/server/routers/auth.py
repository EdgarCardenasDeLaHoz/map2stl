"""
routers/auth.py — /api/auth/* endpoints for service authentication status and key management.
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Body
from fastapi.responses import JSONResponse

from app.api_models.auth import (
    AuthStatus,
    EarthEngineAuthDone,
    EarthEngineAuthUrl,
    FolderPicked,
    KeySaved,
    TileStoreRejected,
    TileStoreStatus,
)

# config.json lives at the map2stl root (tile_store.CONFIG_PATH); every write goes
# through tile_store.update_config, the one locked, atomic writer.
from app.api_models.errors import ApiError
from app.server.core.dem import tile_store
from app.server.core.validation import run_sync
from city2stl.height.service import set_opentopo_api_key
from geo2stl import opentopo

logger = logging.getLogger(__name__)
router = APIRouter(tags=["auth"])
_ERR = {"model": ApiError}


def _apply_opentopo_key(key: str) -> bool:
    """Make a newly saved OpenTopography key live without a server restart.

    ``geo2stl.opentopo`` holds the key the DEM downloads use; the height
    providers and ``config.OPENTOPO_API_KEY`` (read by the status endpoints)
    keep their own copies. Returns True once the geo2stl key is set.
    """
    opentopo.set_api_key(key)
    try:
        from app.server import config as _config  # lazy: optional app.server
        _config.OPENTOPO_API_KEY = key
    except ImportError as exc:  # pragma: no cover - defensive
        logger.warning("Could not rebind config.OPENTOPO_API_KEY: %s", exc)
    set_opentopo_api_key(key)
    return True


def _check_earth_engine() -> dict:
    try:
        # Route through the memoized initializer (geo2stl/sat2stl.py) so
        # polling /api/auth/status doesn't itself pay the ~3-4s EE-init tax
        # on every call when EE isn't authenticated.
        from geo2stl.sat2stl import initialize_earth_engine  # lazy: optional geo2stl.sat2stl
        initialize_earth_engine()
        return {"authenticated": True, "error": None}
    except Exception as exc:  # noqa: BLE001 reason: a status probe: any failure of the Earth Engine client is the status text
        msg = str(exc)
        if "Please authorize" in msg or "credentials" in msg.lower() or "authenticate" in msg.lower():
            return {"authenticated": False, "error": "Not authenticated"}
        return {"authenticated": False, "error": msg}


def _check_opentopo() -> dict:
    from app.server.config import OPENTOPO_API_KEY  # lazy: patched test_routes_auth.py
    has_key = bool(OPENTOPO_API_KEY)
    return {"authenticated": has_key, "error": None if has_key else "No API key configured"}


@router.get("/api/auth/status", responses={200: {"model": AuthStatus}})
async def auth_status():
    """Return authentication status for all external services."""
    # initialize_earth_engine() can block for seconds: keep it off the event loop.
    earth_engine = await asyncio.to_thread(_check_earth_engine)
    return JSONResponse(content={
        "earth_engine": earth_engine,
        "opentopo": _check_opentopo(),
    })


@router.post("/api/auth/opentopo-key",
             responses={200: {"model": KeySaved}, 400: _ERR, 500: _ERR, 503: _ERR})
async def save_opentopo_key(body: dict = Body(...)):
    """Save an OpenTopography API key to config.json."""
    key = (body.get("key") or "").strip()
    if not key:
        return JSONResponse(status_code=400, content={"error": "Key must not be empty"})

    try:
        await asyncio.to_thread(tile_store.update_config, {"opentopo_api_key": key})
        logger.info("OpenTopography API key saved to config.json")

        # Apply immediately to the running process so the user doesn't have to
        # restart the server (geo2stl.opentopo, config and the height providers).
        applied = _apply_opentopo_key(key)
        return JSONResponse(content={"ok": True, "applied": applied})
    except OSError as exc:   # an unreadable config.json raises ConfigUnreadableError (503, the handler)
        logger.error("Failed to save OpenTopography key: %s", exc)
        return JSONResponse(status_code=500, content={"error": str(exc)})


@router.get("/api/auth/tile-store", responses={200: {"model": TileStoreStatus}})
async def get_tile_store():
    """Report where the local SRTM/GEBCO tiles are, and whether any are there.

    The `local` DEM source degrades silently when its folder is missing — the
    fetch returns zeros and the map goes flat — so the state of the folder is
    surfaced next to the API keys rather than left to be inferred.
    """
    return JSONResponse(content=tile_store.status())


@router.post("/api/auth/tile-store",
             responses={200: {"model": TileStoreStatus}, 400: {"model": TileStoreRejected}, 500: _ERR, 503: _ERR})
async def save_tile_store(body: dict = Body(...)):
    """Point `ocean_root` at a folder of .tif tiles.

    Rejected unless the folder exists and holds at least one tile, so a typo
    cannot replace a working store with a broken one.
    """
    path = (body.get("path") or "").strip()
    if not path:
        return JSONResponse(status_code=400, content={"error": "Path must not be empty"})

    try:
        result = await asyncio.to_thread(tile_store.set_path, path)
    except OSError as exc:   # an unreadable config.json raises ConfigUnreadableError (503, the handler)
        logger.error("Failed to save the tile store path: %s", exc)
        return JSONResponse(status_code=500, content={"error": str(exc)})

    if not result.get("saved"):
        return JSONResponse(status_code=400, content=result)
    return JSONResponse(content=result)


@router.post("/api/auth/tile-store/browse",
             responses={200: {"model": FolderPicked}, 500: _ERR, 501: {"model": FolderPicked}})
async def browse_tile_store():
    """Open a native folder picker on the machine running the server.

    A browser cannot report an absolute filesystem path, so the dialog has to be
    raised server-side; that is only meaningful because this is a localhost
    desktop app. The dialog blocks until the user answers it, so it runs in the
    executor rather than on the event loop.
    """

    try:
        result = await run_sync(tile_store.pick_folder)
    except Exception as exc:  # noqa: BLE001 reason: tkinter raises assorted types (TclError, ImportError, RuntimeError); the dialog is optional, answers 500
        logger.error("Folder picker failed: %s", exc)
        return JSONResponse(status_code=500, content={"error": str(exc)})

    if not result.get("supported"):
        # 501: the server has no display, so the user must type the path instead.
        return JSONResponse(status_code=501, content=result)
    return JSONResponse(content=result)


# ---------------------------------------------------------------------------
# Earth Engine OAuth flow — server-triggered, no CLI required.
#
# Google's EE OAuth ("notebook" mode) is designed for exactly this shape: the
# server has no browser of its own, so it hands the user a Google-hosted URL
# to open themselves; Google shows a one-time code; the user pastes that code
# back into the app, and the server exchanges it for a refresh token which it
# writes to disk (~/.config/earthengine/credentials). No local callback
# server or port is needed for this mode — see ee.oauth.Flow.
# ---------------------------------------------------------------------------

# Holds the in-progress Flow between /start and /complete. Single-user desktop
# app, so a module-level slot (not a session store) is enough — a new /start
# call simply replaces any abandoned prior attempt.
_ee_auth_flow = None


@router.post("/api/auth/earth-engine/start", responses={200: {"model": EarthEngineAuthUrl}, 500: _ERR})
async def start_earth_engine_auth():
    """Begin the Earth Engine OAuth flow: return a URL for the user to open.

    The user opens `auth_url` in their own browser, signs in / approves
    access, and is shown a one-time code to paste back into
    /api/auth/earth-engine/complete.
    """
    global _ee_auth_flow
    try:
        import ee.oauth as oauth
        _ee_auth_flow = oauth.Flow(auth_mode="notebook")
        return JSONResponse(content={"auth_url": _ee_auth_flow.auth_url})
    except Exception as exc:  # noqa: BLE001 reason: the Earth Engine client raises its own types; answers 500 with its message
        logger.error("Failed to start Earth Engine auth flow: %s", exc)
        return JSONResponse(status_code=500, content={"error": str(exc)})


@router.post("/api/auth/earth-engine/complete",
             responses={200: {"model": EarthEngineAuthDone}, 400: _ERR})
async def complete_earth_engine_auth(body: dict = Body(...)):
    """Exchange the pasted authorization code for credentials and save them."""
    global _ee_auth_flow
    code = (body.get("code") or "").strip()
    if not code:
        return JSONResponse(status_code=400, content={"error": "Code must not be empty"})
    if _ee_auth_flow is None:
        return JSONResponse(
            status_code=400,
            content={"error": "No authentication in progress — click Start again."},
        )

    try:
        await asyncio.to_thread(_ee_auth_flow.save_code, code)
        _ee_auth_flow = None

        from geo2stl.sat2stl import (
            reset_earth_engine_status_cache,  # lazy: optional geo2stl.sat2stl
        )
        reset_earth_engine_status_cache()

        # Confirm it actually works before telling the client "authenticated".
        status = await asyncio.to_thread(_check_earth_engine)
        return JSONResponse(content={"ok": bool(status["authenticated"]), "error": status["error"]})
    except Exception as exc:  # noqa: BLE001 reason: the Earth Engine client raises its own types; answers 400 with its message (a bad code)
        logger.error("Failed to complete Earth Engine auth: %s", exc)
        return JSONResponse(status_code=400, content={"error": str(exc)})
