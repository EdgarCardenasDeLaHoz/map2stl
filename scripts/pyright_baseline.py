"""Compare pyright diagnostics for one package against a committed baseline (F-PYRIGHT).

Plain pyright has no baseline feature. Each diagnostic is keyed by (repo-relative path with
forward slashes, rule, message): line numbers are dropped so edits above an error do not make
it "new", and no absolute path is kept (worktree, pre-push checkout and OneDrive checkout differ).

    python scripts/pyright_baseline.py <package|app_core|app> [--update [--allow-grow]] [--baseline FILE]

Exit 0: no new keys. Exit 1: new keys (printed). ``--update`` rewrites
``typecheck/baseline/<package>.json``; it refuses to add keys without ``--allow-grow``.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE_DIR = ROOT / "typecheck" / "baseline"
# Baseline stem -> (path pyright runs on, repo-relative prefix of the keys it owns, prefixes it
# leaves to another baseline). Pyright always runs on the whole parent folder: run on a
# subfolder alone it mis-resolves package imports (539 bogus UndefinedVariable in app/server/core).
CORE = "app/server/core/"
SCOPES = {
    "app_core": ("app", (CORE,), ()),
    "app": ("app", ("app/",), (CORE,)),
}
VENV_PYTHON = Path.home() / ".venvs" / "map2stl" / "Scripts" / "python.exe"


def _rel(path: str, root: Path = ROOT) -> str:
    p = Path(path)
    try:
        p = p.resolve().relative_to(root.resolve())
    except ValueError:
        pass
    return p.as_posix()


def diagnostic_keys(payload: dict, root: Path = ROOT) -> Counter:
    """Count (file, rule, message) keys of the error and warning diagnostics in a pyright JSON payload."""
    keys: Counter = Counter()
    for d in payload.get("generalDiagnostics", []):
        if d.get("severity") not in ("error", "warning"):
            continue
        keys[(_rel(d.get("file", ""), root), d.get("rule", ""), d.get("message", ""))] += 1
    return keys


def to_json(keys: Counter) -> list[dict]:
    return [
        {"file": f, "rule": r, "message": m, "count": n}
        for (f, r, m), n in sorted(keys.items())
    ]


def from_json(rows: list[dict]) -> Counter:
    return Counter({(r["file"], r["rule"], r["message"]): int(r.get("count", 1)) for r in rows})


def compare(current: Counter, baseline: Counter) -> tuple[Counter, Counter]:
    """Return (new, vanished): per-key surplus in current, and per-key surplus in the baseline."""
    return current - baseline, baseline - current


def scope(package: str, keys: Counter) -> Counter:
    """Keep only the keys the baseline named ``package`` owns (see SCOPES)."""
    _, include, exclude = SCOPES.get(package, ("", ("",), ()))
    return Counter({k: n for k, n in keys.items()
                    if k[0].startswith(include) and not k[0].startswith(exclude)})


def run_pyright(package: str) -> dict:
    cmd = ["npx", "pyright", "--outputjson", package]
    if VENV_PYTHON.exists():
        cmd[2:2] = ["--pythonpath", str(VENV_PYTHON)]
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, shell=sys.platform == "win32")
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        sys.stderr.write(proc.stdout[-2000:] + proc.stderr[-2000:])
        raise SystemExit(2) from None


def main(argv: list[str] | None = None, payload: dict | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("package")
    ap.add_argument("--update", action="store_true", help="rewrite the baseline file")
    ap.add_argument("--allow-grow", action="store_true", help="with --update: permit new keys")
    ap.add_argument("--baseline", type=Path, help="baseline file (default typecheck/baseline/<package>.json)")
    args = ap.parse_args(argv)

    path = args.baseline or BASELINE_DIR / f"{args.package}.json"
    target = SCOPES.get(args.package, (args.package,))[0]
    current = scope(args.package, diagnostic_keys(payload if payload is not None else run_pyright(target)))
    baseline = from_json(json.loads(path.read_text(encoding="utf-8"))) if path.exists() else Counter()
    new, vanished = compare(current, baseline)

    if args.update:
        if new and not args.allow_grow:
            print(f"refusing to grow the baseline by {sum(new.values())} diagnostics (pass --allow-grow):")
            _show(new)
            return 1
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(to_json(current), indent=1) + "\n", encoding="utf-8", newline="\n")
        print(f"{path.name}: {sum(current.values())} diagnostics written")
        return 0

    if new:
        print(f"{args.package}: {sum(new.values())} new pyright diagnostics not in the baseline:")
        _show(new)
        return 1
    if vanished:
        print(f"{args.package}: baseline can shrink by {sum(vanished.values())}; run with --update")
    print(f"{args.package}: ok ({sum(current.values())} baselined)")
    return 0


def _show(keys: Counter) -> None:
    for (f, r, m), n in sorted(keys.items()):
        print(f"  {f} [{r}] {m}" + (f" (x{n})" if n > 1 else ""))


if __name__ == "__main__":
    sys.exit(main())
