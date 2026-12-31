"""Typed registry of the app's ``MAP2STL_*`` environment variables (F-CONFIG step 2).

Composes :class:`geo2stl.settings.LibrarySettings` (``AppSettings.library``) and adds the
variables only the app reads. Same rules as the library registry: each parser keeps the
reader's current truthiness, :func:`current` re-reads when a registered name changed.
"""

from __future__ import annotations

import contextlib
import dataclasses
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from geo2stl import settings as _lib
from geo2stl.settings import Var

APP_VARS: tuple[Var, ...] = (
    Var("MAP2STL_MICROPOLITAN_DIR", "micropolitan_dir", "str", None, "app",
        "Micropolitan STL folder, relative to the project root (import time).",
        aliases=("STRM2STL_MICROPOLITAN_DIR",)),
    Var("STRM_H5_ROOT", "h5_root", "str", None, "app",
        "Folder holding strm_data.h5 (import time)."),
    Var("MAP2STL_DB_PATH", "db_path", "path", None, "app", "SQLite database (import time)."),
    Var("MAP2STL_BENCHMARK_SCORES_DIR", "benchmark_scores_dir", "str", None, "app",
        "Benchmark score folder."),
    Var("MAP2STL_CURA_DIR", "cura_dir", "str", None, "app", "Cura install folder."),
    Var("MAP2STL_GCODE_DIRS", "gcode_dirs", "path_list", (), "app",
        "Tile folders, os.pathsep-separated."),
    Var("MAP2STL_PRINTED_DIRS", "printed_dirs", "path_list", (), "app",
        "Printed-model folders, os.pathsep-separated."),
    Var("MAP2STL_REGISTRATION_REPORT_ROOTS", "registration_report_roots", "str", None, "app",
        "name=path;name=path report roots.",
        aliases=("STRM2STL_REGISTRATION_REPORT_ROOTS",)),
    Var("MAP2STL_PHOTO_REGIONS_FILE", "photo_regions_file", "path", None, "app",
        "Photo regions file."),
    Var("MAP2STL_USAGE_DIR", "usage_dir", "str", None, "app", "Usage ledger folder."),
    Var("MAP2STL_USAGE_LOG", "usage_log", "flag_not_off", True, "app",
        "Usage logging; 0/false/off/no disables."),
    Var("MAP2STL_CACHE_PRUNE", "cache_prune", "str", None, "app",
        "Startup cache prune switch (raw text; the startup function parses it)."),
    Var("MAP2STL_NO_CACHE_MAINTENANCE", "no_cache_maintenance", "str", None, "app",
        "Skip startup cache maintenance (raw text; the startup function parses it)."),
)


@dataclass(frozen=True)
class AppSettings:
    """App variables plus the library snapshot."""

    library: _lib.LibrarySettings = field(default_factory=_lib.LibrarySettings)
    micropolitan_dir: str | None = None
    h5_root: str | None = None
    db_path: Path | None = None
    benchmark_scores_dir: str | None = None
    cura_dir: str | None = None
    gcode_dirs: tuple[Path, ...] = ()
    printed_dirs: tuple[Path, ...] = ()
    registration_report_roots: str | None = None
    photo_regions_file: Path | None = None
    usage_dir: str | None = None
    usage_log: bool = True
    cache_prune: str | None = None
    no_cache_maintenance: str | None = None

    @property
    def test_mode(self) -> bool:
        return self.library.test_mode


_lock = threading.Lock()
_cached: tuple[tuple, AppSettings] | None = None
_override: dict[str, Any] = {}


def current() -> AppSettings:
    """App settings for the environment as it is now (override fields win)."""
    global _cached
    key = _lib.env_key(APP_VARS)
    with _lock:
        if _cached is None or _cached[0] != key:
            _cached = (key, AppSettings(library=_lib.current(),
                                        **{v.field: v.read() for v in APP_VARS}))
        base = _cached[1]
        ov = dict(_override)
    # The library snapshot is cheap to refresh and carries its own override slot.
    base = dataclasses.replace(base, library=_lib.current())
    own = {k: v for k, v in ov.items() if k != "library"}
    return dataclasses.replace(base, **own) if own else base


@contextlib.contextmanager
def override(**fields: Any) -> Iterator[None]:
    """Test-only: app fields set here, library fields (``test_mode`` ...) forwarded to
    :func:`geo2stl.settings.override`."""
    app_names = {f.name for f in dataclasses.fields(AppSettings)} - {"library"}
    app_f = {k: v for k, v in fields.items() if k in app_names}
    lib_f = {k: v for k, v in fields.items() if k not in app_names}
    with contextlib.ExitStack() as stack:
        stack.enter_context(_lib.override(**lib_f))
        with _lock:
            saved = dict(_override)
            _override.update(app_f)
        stack.callback(_restore, saved)
        yield


def _restore(saved: dict[str, Any]) -> None:
    with _lock:
        _override.clear()
        _override.update(saved)
