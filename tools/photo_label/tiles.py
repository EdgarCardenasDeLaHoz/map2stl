"""Google Photorealistic 3D Tiles support: a pooled keep-alive HTTPS client, URI rewriting through /tiles3d,
and the tile cache (one SQLite file per cache folder)."""
from __future__ import annotations

import json
import re
import sys
import threading
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import parse_qsl, urlencode, urlparse

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


if TYPE_CHECKING:
    from city2stl.photo_label.regions import Config

TILES_HOST = "https://tile.googleapis.com"
TILES_PREFIX = "v1/3dtiles/"
TILES_CACHE_CAP = 2 * 1024 ** 3
TILES_CACHE_SWEEP_EVERY = 100   # writes between size checks
_idle: dict[str, list] = {}     # host -> idle keep-alive HTTPS connections, shared by handler threads
_idle_lock = threading.Lock()
IDLE_PER_HOST = 16


class _PooledResponse:
    """An http.client response that hands its connection back to the pool when closed after
    being read to the end (a half-read connection is closed instead)."""

    def __init__(self, resp, conn, host):
        self._resp, self._conn, self._host = resp, conn, host
        self.status, self.reason, self.headers = resp.status, resp.reason, resp.headers

    def read(self, *a):
        return self._resp.read(*a)

    def close(self):
        if self._conn is None:
            return
        done = self._resp.isclosed()
        self._resp.close()
        with _idle_lock:
            pool = _idle.setdefault(self._host, [])
            if done and len(pool) < IDLE_PER_HOST:
                pool.append(self._conn)
                self._conn = None
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def pooled_urlopen(req: urllib.request.Request, timeout: float = 30):
    """GET `req` over a pooled keep-alive connection, with urlopen's contract (HTTPError on >= 400).

    A fresh TLS handshake per tile cost ~440 ms against ~70 ms on a reused connection, and a
    view needs ~1,000 tile requests, so the offscreen render never settled. A stale pooled
    connection (closed by Google while idle) is dropped and the request retried on a new one.
    """
    import http.client
    u = urlparse(req.full_url)
    path = u.path + (f"?{u.query}" if u.query else "")
    for attempt in (0, 1):
        with _idle_lock:
            pool = _idle.get(u.netloc)
            conn = pool.pop() if pool and not attempt else None
        if conn is None:
            conn = http.client.HTTPSConnection(u.netloc, timeout=timeout)
        try:
            conn.request("GET", path, headers=dict(req.header_items()))
            resp = conn.getresponse()
        except (http.client.HTTPException, OSError):
            conn.close()
            if attempt:
                raise
            continue
        out = _PooledResponse(resp, conn, u.netloc)
        if resp.status >= 400:
            raise urllib.error.HTTPError(req.full_url, resp.status, resp.reason, resp.headers, out)
        return out


urlopen = pooled_urlopen  # tests replace this; the proxy never calls urllib directly


def rewrite_tile_uris(node, cfg: Config | None = None):
    """Point every child `uri`/`url` of a tileset JSON back through /tiles3d, in place.

    Google answers with absolute (`https://tile.googleapis.com/v1/...`) or root-relative
    (`/v1/...`) URIs; both become `/tiles3d/v1/...`. A `key` query parameter is dropped and the
    `session` token is remembered on `cfg` so tile requests that omit it can be completed.
    """
    if isinstance(node, dict):
        for k, v in node.items():
            if k in ("uri", "url") and isinstance(v, str):
                node[k] = _rewrite_uri(v, cfg)
            else:
                rewrite_tile_uris(v, cfg)
    elif isinstance(node, list):
        for v in node:
            rewrite_tile_uris(v, cfg)
    return node


def _rewrite_uri(uri: str, cfg: Config | None) -> str:
    if uri.startswith(TILES_HOST):
        uri = uri[len(TILES_HOST):]
    u = urlparse(uri)
    if cfg is not None:
        for k, v in parse_qsl(u.query):
            if k == "session" and v:
                cfg.session = v
    if u.query:
        q = urlencode([(k, v) for k, v in parse_qsl(u.query, keep_blank_values=True) if k != "key"])
        uri = u._replace(query=q).geturl()
    if uri.startswith("/v1/"):
        uri = "/tiles3d" + uri
    return uri


def tiles_upstream_url(cfg: Config, path: str, query: str) -> str | None:
    """Google URL for a proxied request, or None when the path is not under v1/3dtiles/."""
    rel = path.lstrip("/")
    if not rel.startswith(TILES_PREFIX) or ".." in rel.split("/") or "\\" in rel:
        return None
    q = [(k, v) for k, v in parse_qsl(query, keep_blank_values=True) if k.lower() != "key"]
    # root.json opens a new session and Google rejects one passed to it (400 "Unknown name
    # session"); only the child tiles it lists carry the token.
    if cfg.session and rel != TILES_PREFIX + "root.json" and not any(k == "session" for k, _ in q):
        q.append(("session", cfg.session))
    q.append(("key", cfg.api_key))
    return f"{TILES_HOST}/{rel}?{urlencode(q)}"


STORE_NAME = "tiles.sqlite"
_conns = threading.local()   # per thread: {db path: connection}


def _cache_key(rel: str) -> str:
    import hashlib
    return hashlib.sha1(rel.encode("utf-8")).hexdigest()


def _legacy_paths(cache_dir: Path, rel: str) -> tuple[Path, Path]:
    """The old one-file-per-tile layout (`<sha1[:2]>/<sha1>.bin` + `.json`); read for caches not yet imported."""
    h = _cache_key(rel)
    d = Path(cache_dir) / h[:2]
    return d / (h + ".bin"), d / (h + ".json")


def _db(cache_dir: Path):
    """This thread's connection to `<cache_dir>/tiles.sqlite` (created on first use, WAL).

    One SQLite file replaces ~80,000 tile files plus as many sidecars: a synced folder pays per
    file, and the file count is what made OneDrive rescan for minutes after every wake.
    """
    import sqlite3
    path = str(Path(cache_dir) / STORE_NAME)
    conns = _conns.__dict__.setdefault("c", {})
    con = conns.get(path)
    if con is None:
        Path(cache_dir).mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(path, timeout=30)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
        con.execute("CREATE TABLE IF NOT EXISTS tiles (hash TEXT PRIMARY KEY, ctype TEXT NOT NULL, "
                    "expires REAL NOT NULL, created REAL NOT NULL, size INTEGER NOT NULL, data BLOB NOT NULL)")
        con.commit()
        conns[path] = con
    return con


def close_store(cache_dir: Path) -> None:
    """Close this thread's connection to the store (checkpoints the WAL when it was the last one)."""
    con = getattr(_conns, "c", {}).pop(str(Path(cache_dir) / STORE_NAME), None)
    if con is not None:
        con.close()


def tile_cache_get(cache_dir: Path, rel: str, now: float | None = None) -> tuple[bytes, str] | None:
    import sqlite3
    import time
    t = time.time() if now is None else now
    try:
        row = _db(cache_dir).execute("SELECT ctype, expires, data FROM tiles WHERE hash=?",
                                     (_cache_key(rel),)).fetchone()
    except sqlite3.Error:
        row = None
    if row is not None:
        return (bytes(row[2]), row[0]) if row[1] > t else None
    binp, metap = _legacy_paths(cache_dir, rel)
    try:
        meta = json.loads(metap.read_text(encoding="utf-8"))
        if meta["expires"] <= t:
            return None
        return binp.read_bytes(), meta["ctype"]
    except (OSError, ValueError, KeyError):
        return None


def _max_age(cache_control: str | None) -> int:
    if not cache_control or "no-store" in cache_control.lower():
        return 0
    m = re.search(r"max-age\s*=\s*(\d+)", cache_control, re.I)
    return int(m.group(1)) if m else 0


_tile_writes = 0
_tile_lock = threading.Lock()


def tile_cache_put(cache_dir: Path, rel: str, body: bytes, ctype: str, max_age: int,
                   now: float | None = None) -> None:
    import time
    global _tile_writes
    t = time.time() if now is None else now
    con = _db(cache_dir)
    con.execute("INSERT OR REPLACE INTO tiles VALUES (?,?,?,?,?,?)",
                (_cache_key(rel), ctype, t + max_age, time.time(), len(body), body))
    con.commit()
    with _tile_lock:
        _tile_writes += 1
        sweep = _tile_writes % TILES_CACHE_SWEEP_EVERY == 0
    if sweep:
        tile_cache_trim(cache_dir)


def tile_cache_trim(cache_dir: Path, cap: int = TILES_CACHE_CAP) -> None:
    """Delete the oldest tiles until the stored bytes are under `cap`."""
    con = _db(cache_dir)
    total = con.execute("SELECT COALESCE(SUM(size), 0) FROM tiles").fetchone()[0]
    if total <= cap:
        return
    drop = []
    for rowid, size in con.execute("SELECT rowid, size FROM tiles ORDER BY created, rowid"):
        if total <= cap:
            break
        drop.append((rowid,))
        total -= size
    con.executemany("DELETE FROM tiles WHERE rowid=?", drop)
    con.commit()


def import_legacy_tiles(cache_dir: Path, source: Path | None = None, batch: int = 500) -> dict:
    """Copy the old per-file tiles under `source` (default `cache_dir`) into the store; touch no file.

    Skips expired tiles and any already stored. Returns counts (`copied`, `expired`, `present`,
    `unreadable`). The source folder is only read, so it can sit in a synced folder and be removed
    later once the store is trusted.
    """
    import time
    con = _db(cache_dir)
    now = time.time()
    counts = {"copied": 0, "expired": 0, "present": 0, "unreadable": 0}
    rows = []
    for metap in sorted(Path(source or cache_dir).glob("*/*.json")):
        h, binp = metap.stem, metap.with_suffix(".bin")
        try:
            meta = json.loads(metap.read_text(encoding="utf-8"))
            expires = float(meta["expires"])
            if expires <= now:
                counts["expired"] += 1
                continue
            if con.execute("SELECT 1 FROM tiles WHERE hash=?", (h,)).fetchone():
                counts["present"] += 1
                continue
            data = binp.read_bytes()
            created = binp.stat().st_mtime
            rows.append((h, meta["ctype"], expires, created, len(data), data))
        except (OSError, ValueError, KeyError):
            counts["unreadable"] += 1
            continue
        if len(rows) >= batch:
            con.executemany("INSERT OR IGNORE INTO tiles VALUES (?,?,?,?,?,?)", rows)
            con.commit()
            counts["copied"] += len(rows)
            rows = []
    if rows:
        con.executemany("INSERT OR IGNORE INTO tiles VALUES (?,?,?,?,?,?)", rows)
        con.commit()
        counts["copied"] += len(rows)
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return counts
