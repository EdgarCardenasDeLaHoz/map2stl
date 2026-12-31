"""Classify every function-level first-party import (F-IMPORTS step 5).

Importers: app, city2stl, geo2stl, numpy2stl (when present), tools; skyline, photo_label
and tests are skipped as importers. Targets: any first-party package. Classes, first match wins:

  annotated  line already carries ``# lazy:`` (reported, not re-classified)
  optional   the import sits inside ``try``
  startup    target not loaded by ``import app.server.server`` and costs > 20 ms
             (``-X importtime``, measured on top of the server import)
  cycle      hoisted to module top in a temporary copy, importing the module and
             ``app.server.server`` in a subprocess fails
  patched    a test monkeypatches the imported name on its owner module
  hoist      none of the above: safe to hoist
  unknown    the unmodified copy already fails to import (no verdict possible)

The worktree is never edited: trials run in per-worker temp copies of the tree.

    python scripts/audit_lazy_imports.py [--json [FILE]] [--workers N] [--refresh] [--no-trial]
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIRST_PARTY = ("app", "city2stl", "geo2stl", "numpy2stl", "skyline", "photo_label", "tools")
IMPORTER_PACKAGES = ("app", "city2stl", "geo2stl", "tools")
COPY_ENTRIES = (*FIRST_PARTY[:3], "skyline", "photo_label", "tools", "config.json", "pyproject.toml")
STARTUP_MS = 20.0
MAX_WORKERS = 4
TRIAL_TIMEOUT = 240
CLASSES = ("annotated", "optional", "startup", "cycle", "patched", "hoist", "unknown")
CACHE = Path(tempfile.gettempdir()) / "map2stl_lazy_audit_cache.json"
LAZY_RE = re.compile(r"#\s*lazy:")


# ----------------------------------------------------------------------------- scanning

class Site:
    def __init__(self, path: str, node: ast.AST, in_try: bool, lines: list[str]):
        self.path = path
        self.line = node.lineno
        self.end = node.end_lineno or node.lineno
        self.node = node
        self.in_try = in_try
        seg = lines[self.line - 1:self.end]
        self.text = " ".join(s.strip() for s in seg)
        self.annotated = any(LAZY_RE.search(s) for s in seg)
        self.cls = ""
        self.detail = ""
        self.targets: list[str] = []
        self.names: list[str] = []  # names bound by a from-import (patch check)
        self.module = ""            # dotted name of the importer

    @property
    def key(self) -> str:
        return f"{self.path}:{self.line}"


def dotted(path: str) -> str:
    parts = path[:-3].split("/")
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def is_module(name: str, roots: dict[str, Path]) -> bool:
    top, *rest = name.split(".")
    base = roots.get(top)
    if base is None:
        return False
    p = base.joinpath(*rest)
    return (p / "__init__.py").exists() or p.with_suffix(".py").exists() or not rest or (
        top == "tools" and p.is_dir())


def package_roots() -> dict[str, Path]:
    roots = {n: ROOT / n for n in FIRST_PARTY if (ROOT / n).is_dir()}
    try:
        import importlib.util
        spec = importlib.util.find_spec("numpy2stl")
        if spec and spec.submodule_search_locations:
            roots["numpy2stl"] = Path(next(iter(spec.submodule_search_locations)))
    except Exception:
        pass
    return roots


def scan(roots: dict[str, Path]) -> list[Site]:
    sites: list[Site] = []
    for pkg in IMPORTER_PACKAGES:
        for path in sorted((ROOT / pkg).rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            src = path.read_bytes().decode("utf-8", "replace")
            lines = src.splitlines()
            try:
                tree = ast.parse(src)
            except SyntaxError:
                continue
            mod = dotted(rel)
            is_pkg = path.name == "__init__.py"
            _walk(tree, [], rel, mod, is_pkg, lines, roots, sites)
    return sites


def _walk(node, stack, rel, mod, is_pkg, lines, roots, sites):
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.Import, ast.ImportFrom)):
            fn_idx = max((i for i, s in enumerate(stack)
                          if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))), default=-1)
            if fn_idx >= 0:
                site = _make_site(child, stack, fn_idx, rel, mod, is_pkg, lines, roots)
                if site:
                    sites.append(site)
        _walk(child, stack + [child], rel, mod, is_pkg, lines, roots, sites)


def _make_site(node, stack, fn_idx, rel, mod, is_pkg, lines, roots) -> Site | None:
    targets: list[str] = []
    names: list[str] = []
    if isinstance(node, ast.Import):
        for a in node.names:
            if a.name.split(".")[0] in FIRST_PARTY:
                targets.append(a.name)
    else:
        if node.level:
            base = mod.split(".") if is_pkg else mod.split(".")[:-1]
            base = base[:len(base) - (node.level - 1)] if node.level > 1 else base
            owner = ".".join(base + ([node.module] if node.module else []))
        else:
            owner = node.module or ""
        if owner.split(".")[0] not in FIRST_PARTY or owner == "__future__":
            return None
        for a in node.names:
            sub = f"{owner}.{a.name}"
            if is_module(sub, roots) and a.name != "*" and _is_submodule(sub, roots):
                targets.append(sub)
            else:
                targets.append(owner)
                names.append(a.name)
        targets = list(dict.fromkeys(targets))
    if not targets:
        return None
    in_try = any(isinstance(s, ast.Try) or s.__class__.__name__ == "TryStar" for s in stack[fn_idx + 1:])
    site = Site(rel, node, in_try, lines)
    site.targets, site.names, site.module = targets, names, mod
    return site


def _is_submodule(name: str, roots: dict[str, Path]) -> bool:
    top, *rest = name.split(".")
    base = roots.get(top)
    if base is None or not rest:
        return False
    p = base.joinpath(*rest)
    return (p / "__init__.py").exists() or p.with_suffix(".py").exists()


def fingerprint(sites_paths: list[Path]) -> str:
    h = hashlib.sha1()
    for p in sites_paths:
        st = p.stat()
        h.update(f"{p}:{st.st_size}:{st.st_mtime_ns}".encode())
    return h.hexdigest()


# ----------------------------------------------------------------------------- startup cost

def _env(pycache: Path, tree: Path) -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(tree)
    env["PYTHONPYCACHEPREFIX"] = str(pycache)
    env["PYTHONIOENCODING"] = "utf-8"
    env["AUDIT_TREE"] = str(tree)
    return env


IT_RE = re.compile(r"import time:\s+(\d+)\s+\|\s+(\d+)\s+\|\s+(.*)$")


def parse_importtime(text: str) -> list[tuple[int, str]]:
    out = []
    for line in text.splitlines():
        m = IT_RE.match(line)
        if m:
            out.append((int(m.group(2)), m.group(3).strip()))
    return out


def startup_modules(tmp: Path) -> set[str]:
    r = subprocess.run([sys.executable, "-X", "importtime", "-c", "import app.server.server"],
                       cwd=ROOT, env=_env(tmp / "pyc_base", ROOT), capture_output=True, text=True,
                       timeout=300)
    if r.returncode:
        sys.exit(f"import app.server.server fails in the worktree:\n{r.stderr[-1500:]}")
    return {n for _, n in parse_importtime(r.stderr)}


def import_cost_ms(target: str, tmp: Path) -> float | None:
    """Cumulative ms to import `target` on top of the server import (None: import failed)."""
    code = f"import app.server.server, sys; sys.stderr.write('@@MARK\\n'); import {target}"
    r = subprocess.run([sys.executable, "-X", "importtime", "-c", code], cwd=ROOT,
                       env=_env(tmp / "pyc_base", ROOT), capture_output=True, text=True,
                       timeout=300)
    if r.returncode:
        return None
    after = r.stderr.split("@@MARK", 1)[-1]
    cost = [c for c, n in parse_importtime(after) if n == target]
    return (cost[-1] / 1000.0) if cost else 0.0


def load_cache(fp: str, refresh: bool) -> dict:
    if not refresh and CACHE.exists():
        try:
            data = json.loads(CACHE.read_text())
            if data.get("fingerprint") == fp:
                return data
        except Exception:
            pass
    return {"fingerprint": fp, "loaded": None, "cost": {}}


# ----------------------------------------------------------------------------- patch scan

def _resolve(expr, alias: dict[str, str]) -> str | None:
    parts = []
    while isinstance(expr, ast.Attribute):
        parts.append(expr.attr)
        expr = expr.value
    if isinstance(expr, ast.Name):
        parts.append(alias.get(expr.id, expr.id))
        return ".".join(reversed(parts))
    return None


def collect_patches() -> list[tuple[str, str]]:
    """(owner-module dotted guess, name) for every monkeypatch/mock.patch call in tests."""
    out: list[tuple[str, str]] = []
    for path in sorted((ROOT / "tests").rglob("*.py")):
        try:
            tree = ast.parse(path.read_bytes())
        except SyntaxError:
            continue
        alias: dict[str, str] = {}
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom) and n.module and n.level == 0:
                for a in n.names:
                    alias[a.asname or a.name] = f"{n.module}.{a.name}"
            elif isinstance(n, ast.Import):
                for a in n.names:
                    if a.asname:
                        alias[a.asname] = a.name
                    else:
                        alias[a.name.split(".")[0]] = a.name.split(".")[0]

        for n in ast.walk(tree):
            if not isinstance(n, ast.Call) or not n.args:
                continue
            fn = _resolve(n.func, alias) or ""
            tail = fn.split(".")[-1]
            first = n.args[0]
            if tail == "setattr" or fn.endswith("patch.object") or tail == "object":
                if isinstance(first, ast.Constant) and isinstance(first.value, str):
                    mod, _, name = first.value.rpartition(".")  # setattr("a.b.name", v)
                    if mod:
                        out.append((mod, name))
                    continue
                owner = _resolve(first, alias)
                if len(n.args) > 1 and isinstance(n.args[1], ast.Constant) and isinstance(
                        n.args[1].value, str) and owner:
                    out.append((owner, n.args[1].value))
            elif tail == "patch":
                if isinstance(first, ast.Constant) and isinstance(first.value, str):
                    mod, _, name = first.value.rpartition(".")
                    if mod:
                        out.append((mod, name))
    return out


def is_patched(site: Site, patches: list[tuple[str, str]]) -> str | None:
    for target in site.targets:
        for mod, name in patches:
            same = mod == target or mod.split(".")[-1] == target.split(".")[-1]
            if name in site.names and same:
                return f"{mod}.{name}"
    return None


# ----------------------------------------------------------------------------- hoist trial

def hoisted_source(group: list[Site], raw: bytes) -> bytes:
    """`raw` with each site's import replaced by `pass` and re-added after the top-level imports."""
    text = raw.decode("utf-8")
    eol = "\r\n" if "\r\n" in text else "\n"
    lines = text.split(eol)
    tree = ast.parse(text)
    insert_after = 0
    for i, n in enumerate(tree.body):
        if i == 0 and isinstance(n, ast.Expr) and isinstance(getattr(n, "value", None), ast.Constant):
            insert_after = n.end_lineno
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            insert_after = n.end_lineno
    edits: list[tuple[int, int, list[str]]] = []
    hoisted: list[str] = []
    for site in group:
        first = lines[site.line - 1]
        cut = len(first) - len(first.lstrip())
        stmt = re.sub(r"\s*#.*$", "", "\n".join(lines[site.line - 1:site.end]), flags=re.M)
        hoisted += [ln[cut:] for ln in stmt.split("\n")]
        edits.append((site.line, site.end, [first[:cut] + "pass"]))
    edits.append((insert_after + 1, insert_after, hoisted))
    # later edits first so earlier line numbers stay valid
    for start, end, new in sorted(edits, key=lambda e: -e[0]):
        lines[start - 1:end] = new
    return eol.join(lines).encode("utf-8")


TRIAL_CODE = (
    "import importlib, os, sys\n"
    "importlib.import_module({mod!r})\n"
    "import app.server.server\n"
    "t = os.path.realpath(os.environ['AUDIT_TREE'])\n"
    "assert os.path.realpath(app.__file__).startswith(t), app.__file__\n"
)


def run_import(mod: str, tree: Path, pycache: Path) -> str | None:
    r = subprocess.run([sys.executable, "-c", TRIAL_CODE.format(mod=mod)], cwd=tree,
                       env=_env(pycache, tree), capture_output=True, text=True,
                       timeout=TRIAL_TIMEOUT)
    return None if r.returncode == 0 else (r.stderr.strip().splitlines() or ["failed"])[-1]


def make_tree(dst: Path) -> None:
    dst.mkdir(parents=True)
    for name in COPY_ENTRIES:
        src = ROOT / name
        if src.is_dir():
            shutil.copytree(src, dst / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        elif src.exists():
            shutil.copy2(src, dst / name)


def run_trials(sites: list[Site], tmp: Path, workers: int) -> None:
    """Hoist all of a file's sites at once; only a failing file is retried site by site."""
    trees: queue.Queue = queue.Queue()
    for i in range(workers):
        t = tmp / f"tree{i}"
        make_tree(t)
        trees.put((t, tmp / f"pyc{i}"))
    by_file: dict[str, list[Site]] = defaultdict(list)
    for s in sites:
        by_file[s.path].append(s)
    done = Counter()

    def attempt(group: list[Site], tree: Path, pyc: Path) -> str | None:
        rel = group[0].path
        f = tree / rel
        orig_stat = (ROOT / rel).stat()
        raw = (ROOT / rel).read_bytes()
        try:
            f.write_bytes(hoisted_source(group, raw))
            return run_import(group[0].module, tree, pyc)
        except subprocess.TimeoutExpired:
            return "timeout"
        finally:
            f.write_bytes(raw)
            os.utime(f, ns=(orig_stat.st_atime_ns, orig_stat.st_mtime_ns))

    def trial(group: list[Site]) -> None:
        tree, pyc = trees.get()
        try:
            err = attempt(group, tree, pyc)
            if err is None:
                return                      # undecided: patched / hoist
            if len(group) > 1:              # find the culprit(s) one by one
                for s in group:
                    one = attempt([s], tree, pyc)
                    if one is not None:
                        _fail(s, one, group, tree, pyc)
                return
            _fail(group[0], err, group, tree, pyc)
        finally:
            trees.put((tree, pyc))
            done["n"] += len(group)
            print(f"  trials {done['n']}/{len(sites)}", file=sys.stderr, flush=True)

    def _fail(s, err, group, tree, pyc):
        try:
            base = run_import(s.module, tree, pyc)
        except subprocess.TimeoutExpired:
            base = "timeout"
        if base is not None:
            s.cls, s.detail = "unknown", f"baseline fails: {base[:120]}"
        else:
            s.cls, s.detail = "cycle", err[:160]

    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(trial, by_file.values()))


# ----------------------------------------------------------------------------- main

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--json", nargs="?", const="-", metavar="FILE", help="write JSON (default stdout)")
    ap.add_argument("--workers", type=int, default=MAX_WORKERS, help=f"trial pool, max {MAX_WORKERS}")
    ap.add_argument("--refresh", action="store_true", help="ignore the cached importtime run")
    ap.add_argument("--no-trial", action="store_true", help="skip hoist trials (hoist/cycle unresolved)")
    args = ap.parse_args()
    workers = max(1, min(args.workers, MAX_WORKERS))

    roots = package_roots()
    sites = scan(roots)
    all_py = sorted(p for pkg in (*IMPORTER_PACKAGES, "skyline", "photo_label")
                    for p in (ROOT / pkg).rglob("*.py"))
    cache = load_cache(fingerprint(all_py), args.refresh)
    tmp = Path(tempfile.mkdtemp(prefix="lazy_audit_"))
    try:
        print(f"{len(sites)} function-level first-party imports", file=sys.stderr)
        if cache["loaded"] is None:
            print("importtime baseline ...", file=sys.stderr, flush=True)
            cache["loaded"] = sorted(startup_modules(tmp))
        loaded = set(cache["loaded"])

        # 1. annotated / optional
        pending = []
        for s in sites:
            if s.annotated:
                s.cls = "annotated"
            elif s.in_try:
                s.cls = "optional"
            else:
                pending.append(s)

        # 2. startup: unloaded target costing > 20 ms
        need = sorted({t for s in pending for t in s.targets if t not in loaded} - set(cache["cost"]))
        if need:
            print(f"measuring {len(need)} unloaded targets ...", file=sys.stderr, flush=True)
            with ThreadPoolExecutor(workers) as ex:
                for t, c in zip(need, ex.map(lambda t: import_cost_ms(t, tmp), need), strict=True):
                    cache["cost"][t] = c
        CACHE.write_text(json.dumps(cache))
        trial_sites = []
        for s in pending:
            heavy = [(t, cache["cost"].get(t)) for t in s.targets if t not in loaded]
            heavy = [(t, c) for t, c in heavy if c is not None and c > STARTUP_MS]
            if heavy:
                s.cls = "startup"
                t, c = max(heavy, key=lambda x: x[1])
                s.detail = f"{t} {c:.0f} ms"
            else:
                trial_sites.append(s)

        # 3. hoist trial -> cycle
        if trial_sites and not args.no_trial:
            print(f"hoist trials: {len(trial_sites)} sites, {workers} workers ...", file=sys.stderr,
                  flush=True)
            run_trials(trial_sites, tmp, workers)
        # 4. patched / hoist
        patches = collect_patches()
        for s in trial_sites:
            if s.cls:
                continue
            hit = is_patched(s, patches)
            if hit:
                s.cls, s.detail = "patched", hit
            else:
                s.cls = "hoist" if not args.no_trial else "hoist?"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    report(sites, args.json)


def top_dir(path: str) -> str:
    return path.split("/")[0]


def report(sites: list[Site], json_target: str | None) -> None:
    sites.sort(key=lambda s: (s.path, s.line))
    rows = [{"path": s.path, "line": s.line, "import": s.text, "class": s.cls, "detail": s.detail}
            for s in sites]
    if json_target:
        data = json.dumps({"counts": counts(sites), "sites": rows}, indent=1)
        if json_target == "-":
            print(data)
            return
        Path(json_target).write_text(data, encoding="utf-8")
    w = max((len(f"{r['path']}:{r['line']}") for r in rows), default=10)
    print(f"{'path:line'.ljust(w)}  {'class'.ljust(9)}  import")
    for r in rows:
        imp = r["import"] if len(r["import"]) <= 90 else r["import"][:87] + "..."
        det = f"   [{r['detail']}]" if r["detail"] else ""
        print(f"{(r['path'] + ':' + str(r['line'])).ljust(w)}  {r['class'].ljust(9)}  {imp}{det}")
    print()
    print("counts per class per top directory")
    c = counts(sites)
    classes = [k for k in (*CLASSES, "hoist?") if any(k in v for v in c["by_dir"].values())]
    print("dir".ljust(10) + "".join(k.rjust(11) for k in classes) + "total".rjust(8))
    for d, v in sorted(c["by_dir"].items()):
        print(d.ljust(10) + "".join(str(v.get(k, 0)).rjust(11) for k in classes) + str(sum(v.values())).rjust(8))
    tot = c["by_class"]
    print("total".ljust(10) + "".join(str(tot.get(k, 0)).rjust(11) for k in classes) + str(len(sites)).rjust(8))


def counts(sites: list[Site]) -> dict:
    by_dir: dict[str, Counter] = defaultdict(Counter)
    by_class: Counter = Counter()
    for s in sites:
        by_dir[top_dir(s.path)][s.cls] += 1
        by_class[s.cls] += 1
    return {"by_class": dict(by_class), "by_dir": {d: dict(v) for d, v in by_dir.items()}}


if __name__ == "__main__":
    main()
