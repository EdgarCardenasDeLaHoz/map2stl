"""One HTTP layer for external calls: per-host timeouts, retries, rate limits, budgets, offline switch.

Not named ``http.py``: a script run from ``geo2stl/`` would shadow the standard library's ``http``.

- :func:`request` / :func:`session` apply the host's :class:`HostPolicy` (``POLICIES``, else
  ``DEFAULT_POLICY``) and set the project User-Agent unless the caller gave one.
- Retries happen only on HTTP status codes in ``retry_on``, never on a connection error, and
  never under pytest.
- ``MAP2STL_OFFLINE=1`` makes :func:`request` and :func:`check` raise :class:`NetworkDisabled`.
  Cache reads are not affected.
- Daily budgets are a rolling 24 h count per host in ``cache/net_usage.json``. A budget with
  ``budget_action="warn"`` logs, records a warning (:func:`budget_warnings`) and still sends.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from geo2stl import cache as _geo_cache
from geo2stl import settings as _settings
from geo2stl.errors import UnavailableError

logger = logging.getLogger(__name__)

USER_AGENT = "map2stl/0.1 (+https://github.com/EdgarCardenasDeLaHoz/map2stl)"
OFFLINE_ENV = "MAP2STL_OFFLINE"
WINDOW_S = 24 * 3600.0


#: GDAL's /vsicurl/ reads (rasterio) have no timeout unless one is set: a stalled server hangs the read.
GDAL_CONNECT_TIMEOUT_S = 10


def gdal_http_env(timeout_s: float, **extra: str) -> dict[str, str]:
    """``rasterio.Env`` options for a remote read: total and connect timeouts, two retries.

    Every ``/vsicurl/`` read in the library builds its environment from this, so none can hang.
    """
    return {"GDAL_HTTP_TIMEOUT": str(int(timeout_s)),
            "GDAL_HTTP_CONNECTTIMEOUT": str(GDAL_CONNECT_TIMEOUT_S),
            "GDAL_HTTP_MAX_RETRY": "2", **extra}


class NetworkDisabled(RuntimeError, UnavailableError):
    """A network call was refused because ``MAP2STL_OFFLINE`` is set."""
    http_status = 503


@dataclass(frozen=True)
class HostPolicy:
    timeout: tuple[float, float] = (10.0, 60.0)      # (connect, read) seconds
    retries: int = 2                                  # extra attempts, on status codes only
    backoff_s: float = 1.0                            # sleep before retry n: backoff_s * 2**n
    retry_on: frozenset[int] = field(default_factory=lambda: frozenset({429, 502, 503, 504}))
    min_interval_s: float = 0.0                       # minimum gap between calls to the host
    daily_budget: int | None = None                   # calls per rolling 24 h
    budget_action: str = "warn"                       # "warn" or "block"


DEFAULT_POLICY = HostPolicy()

POLICIES: dict[str, HostPolicy] = {
    "portal.opentopography.org": HostPolicy(
        timeout=(10.0, 120.0), retries=0, daily_budget=50, budget_action="warn"),
    "nominatim.openstreetmap.org": HostPolicy(min_interval_s=1.0),
    # Overpass: osm.py keeps mirror choice, backoff and its own total timeout.
    "overpass-api.de": HostPolicy(timeout=(10.0, 200.0), retries=0),
    "overpass.kumi.systems": HostPolicy(timeout=(10.0, 200.0), retries=0),
    "maps.mail.ru": HostPolicy(timeout=(10.0, 200.0), retries=0),
    # Google 3D Tiles are billed per request and metered by google_usage: never resend one.
    "tile.googleapis.com": HostPolicy(retries=0),
}


class BudgetExceeded(RuntimeError, UnavailableError):
    """A host's daily budget is spent and its policy blocks."""
    http_status = 503


# --- seams (tests patch these) -------------------------------------------------------------
_clock = time.monotonic
_now = time.time
_sleep = time.sleep

_local = threading.local()
_lock = threading.Lock()
_last_call: dict[str, float] = {}
_counts: dict[str, int] = {}                          # this process, since start


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def policy_for(host_or_url: str) -> HostPolicy:
    host = host_of(host_or_url) if "/" in host_or_url else host_or_url.lower()
    return POLICIES.get(host, DEFAULT_POLICY)


def is_offline() -> bool:
    return _settings.current().offline


def _under_pytest() -> bool:
    return bool(os.environ.get("PYTEST_CURRENT_TEST"))


def _retries(policy: HostPolicy) -> int:
    if _under_pytest():
        return 0
    return max(0, policy.retries)


# --- budgets -------------------------------------------------------------------------------
def usage_path() -> Path:
    env = _settings.current().net_usage_file
    return Path(env) if env else _geo_cache.CACHE_ROOT / "net_usage.json"


def _load() -> dict:
    import json
    try:
        data = json.loads(usage_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"calls": {}, "warnings": []}
    if not isinstance(data, dict):
        return {"calls": {}, "warnings": []}
    data.setdefault("calls", {})
    data.setdefault("warnings", [])
    return data


def _prune(data: dict, now: float) -> None:
    cutoff = now - WINDOW_S
    data["calls"] = {h: [t for t in ts if t > cutoff] for h, ts in data["calls"].items()}
    data["calls"] = {h: ts for h, ts in data["calls"].items() if ts}
    data["warnings"] = [w for w in data["warnings"] if w.get("t", 0) > cutoff]


def _count_and_check_budget(host: str, policy: HostPolicy, url: str) -> None:
    """Record one call for *host*; warn or raise when its daily budget is passed."""
    now = _now()
    with _lock:
        _counts[host] = _counts.get(host, 0) + 1
        data = _load()
        _prune(data, now)
        used = len(data["calls"].get(host, []))
        over = policy.daily_budget is not None and used >= policy.daily_budget
        if over and policy.budget_action == "block":
            raise BudgetExceeded(
                f"{host}: daily budget of {policy.daily_budget} calls is spent "
                f"({used} in the last 24 h)")
        data["calls"].setdefault(host, []).append(now)
        if over:
            msg = (f"{host}: call {used + 1} in 24 h passes the budget of "
                   f"{policy.daily_budget}; sending anyway")
            logger.warning(msg)
            data["warnings"].append({"t": now, "host": host, "message": msg})
        try:
            _geo_cache.atomic_write_json(usage_path(), data)
        except OSError as exc:   # a budget that cannot be saved must not stop the call
            logger.debug("net usage not saved: %s", exc)


def budget_warnings() -> list[dict]:
    """Warnings recorded in the last 24 h: ``[{"t", "host", "message"}, ...]``."""
    with _lock:
        data = _load()
        _prune(data, _now())
        return list(data["warnings"])


def usage() -> dict:
    """Calls in the last 24 h per host, with each host's budget (if any)."""
    with _lock:
        data = _load()
        _prune(data, _now())
    out = {}
    for host, ts in data["calls"].items():
        p = POLICIES.get(host)
        out[host] = {"calls_24h": len(ts), "budget": p.daily_budget if p else None}
    return out


def counters() -> dict[str, int]:
    """Calls made by this process since start, per host."""
    with _lock:
        return dict(_counts)


# --- checks --------------------------------------------------------------------------------
def check(url: str) -> None:
    """Offline and budget steps only, for calls a library (GDAL, osmnx, ...) makes."""
    host = host_of(url)
    _check_offline(host)
    _count_and_check_budget(host, policy_for(host), url)


def _check_offline(host: str) -> None:
    if is_offline():
        raise NetworkDisabled(
            f"Network access to {host or 'an external host'} is disabled: "
            f"{OFFLINE_ENV} is set. Unset {OFFLINE_ENV} to go online.")


def _wait_turn(host: str, min_interval_s: float) -> None:
    if min_interval_s <= 0:
        return
    with _lock:
        last = _last_call.get(host)
        if last is not None:
            gap = min_interval_s - (_clock() - last)
            if gap > 0:
                _sleep(gap)
        _last_call[host] = _clock()


# --- requests ------------------------------------------------------------------------------
def _session():
    import requests
    s = getattr(_local, "session", None)
    if s is None:
        s = _local.session = requests.Session()
        s.headers["User-Agent"] = USER_AGENT
    return s


def _send(method: str, url: str, **kw):
    """The one place a socket is reached (tests patch this)."""
    return _session().request(method, url, **kw)


def request(method: str, url: str, **kw):
    """Send one HTTP request under the host's policy; returns the ``requests.Response``.

    Raises :class:`NetworkDisabled` offline. Retries on ``retry_on`` status codes only; the
    last response is returned when retries run out (the caller checks the status).
    """
    host = host_of(url)
    policy = policy_for(host)
    _check_offline(host)
    _count_and_check_budget(host, policy, url)
    kw.setdefault("timeout", policy.timeout)
    headers = dict(kw.get("headers") or {})
    if not any(k.lower() == "user-agent" for k in headers):
        headers["User-Agent"] = USER_AGENT
    kw["headers"] = headers
    retries = _retries(policy)
    for attempt in range(retries + 1):
        _wait_turn(host, policy.min_interval_s)
        resp = _send(method, url, **kw)
        status = getattr(resp, "status_code", 0)
        if status == 401 and policy.daily_budget is not None:
            _note_401(host, policy)
        if status in policy.retry_on and attempt < retries:
            try:
                resp.close()
            except Exception:  # noqa: BLE001
                pass
            _sleep(policy.backoff_s * (2 ** attempt))
            continue
        return resp
    raise AssertionError("unreachable")  # pragma: no cover


def _note_401(host: str, policy: HostPolicy) -> None:
    used = len(_load()["calls"].get(host, []))
    if policy.daily_budget is not None and used > policy.daily_budget:
        logger.warning("%s answered 401 after %d calls in 24 h: probably the rate limit, "
                       "not the key", host, used)


def get(url: str, **kw):
    return request("GET", url, **kw)


def post(url: str, **kw):
    return request("POST", url, **kw)


def head(url: str, **kw):
    return request("HEAD", url, **kw)


class _PolicySession:
    """A session whose calls go through :func:`request` (for streaming and range reads)."""

    def __init__(self, host: str):
        self.host = host

    def request(self, method: str, url: str, **kw):
        return request(method, url, **kw)

    def get(self, url: str, **kw):
        return request("GET", url, **kw)

    def post(self, url: str, **kw):
        return request("POST", url, **kw)

    def head(self, url: str, **kw):
        return request("HEAD", url, **kw)


def session(host: str) -> _PolicySession:
    """A session-like object for *host*; each call applies that host's policy."""
    return _PolicySession(host_of(host) if "/" in host else host.lower())
