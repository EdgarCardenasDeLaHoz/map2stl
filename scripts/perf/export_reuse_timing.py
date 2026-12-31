"""Time what POST /api/export/start re-does after /api/export/preview (F-PREVIEWREUSE step 1).

A measurement script, not a user-facing tool. Offline (``MAP2STL_OFFLINE=1``), in-process
FastAPI ``TestClient``, a throwaway ``MAP2STL_CACHE`` and a COPY of the database: the real
``data.db`` and cache are never written. The DEM comes from ``MAP2STL_TEST_MODE`` (a
deterministic gradient) unless ``--cache-src`` points at a cache directory to copy that
holds the region's DEM (then the run is read-only on that cache and still offline).

Each pass runs the preview, then export start + poll, and reads the ``perf {json}`` log
lines (``geo2stl/perf.py``) per phase. Cold = three fresh processes with a fresh cache;
warm = one process, a discarded first pass, then three passes on the same cache.
Prints the median of 3 per stage and the share of export wall time spent in stages the
preview already ran.

    ~/.venvs/map2stl/Scripts/python scripts/perf/export_reuse_timing.py [--region NAME]
        [--db-src data.db] [--cache-src DIR] [--dim 600] [--format stl]
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
# The e2e fixture's city-sized region (tests/e2e/conftest.py::TOWN_REGION).
DEFAULT_REGION = {"name": "ZZ E2E Town", "north": 40.05, "south": 40.0, "east": -104.95, "west": -105.0}


def _worker(args: argparse.Namespace) -> None:
    """One process: ``--passes`` times preview then export; prints one JSON line."""
    from fastapi.testclient import TestClient

    from app.server.server import app

    records: list[dict] = []
    phase = {"name": "setup"}

    class _Grab(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            msg = record.getMessage()
            if msg.startswith("perf "):
                rec = json.loads(msg[5:])
                records.append({"phase": phase["name"], "step": rec["step"], "s": rec["s"],
                                "cache": rec.get("cache", "")})

    perf = logging.getLogger("perf")
    perf.setLevel(logging.INFO)
    perf.addHandler(_Grab())

    bbox = {k: getattr(args, k) for k in ("north", "south", "east", "west")}
    client = TestClient(app)
    passes = []
    for _ in range(args.passes):
        records.clear()
        phase["name"] = "setup"
        r = client.get("/api/terrain/dem", params={**bbox, "dim": args.dim})
        r.raise_for_status()
        body = {"dem_id": r.json()["dem_id"], "bbox": bbox, "name": "timing",
                "model_height": 20.0, "base_height": 2.0, "exaggeration": 1.0}
        phase["name"] = "preview"
        t0 = time.perf_counter()
        r = client.post("/api/export/preview", json=body)
        r.raise_for_status()
        preview_wall = time.perf_counter() - t0
        # The preview queues a background terrain-solid warm-up (F-PREVIEWREUSE step 4);
        # a user looks at the preview for seconds, so let it finish before the export.
        phase["name"] = "warmup"
        from app.server.core.export import terrain_warmup
        if not args.no_settle:
            terrain_warmup.wait_idle(120)
        phase["name"] = "export"
        t0 = time.perf_counter()
        r = client.post("/api/export/start", json={**body, "format": args.format})
        r.raise_for_status()
        task = r.json()["task_id"]
        while True:
            st = client.get(f"/api/export/status/{task}").json()
            if st.get("status") in ("complete", "error"):
                break
            time.sleep(0.02)
        export_wall = time.perf_counter() - t0
        if st["status"] != "complete":
            raise SystemExit(f"export failed: {st}")
        passes.append({"preview_wall": preview_wall, "export_wall": export_wall,
                       "steps": [x for x in records if x["phase"] != "setup"]})
    print("RESULT " + json.dumps(passes))


def _prepare(args: argparse.Namespace, root: Path) -> dict:
    """Fresh cache (a copy of ``--cache-src``) and a DB copy; returns env + the region bbox."""
    cache = root / "cache"
    if args.cache_src:
        shutil.copytree(args.cache_src, cache)
    else:
        cache.mkdir()
    db = root / "data.db"
    if args.db_src:
        shutil.copyfile(args.db_src, db)
    elif not args.region:
        db.touch()
    region = dict(DEFAULT_REGION)
    if args.region:
        con = sqlite3.connect(str(db))
        row = con.execute("SELECT north, south, east, west FROM regions WHERE name = ?",
                          (args.region,)).fetchone()
        con.close()
        if row is None:
            raise SystemExit(f"region {args.region!r} not in the DB copy (give --db-src)")
        region.update(dict(zip(("north", "south", "east", "west"), row, strict=True)), name=args.region)
    env = dict(os.environ, MAP2STL_OFFLINE="1", MAP2STL_CACHE=str(cache),
               MAP2STL_DB_PATH=str(db), PYTHONPATH=str(REPO_ROOT))
    if not args.real_dem:
        env["MAP2STL_TEST_MODE"] = "1"
    return {"env": env, "region": region}


def _run_worker(args: argparse.Namespace, passes: int) -> list[dict]:
    with tempfile.TemporaryDirectory(prefix="map2stl_reuse_", ignore_cleanup_errors=True) as tmp:
        prep = _prepare(args, Path(tmp))
        cmd = [sys.executable, str(Path(__file__).resolve()), "--worker", "--passes", str(passes),
               "--dim", str(args.dim), "--format", args.format,
               *(["--no-settle"] if args.no_settle else []),
               *[f"--{k}={prep['region'][k]}" for k in ("north", "south", "east", "west")]]
        out = subprocess.run(cmd, env=prep["env"], cwd=REPO_ROOT, capture_output=True, text=True,
                             timeout=600)
        for line in out.stdout.splitlines():
            if line.startswith("RESULT "):
                return json.loads(line[7:])
        raise SystemExit(f"worker failed ({out.returncode}):\n{out.stderr[-2000:]}")


def _table(title: str, runs: list[dict]) -> list[str]:
    med = statistics.median
    steps: dict[tuple[str, str], list[float]] = {}
    for run in runs:
        total: dict[tuple[str, str], float] = {}
        for rec in run["steps"]:
            k = (rec["phase"], rec["step"])
            total[k] = total.get(k, 0.0) + rec["s"]
        for k, v in total.items():
            steps.setdefault(k, []).append(v)
    # "request" is the router's wrapper step: it contains the others, so never count it.
    prev = {s for ph, s in steps if ph == "preview" and s != "request"}
    lines = [f"== {title} (median of {len(runs)}) ==",
             f"{'phase':8} {'step':22} {'median s':>9}  in preview"]
    for (ph, step), vals in sorted(steps.items()):
        lines.append(f"{ph:8} {step:22} {med(vals):9.3f}  {'yes' if step in prev else ''}")
    pw, ew = med(r["preview_wall"] for r in runs), med(r["export_wall"] for r in runs)
    shared = med(sum(rec["s"] for rec in r["steps"]
                     if rec["phase"] == "export" and rec["step"] in prev) for r in runs)
    lines += [f"preview wall {pw:.3f} s   export wall {ew:.3f} s",
              f"export time in stages the preview already ran: {shared:.3f} s = "
              f"{100 * shared / ew:.1f}% of export wall", ""]
    return lines


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--region", help="region name in the DB copy (default: the e2e fixture town)")
    ap.add_argument("--db-src", help="database to COPY (default: an empty one)")
    ap.add_argument("--cache-src", help="cache directory to COPY (read-only use)")
    ap.add_argument("--real-dem", action="store_true", help="skip MAP2STL_TEST_MODE (needs the DEM in the cache copy)")
    ap.add_argument("--dim", type=int, default=600)
    ap.add_argument("--format", default="stl")
    ap.add_argument("--no-settle", action="store_true",
                    help="start the export right after the preview, while the warm-up still runs")
    ap.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--passes", type=int, default=1, help=argparse.SUPPRESS)
    for k in ("north", "south", "east", "west"):
        ap.add_argument(f"--{k}", type=float, help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.worker:
        _worker(args)
        return
    cold = [_run_worker(args, 1)[0] for _ in range(3)]
    warm = _run_worker(args, 4)[1:]
    reg = args.region or DEFAULT_REGION["name"]
    out = [f"region {reg}, dim {args.dim}, format {args.format}, offline", ""]
    out += _table("cold process, fresh cache", cold) + _table("warm process, warm cache", warm)
    print("\n".join(out))


if __name__ == "__main__":
    main()
