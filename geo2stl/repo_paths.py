"""Where the checkout's top-level folders are, found by search rather than by counting parents.

Modules that reach the repository root or the skyline folder from their own location used to count
``parents[n]``, which breaks silently whenever a file or package moves. ``repo_root`` walks upward to
the folder holding ``pyproject.toml``; ``skyline_dir`` is where the skyline package's ``runs/`` and
``sites/`` live.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def repo_root() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").is_file():
            return parent
    return here.parents[1]


def skyline_dir() -> Path:
    """The skyline package folder (holds ``runs/``, ``sites/``, ``data/``)."""
    return repo_root() / "skyline"
