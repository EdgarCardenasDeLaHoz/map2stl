"""Typed registry of the library's ``MAP2STL_*`` environment variables (F-CONFIG step 1).

One :class:`Var` row per variable (name, aliases, field, parse rule, default, owner, doc) and
one frozen :class:`LibrarySettings` snapshot. Each parser keeps the truthiness of the reader
it replaces, so moving a reader here changes no behaviour. :func:`current` re-reads the
environment whenever a registered name changed, so call-time readers still see a changed
environment; import-time constants stay import-time. Stdlib only; ``app`` composes this
module (``app/server/settings.py``), never the other way round.
"""

from __future__ import annotations

import contextlib
import dataclasses
import os
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_OFF_WORDS = ("0", "false", "off", "no")
_ON_WORDS = {"1", "true", "yes", "on"}


def _path(raw: str) -> Path | None:
    """A non-empty value is a path (no ``~`` expansion: callers that expanded still do)."""
    return Path(raw) if raw else None


def _text(raw: str) -> str | None:
    return raw or None


def _path_list(raw: str) -> tuple[Path, ...]:
    """``os.pathsep``-separated paths, blanks dropped (``MAP2STL_GCODE_DIRS``)."""
    raw = raw.strip()
    return tuple(Path(p) for p in raw.split(os.pathsep) if p.strip()) if raw else ()


def _int(raw: str) -> int | None:
    try:
        return int(raw.strip())
    except ValueError:
        return None


def _flag_eq1(raw: str) -> bool:
    """``== "1"`` exactly (``MAP2STL_TEST_MODE``, ``MAP2STL_SKIP_RESOURCE_WAIT``)."""
    return raw == "1"


def _flag_on_words(raw: str) -> bool:
    """On for 1/true/yes/on, any case, stripped (``MAP2STL_OFFLINE``)."""
    return raw.strip().lower() in _ON_WORDS


def _flag_not_off(raw: str) -> bool:
    """On unless 0/false/off/no, any case, stripped (``MAP2STL_CITY_CACHE``)."""
    return raw.strip().lower() not in _OFF_WORDS


def _flag_is_off(raw: str) -> bool:
    """True only for the word ``off``, any case, not stripped (``MAP2STL_GPU_LOCK``)."""
    return raw.lower() == "off"


#: Parse rules by registry name.
PARSERS: dict[str, Callable[[str], Any]] = {
    "path": _path,
    "str": _text,
    "path_list": _path_list,
    "int": _int,
    "flag_eq1": _flag_eq1,
    "flag_on_words": _flag_on_words,
    "flag_not_off": _flag_not_off,
    "flag_is_off": _flag_is_off,
}


@dataclass(frozen=True)
class Var:
    """One environment variable: where it is read, how it parses, what it means."""

    name: str
    field: str
    parse: str
    default: Any
    owner: str
    doc: str
    aliases: tuple[str, ...] = ()

    @property
    def names(self) -> tuple[str, ...]:
        return (self.name, *self.aliases)

    def read(self, env: Any = None) -> Any:
        """Parsed value: first non-empty of the name and its aliases, else the default.

        An unset or empty name falls through to the next alias (the ``a or b`` the readers
        used); a flag whose only name is set but empty parses the empty string.
        """
        env = os.environ if env is None else env
        raw = None
        for n in self.names:
            v = env.get(n)
            if v:
                raw = v
                break
        if raw is None:
            if self.parse.startswith("flag"):
                raw = env.get(self.name)
                if raw is None:
                    return self.default
            else:
                return self.default
        return PARSERS[self.parse](raw)


LIBRARY_VARS: tuple[Var, ...] = (
    Var("MAP2STL_CACHE", "cache", "path", None, "geo2stl",
        "Cache root (import time).", aliases=("STRM2STL_CACHE",)),
    Var("MAP2STL_IMAGES", "images", "str", None, "geo2stl", "Image cache directory."),
    Var("MAP2STL_OFFLINE", "offline", "flag_on_words", False, "geo2stl",
        "Refuse every network call (1/true/yes/on)."),
    Var("MAP2STL_NET_USAGE_FILE", "net_usage_file", "str", None, "geo2stl",
        "Network usage ledger file."),
    Var("MAP2STL_GOOGLE_USAGE_FILE", "google_usage_file", "str", None, "geo2stl",
        "Google usage ledger file."),
    Var("MAP2STL_TEST_MODE", "test_mode", "flag_eq1", False, "geo2stl",
        "Deterministic fast responses, no network (exactly 1)."),
    Var("MAP2STL_CITY_CACHE", "city_cache", "flag_not_off", True, "city2stl",
        "City model cache; 0/false/off/no disables."),
    Var("MAP2STL_GPU_LOCK", "gpu_lock_off", "flag_is_off", False, "city2stl",
        "The word off disables the GPU lock."),
    Var("MAP2STL_SKIP_RESOURCE_WAIT", "skip_resource_wait", "flag_eq1", False, "city2stl",
        "Skip the RAM/GPU waits (exactly 1)."),
    Var("MAP2STL_SKYLINE_REPORTS", "skyline_reports", "path", None, "city2stl",
        "Region report folder (first choice)."),
    Var("MAP2STL_REGION_REPORTS_DIR", "region_reports_dir", "path", None, "city2stl",
        "Region report folder (second choice)."),
    Var("STRM_H5_ROOT", "h5_root", "str", None, "geo2stl",
        "Folder holding strm_data.h5 (import time)."),
    Var("MAP2STL_PHOTO_ANNOTATIONS_DIR", "photo_annotations_dir", "path", None, "city2stl",
        "Photo annotation folder."),
)


@dataclass(frozen=True)
class LibrarySettings:
    """Snapshot of the library variables; field names are the ``Var.field`` values."""

    cache: Path | None = None
    images: str | None = None
    offline: bool = False
    net_usage_file: str | None = None
    google_usage_file: str | None = None
    test_mode: bool = False
    city_cache: bool = True
    gpu_lock_off: bool = False
    skip_resource_wait: bool = False
    skyline_reports: Path | None = None
    region_reports_dir: Path | None = None
    photo_annotations_dir: Path | None = None
    h5_root: str | None = None


_lock = threading.Lock()
_cached: tuple[tuple, LibrarySettings] | None = None
_override: dict[str, Any] = {}


def env_key(vars_: tuple[Var, ...]) -> tuple:
    return tuple(os.environ.get(n) for v in vars_ for n in v.names)


def build(vars_: tuple[Var, ...] = LIBRARY_VARS) -> LibrarySettings:
    """Read the environment now, ignoring the cache and any override."""
    return LibrarySettings(**{v.field: v.read() for v in vars_})


def current() -> LibrarySettings:
    """The settings for the environment as it is now (override fields win)."""
    global _cached
    key = env_key(LIBRARY_VARS)
    with _lock:
        if _cached is None or _cached[0] != key:
            _cached = (key, build())
        base = _cached[1]
        ov = dict(_override)
    return dataclasses.replace(base, **ov) if ov else base


@contextlib.contextmanager
def override(**fields: Any) -> Iterator[None]:
    """Test-only: force fields for every thread until the block ends.

    A single global slot, not a contextvar: settings are read from worker threads a
    contextvar would not reach.
    """
    unknown = set(fields) - {f.name for f in dataclasses.fields(LibrarySettings)}
    if unknown:
        raise TypeError(f"unknown settings field(s): {sorted(unknown)}")
    with _lock:
        saved = dict(_override)
        _override.update(fields)
    try:
        yield
    finally:
        with _lock:
            _override.clear()
            _override.update(saved)
