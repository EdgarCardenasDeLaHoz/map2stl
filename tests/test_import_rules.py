"""Repo-wide import rules (F-IMPORTS step 2a)."""

import ast
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

OWN_PACKAGES = ("app", "city2stl", "geo2stl", "skyline", "photo_label", "tools")
FIRST_PARTY = OWN_PACKAGES + ("numpy2stl",)
# skyline files are not checked as importers (F-IMPORTS Evidence: "skyline as importer excluded").
SKIP_IMPORTERS = ("skyline",)

# Shrink-only: (importer, owner module, private name) rows still owed a public name.
# numpy2stl rows go in step 3/4 (its own repo first).
ALLOWED: set[tuple[str, str, str]] = set()


def _is_private(name: str) -> bool:
    return name.startswith("_") and not (name.startswith("__") and name.endswith("__"))


def _package_dirs() -> dict[str, Path]:
    dirs = {name: ROOT / name for name in OWN_PACKAGES}
    spec = importlib.util.find_spec("numpy2stl")
    if spec and spec.submodule_search_locations:
        dirs["numpy2stl"] = Path(next(iter(spec.submodule_search_locations)))
    return dirs


def _is_module(dirs: dict[str, Path], dotted: str) -> bool:
    root, *rest = dotted.split(".")
    base = dirs.get(root)
    if base is None:
        return False
    path = base.joinpath(*rest)
    return (path.is_dir() and (path / "__init__.py").exists()) or path.with_suffix(".py").exists() or not rest


def _violations(path: Path, importer: str, dirs: dict[str, Path]) -> set[tuple[str, str, str]]:
    tree = ast.parse(path.read_bytes())
    top = importer.split("/")[0]
    found: set[tuple[str, str, str]] = set()
    aliases: dict[str, str] = {}  # local name -> dotted first-party module

    def foreign(mod: str) -> bool:
        return mod.split(".")[0] in FIRST_PARTY and mod.split(".")[0] != top

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module and foreign(node.module):
            for a in node.names:
                if _is_private(a.name):
                    found.add((importer, node.module, a.name))
                elif _is_module(dirs, f"{node.module}.{a.name}"):
                    aliases[a.asname or a.name] = f"{node.module}.{a.name}"
        elif isinstance(node, ast.Import):
            for a in node.names:
                if foreign(a.name) and a.asname:
                    aliases[a.asname] = a.name
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and _is_private(node.attr) and isinstance(node.value, ast.Name):
            if node.value.id in aliases:
                found.add((importer, aliases[node.value.id], node.attr))
    return found


def test_no_cross_package_private_imports():
    dirs = _package_dirs()
    found: set[tuple[str, str, str]] = set()
    for pkg in OWN_PACKAGES:
        if pkg in SKIP_IMPORTERS:
            continue
        for path in sorted((ROOT / pkg).rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            found |= _violations(path, rel, dirs)
    new = sorted(found - ALLOWED)
    assert not new, "cross-package private imports (rename to public at the owner):\n" + "\n".join(
        f"  {imp}: {mod}.{name}" for imp, mod, name in new)
    stale = sorted(ALLOWED - found)
    assert not stale, "ALLOWED rows no longer needed (remove them):\n" + "\n".join(
        f"  {imp}: {mod}.{name}" for imp, mod, name in stale)


HEAVY = ("torch", "osmnx", "ee", "geopandas", "sklearn", "matplotlib")
SERVER_IMPORT_LIMIT_S = 12.0  # CPU seconds; ~4.5 s measured 2026-12-31

_PROBE = (
    "import json, sys, time\n"
    # CPU time, not wall time: on a loaded machine (a parallel suite, the pre-push run beside
    # other jobs) the wall clock doubled and failed this guard though the import was unchanged.
    "t = time.process_time()\n"
    "import app.server.server\n"
    "dt = time.process_time() - t\n"
    f"heavy = {HEAVY!r}\n"
    "found = sorted(h for h in heavy if any(m == h or m.startswith(h + '.') for m in sys.modules))\n"
    "print(json.dumps({'seconds': dt, 'heavy': found}))\n"
)


def test_server_import():
    """`import app.server.server` stays light: no heavy optional stack, under the time ceiling."""
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    r = subprocess.run([sys.executable, "-c", _PROBE], cwd=ROOT, env=env, capture_output=True,
                       text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert not out["heavy"], f"server import pulls in {out['heavy']}"
    assert out["seconds"] <= SERVER_IMPORT_LIMIT_S, f"server import took {out['seconds']:.1f} s"


LAZY_PACKAGES = ("app", "city2stl", "geo2stl", "tools")  # importers checked; skyline/photo_label/tests excluded
LAZY_COMMENT = re.compile(r"#\s*lazy:\s*(optional|startup|cycle|patched|unknown)\b\s*\S")


def _lazy_offenders(path: Path) -> list[str]:
    """path:line of function-level first-party imports lacking a trailing `# lazy: <reason>`."""
    src = path.read_text(encoding="utf-8-sig")
    lines = src.splitlines()
    rel = path.relative_to(ROOT).as_posix()
    out: list[str] = []

    def visit(node: ast.AST, in_func: bool) -> None:
        for child in ast.iter_child_nodes(node):
            if in_func and isinstance(child, ast.Import | ast.ImportFrom):
                if isinstance(child, ast.ImportFrom):
                    mods = [child.module or ""] if child.level == 0 else []
                else:
                    mods = [a.name for a in child.names]
                if any(m.split(".")[0] in FIRST_PARTY for m in mods):
                    # the comment may trail any line of a parenthesised import
                    span = lines[child.lineno - 1:child.end_lineno]
                    if not any(LAZY_COMMENT.search(ln) for ln in span):
                        out.append(f"{rel}:{child.lineno}")
            visit(child, in_func or isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef))

    visit(ast.parse(src), False)
    return out


def test_lazy_imports_are_annotated():
    """Every function-level first-party import says why it is lazy: `# lazy: <reason> <text>`."""
    bad: list[str] = []
    for pkg in LAZY_PACKAGES:
        for path in sorted((ROOT / pkg).rglob("*.py")):
            bad += _lazy_offenders(path)
    assert not bad, ("function-level first-party imports without a trailing "
                     "`# lazy: optional|startup|cycle|patched|unknown <text>` comment:\n"
                     + "\n".join(f"  {b}" for b in bad))
