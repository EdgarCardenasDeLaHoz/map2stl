"""Guard for the test layout (F-TESTLAYOUT): tests live in tests/test_<package>/, not flat.

Under pytest's default ``prepend`` import mode each folder without an ``__init__.py`` goes on
``sys.path`` and its test files import by basename, so a basename must be unique; and a folder
under ``tests/`` named like an importable package would shadow that package.
"""

from collections import defaultdict
from pathlib import Path

TESTS = Path(__file__).resolve().parent

# Repo-wide guards that may stay flat in tests/. A plan that adds another flat guard adds its
# name here in the same commit. Names need not exist yet.
ROOT_ALLOWED = (
    "test_layout.py",
    "test_network_guard.py",
    "test_net_guard.py",
    "test_source_quality.py",
    "test_import_rules.py",
    "test_bbox_conventions.py",
    "test_audit_broad_except.py",
    "test_settings_guard.py",
    "test_settings_doc.py",
    "test_core_layout.py",
    "test_cache_table_doc.py",
)

# Top-level importable names a folder under tests/ must not take.
FORBIDDEN_DIRS = {
    "app", "geo2stl", "city2stl", "skyline", "photo_label", "tools", "session", "server",
    "numpy2stl", "scripts", "tests",
}

# Folders that are not collected as plain test folders (own conventions).
SKIP_DIRS = {"__pycache__", "node_modules"}


def _dirs():
    return [p for p in TESTS.rglob("*") if p.is_dir() and not (SKIP_DIRS & set(p.parts))]


def test_no_flat_tests_outside_allow_list():
    flat = sorted(p.name for p in TESTS.glob("test_*.py") if p.name not in ROOT_ALLOWED)
    assert not flat, f"move into tests/test_<package>/ (geo2stl, city2stl, skyline, photo_label, server, session, tools): {flat}"


def test_no_folder_shadows_a_package():
    bad = sorted(str(p.relative_to(TESTS)) for p in _dirs() if p.name in FORBIDDEN_DIRS)
    assert not bad, f"folders named like importable packages shadow them; use test_<name>: {bad}"


def test_no_tests_init_py():
    assert not (TESTS / "__init__.py").exists(), "tests/__init__.py would collide with ../numpy2stl/tests"


def test_test_basenames_are_unique():
    """Only folders without ``__init__.py`` import by bare basename; packages (e2e, test_height) are exempt."""
    seen = defaultdict(list)
    for p in TESTS.rglob("test_*.py"):
        if SKIP_DIRS & set(p.parts):
            continue
        if any((a / "__init__.py").exists() for a in p.parents if TESTS in a.parents or a == TESTS):
            continue
        seen[p.name].append(str(p.relative_to(TESTS)))
    dup = {k: v for k, v in seen.items() if len(v) > 1}
    assert not dup, f"duplicate test basenames: {dup}"
