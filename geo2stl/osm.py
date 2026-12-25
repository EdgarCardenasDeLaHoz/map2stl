"""Overpass (OpenStreetMap) endpoints and osmnx configuration shared by every OSM fetcher.

City layers (``city2stl.fetch``) and trails (``geo2stl.trails``) both query
Overpass through osmnx; the mirror list, the health probe and the per-mirror
osmnx settings live here so the two cannot drift apart. ``overpass_query`` is
the raw-QL client (mirror rotation, pacing, backoff) for callers that need one
request per selector rather than osmnx (the align tools).

``install_dns_pin`` replaces osmnx's IPv4-only host pin (``osmnx._http._config_dns``)
with ``pin_overpass_host``, which pins each Overpass host to the first of its
addresses, IPv6 or IPv4, that accepts a connection. ``use_overpass_endpoint`` and
``city2stl.osm_raster`` install it before any osmnx query.
"""

from __future__ import annotations

import logging
import socket
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

# Overpass base URLs (osmnx appends /interpreter automatically).
# overpass-api.de is canonical but suffers frequent timeouts. On 2026-10-17 all three of the
# first entries were down at once (overpass-api.de read timeout, kumi.systems 500, mail.ru 504)
# while private.coffee answered in 1.8 s, so it is listed as a fourth mirror.
OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api",
    "https://overpass.kumi.systems/api",
    "https://maps.mail.ru/osm/tools/overpass/api",
    "https://overpass.private.coffee/api",
]

# The status probe's budget. Generous because a healthy mirror under load still
# takes ~10 s to answer /status — probing at 8 s rejected the only working
# mirror during an outage of the other two. Short enough that walking the whole
# list costs well under a minute when they are all down.
PROBE_TIMEOUT_S = 20.0

# Connecting is separate from the query budget: a mirror that does not accept
# the connection within this is down, and waiting the full query budget for it
# (seen: overpass-api.de stalling 300 s mid-fetch) only delays the fail-over.
CONNECT_TIMEOUT_S = 10


def healthy_overpass_endpoints() -> list[str]:
    """Overpass mirrors that answered ``/status``, in preference order.

    ``/status`` is the endpoint Overpass provides for this, and its status code
    is checked: a bare ``requests.head`` on the base URL does not raise on a 502,
    so a mirror that was up but broken used to be selected while a healthy one
    sat untried further down the list.

    The probe identifies itself the way the queries will (osmnx's user agent).
    overpass-api.de answers a bare ``python-requests`` user agent with 406, so
    the canonical instance was otherwise marked unhealthy on every fetch.
    """
    import requests

    try:
        import osmnx as ox
        headers = {"User-Agent": ox.settings.http_user_agent}
    except Exception:  # pragma: no cover - osmnx is a hard dependency of the callers
        headers = {}

    def probe(endpoint: str) -> bool:
        _REACHED[endpoint] = False
        try:
            resp = requests.get(f"{endpoint}/status", headers=headers, timeout=PROBE_TIMEOUT_S)
            _REACHED[endpoint] = True
            resp.raise_for_status()
            return True
        except Exception as e:
            logger.warning("Overpass endpoint %s not healthy: %s", endpoint, type(e).__name__)
            return False

    # Probes run in parallel and are remembered for PROBE_MEMORY_S: one slow mirror cost
    # a 10 s timeout per fetch, and a city load fetches buildings, lakes, railways and
    # green within seconds of each other (Miami, 2026-10-03: six probes in 70 s).
    now = time.monotonic()
    with _PROBE_LOCK:
        stale = [e for e in OVERPASS_ENDPOINTS
                 if now - _PROBED.get(e, (-1e9, False))[0] >= PROBE_MEMORY_S]
        if stale:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(len(stale)) as pool:
                for e, ok in zip(stale, pool.map(probe, stale), strict=True):
                    _PROBED[e] = (time.monotonic(), ok)
        up = [e for e in OVERPASS_ENDPOINTS if _PROBED[e][1]]
    healthy: list[str] = []
    recently_failed: list[str] = []
    for endpoint in up:
        if now - _FAILED_AT.get(endpoint, -1e9) < FAILURE_MEMORY_S:
            recently_failed.append(endpoint)
        else:
            healthy.append(endpoint)
    # A mirror can answer /status yet time out on real queries (overpass-api.de, 2026-10-02:
    # ~100 s per request before the next mirror was tried). One that failed a real query in the
    # last FAILURE_MEMORY_S goes last, so it is only tried when nothing else is up.
    return healthy + recently_failed


def unconfirmed_overpass_endpoints() -> list[str]:
    """Every mirror, for when :func:`healthy_overpass_endpoints` found none.

    ``/status`` can fail while real queries still work (2026-10-17: maps.mail.ru answered it
    with 504 and kumi with 500, yet mail.ru served all nine layers of a city fetch). A mirror
    whose last probe got any HTTP answer comes before one that did not answer at all, and one
    that recently failed a real query comes last. The caller's per-layer fail-over does the rest.
    """
    now = time.monotonic()

    def rank(endpoint: str) -> tuple[bool, bool]:
        recent = now - _FAILED_AT.get(endpoint, -1e9) < FAILURE_MEMORY_S
        return recent, not _REACHED.get(endpoint, False)

    return sorted(OVERPASS_ENDPOINTS, key=rank)


#: How long a mirror that failed a real query is tried last.
FAILURE_MEMORY_S = 600.0
#: How long a /status probe result is reused.
PROBE_MEMORY_S = 120.0
_PROBED: dict[str, tuple[float, bool]] = {}
#: Mirrors whose last /status probe got any HTTP response (the host is reachable).
_REACHED: dict[str, bool] = {}
_PROBE_LOCK = threading.Lock()
_FAILED_AT: dict[str, float] = {}


def mark_overpass_failure(endpoint: str) -> None:
    """Remember that *endpoint* failed a real query (see :func:`healthy_overpass_endpoints`).

    Its host's address pin is dropped too, so the next query to it re-checks which address
    still connects.
    """
    _FAILED_AT[endpoint] = time.monotonic()
    _PINS.pop(urlparse(endpoint).hostname or "", None)


# ---------------------------------------------------------------------------
# Host pin (osmnx)
# ---------------------------------------------------------------------------
# osmnx 2.x pins the Overpass host before every query (``osmnx._http._config_dns``): it resolves
# the name with ``socket.gethostbyname``, which is IPv4 only, and patches ``socket.getaddrinfo``
# process-wide so every later connection to that host, the /status probe included, goes to that
# one IPv4 address. The point is to keep the /status slot check and the query on the same server
# of a round-robin. From a network where IPv4 to overpass-api.de is down and IPv6 works (this
# PC, 2026-10-08: ``curl -4`` cannot connect, ``curl -6`` answers in 0.3 s) every osmnx query
# then ended in ConnectTimeout. ``pin_overpass_host`` keeps the one-server pin but picks the
# first of the host's addresses, in the resolver's order (IPv6 first where the OS prefers it),
# that accepts a TCP connection, and leaves the host unpinned when none does.

#: TCP connect budget per address when choosing the address to pin.
PIN_CONNECT_TIMEOUT_S = 3.0
#: How long a chosen address is reused before the host is checked again.
PIN_MEMORY_S = 600.0
#: hostname -> (monotonic time chosen, pinned IP or None for "unpinned").
_PINS: dict[str, tuple[float, str | None]] = {}
_PIN_LOCK = threading.Lock()
#: The resolver the pin delegates to (osmnx's saved original once :func:`install_dns_pin` ran).
_original_getaddrinfo = socket.getaddrinfo


def _tcp_connects(sockaddr, family: int, timeout_s: float) -> bool:
    try:
        with socket.socket(family, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout_s)
            sock.connect(sockaddr)
        return True
    except OSError:
        return False


def reachable_address(hostname: str, port: int = 443,
                      timeout_s: float = PIN_CONNECT_TIMEOUT_S) -> str | None:
    """The first of *hostname*'s addresses (resolver order) that accepts a TCP connection."""
    try:
        infos = _original_getaddrinfo(hostname, port, 0, socket.SOCK_STREAM)
    except OSError:
        return None
    tried: set[str] = set()
    for family, _type, _proto, _canon, sockaddr in infos:
        ip = sockaddr[0]
        if ip in tried:
            continue
        tried.add(ip)
        if _tcp_connects(sockaddr, family, timeout_s):
            return ip
        logger.warning("Overpass host %s: %s did not accept a connection in %.0f s",
                       hostname, ip, timeout_s)
    return None


def pin_overpass_host(url: str) -> None:
    """Drop-in for ``osmnx._http._config_dns``: pin *url*'s host to an address that connects.

    The choice is remembered for ``PIN_MEMORY_S`` (and dropped by
    :func:`mark_overpass_failure`); with no address connecting the host stays unpinned, so
    requests resolves it as usual.
    """
    parts = urlparse(url)
    host = parts.hostname
    if not host:
        return
    port = parts.port or (80 if parts.scheme == "http" else 443)
    with _PIN_LOCK:
        hit = _PINS.get(host)
        if hit is not None and time.monotonic() - hit[0] < PIN_MEMORY_S:
            return
        ip = reachable_address(host, port)
        _PINS[host] = (time.monotonic(), ip)
    logger.info("Overpass host %s pinned to %s", host, ip or "nothing (unpinned)")


def _pinned_getaddrinfo(*args, **kwargs):
    """``socket.getaddrinfo`` with pinned hosts swapped for their address.

    Falls back to the host name when the pinned address does not fit the call (an IPv6
    pin asked for ``AF_INET`` only).
    """
    host = args[0] if args else kwargs.get("host")
    pin = _PINS.get(host) if isinstance(host, str) else None
    if pin is not None and pin[1]:
        if args:
            pinned_args, pinned_kwargs = (pin[1], *args[1:]), kwargs
        else:
            pinned_args, pinned_kwargs = args, {**kwargs, "host": pin[1]}
        try:
            return _original_getaddrinfo(*pinned_args, **pinned_kwargs)
        except socket.gaierror:
            pass
    return _original_getaddrinfo(*args, **kwargs)


def install_dns_pin(ox=None) -> None:
    """Make osmnx pin hosts with :func:`pin_overpass_host` instead of its IPv4-only pin.

    Idempotent. *ox* is the osmnx module (imported when omitted); a stand-in without
    ``_http`` (tests) is left alone. Undoes an osmnx pin already in place.
    """
    global _original_getaddrinfo
    if ox is None:
        try:
            import osmnx as ox
        except ImportError:  # pragma: no cover - osmnx is a hard dependency of the callers
            return
    http = getattr(ox, "_http", None)
    if http is None or not hasattr(http, "_config_dns"):
        return
    with _PIN_LOCK:
        if http._config_dns is pin_overpass_host and socket.getaddrinfo is _pinned_getaddrinfo:
            return
        resolver = getattr(http, "_original_getaddrinfo", socket.getaddrinfo)
        if resolver is not _pinned_getaddrinfo:  # never delegate to ourselves
            _original_getaddrinfo = resolver
        http._config_dns = pin_overpass_host
        socket.getaddrinfo = _pinned_getaddrinfo


def use_osmnx_cache_folder(ox) -> None:
    """Keep osmnx's own HTTP cache in ``<CACHE_ROOT>/osmnx_raw``.

    osmnx writes every raw Overpass answer to ``settings.cache_folder`` (default
    ``./cache`` under the working directory): 2.9 GB of ``<sha1>.json`` files had piled
    up at the cache root and in the project folder, in OneDrive, with nothing reading
    or pruning them (cache audit, 2026-12-24). The app's own ``osm`` entries are the
    cache; this folder only has to be out of the project tree.
    """
    import geo2stl.cache as _gc
    try:
        ox.settings.cache_folder = str(Path(_gc.CACHE_ROOT) / "osmnx_raw")
    except AttributeError:   # a stand-in without settings (tests)
        pass


def use_overpass_endpoint(ox, endpoint: str, query_timeout_s: float) -> None:
    """Point osmnx at ``endpoint`` with bounded connect and query timeouts.

    osmnx's rate limiter polls ``{overpass_url}/status`` and sleeps until the
    server reports a free slot. Only the official instance publishes that in the
    format osmnx parses; against a third-party mirror the parse yields no slot
    and osmnx re-polls indefinitely (a ~56 s Cartagena fetch once sat for 55
    minutes). Rate-limit only the endpoint whose protocol osmnx speaks.

    requests takes ``(connect, read)``; osmnx also formats ``requests_timeout``
    into the query's ``[timeout:]`` clause, so that clause is fixed here.

    Also swaps osmnx's IPv4-only host pin for :func:`pin_overpass_host`
    (:func:`install_dns_pin`).
    """
    install_dns_pin(ox)
    use_osmnx_cache_folder(ox)
    ox.settings.overpass_url = endpoint
    ox.settings.overpass_rate_limit = endpoint.startswith("https://overpass-api.de")
    ox.settings.requests_timeout = (CONNECT_TIMEOUT_S, query_timeout_s)
    ox.settings.overpass_settings = f"[out:json][timeout:{int(query_timeout_s)}]{{maxsize}}"


def configure_osmnx(ox=None, query_timeout_s: float = 180) -> str | None:
    """Point osmnx at the first healthy mirror (:func:`use_overpass_endpoint`).

    For one-shot osmnx callers (``city2stl/osm_raster.py``, the align tool, ML and
    eval scripts) that do not run :func:`city2stl.fetch.fetch_osm_data`'s mirror
    loop. Mirror health is remembered for a while, so calling it before every query
    is cheap. Returns the endpoint, or None when osmnx is missing or no mirror
    answered (osmnx then keeps its own default, with the host pin installed).
    """
    if ox is None:
        try:
            import osmnx as ox
        except ImportError:
            return None
    install_dns_pin(ox)
    use_osmnx_cache_folder(ox)
    endpoints = healthy_overpass_endpoints() or unconfirmed_overpass_endpoints()
    if not endpoints:
        return None
    use_overpass_endpoint(ox, endpoints[0], query_timeout_s)
    return endpoints[0]


# ---------------------------------------------------------------------------
# Raw Overpass QL (no osmnx)
# ---------------------------------------------------------------------------

#: Interpreter URLs for raw queries, one per mirror in :data:`OVERPASS_ENDPOINTS`.
OVERPASS_INTERPRETER_URLS = tuple(f"{e}/interpreter" for e in OVERPASS_ENDPOINTS)

_last_overpass_call = [0.0]


def overpass_wait(min_gap_s: float) -> None:
    """Hold back until *min_gap_s* has passed since the last raw Overpass request.

    The public endpoints hand out a few concurrent slots per client and answer
    429 once they are gone, so a caller firing many queries spaces them out.
    The clock is shared by every raw query in the process.
    """
    import time
    gap = min_gap_s - (time.monotonic() - _last_overpass_call[0])
    if gap > 0:
        time.sleep(gap)
    _last_overpass_call[0] = time.monotonic()


def overpass_backoff(attempt: int, backoff_s: float) -> None:
    """Sleep after failed attempt *attempt*, doubling from *backoff_s* (capped at 8x)."""
    import time
    time.sleep(backoff_s * (2 ** min(attempt, 3)))
    _last_overpass_call[0] = time.monotonic()


class OverpassRemarkError(RuntimeError):
    """An Overpass mirror answered HTTP 200 with a ``remark`` and no elements.

    That is how an overloaded mirror reports "runtime error: Query timed out" or "out of
    memory": a valid JSON body with ``"elements": []``, indistinguishable from "nothing
    matched" unless the remark is read. Treated as a failed request so the next mirror is tried.
    """


_REMARK_FAILURE_WORDS = ("error", "timed out", "timeout", "out of memory", "too many requests",
                         "rate_limited", "exceeded")


def check_overpass_remark(body) -> None:
    """Raise :class:`OverpassRemarkError` for an Overpass JSON body that is a failure in
    disguise: a ``remark`` naming an error / timeout / memory limit and no ``elements``,
    or a ``runtime error`` beside elements (a query that timed out or ran out of memory
    mid-output returns what it had so far: a partial layer). Any other remark beside
    real elements is only a warning and passes."""
    if not isinstance(body, dict):
        return
    remark = str(body.get("remark") or "")
    if body.get("elements"):
        if "runtime error" in remark.lower():
            raise OverpassRemarkError(f"Overpass answered a partial result: {remark}"[:300])
        return
    if remark and any(w in remark.lower() for w in _REMARK_FAILURE_WORDS):
        raise OverpassRemarkError(f"Overpass remarked with no data: {remark}")


#: A mirror whose data (``osm3s.timestamp_osm_base``) is older than this is lagging. Seen
#: 2026-12-24: kumi.systems and private.coffee served OSM as of 31 May 2026, and a Granada
#: refresh fell through to one and replaced the cache with 4,496 fewer buildings and parts.
MAX_DATA_LAG_S = 2 * 86400.0
#: Endpoint -> epoch seconds of its data, learned from every answer osmnx parses.
_DATA_BASE: dict[str, float] = {}
_REQUIRE_CURRENT = 0
_REQUIRE_LOCK = threading.Lock()


def _endpoint_of(url: str) -> str | None:
    for e in OVERPASS_ENDPOINTS:
        if url and url.startswith(e):
            return e
    return None


def note_data_base(endpoint: str | None, body) -> float | None:
    """Record ``endpoint``'s data date from an Overpass JSON ``body``; returns its age in
    seconds (None when the body has no date)."""
    try:
        stamp = body["osm3s"]["timestamp_osm_base"]
    except (KeyError, TypeError):
        return None
    from datetime import datetime
    base = datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()
    if endpoint:
        _DATA_BASE[endpoint] = base
    return time.time() - base


def lagging_overpass_endpoints() -> set[str]:
    """Mirrors whose last answer carried data older than :data:`MAX_DATA_LAG_S`."""
    cutoff = time.time() - MAX_DATA_LAG_S
    return {e for e, base in _DATA_BASE.items() if base < cutoff}


def current_data_last(endpoints: list[str]) -> list[str]:
    """``endpoints`` with the known-lagging mirrors moved to the end (order kept otherwise)."""
    lag = lagging_overpass_endpoints()
    return [e for e in endpoints if e not in lag] + [e for e in endpoints if e in lag]


class require_current_data:
    """While active, an answer from a lagging mirror is a failure (the next mirror is tried),
    and osmnx's own response cache is off: a refresh must not replace cached data with an
    older copy of OSM. osmnx caches every Overpass answer on disk with no expiry, keyed by
    the query, so a refresh repeating a months-old query got the months-old answer back
    without a request (Granada, 2026-12-24: no way newer than id 1,549,338,116)."""

    _saved_use_cache: bool | None = None

    def __enter__(self):
        global _REQUIRE_CURRENT
        with _REQUIRE_LOCK:
            if _REQUIRE_CURRENT == 0:
                ox = _osmnx()
                if ox is not None:
                    require_current_data._saved_use_cache = ox.settings.use_cache
                    ox.settings.use_cache = False
            _REQUIRE_CURRENT += 1
        return self

    def __exit__(self, *exc):
        global _REQUIRE_CURRENT
        with _REQUIRE_LOCK:
            _REQUIRE_CURRENT -= 1
            if _REQUIRE_CURRENT == 0 and require_current_data._saved_use_cache is not None:
                ox = _osmnx()
                if ox is not None:
                    ox.settings.use_cache = require_current_data._saved_use_cache
                require_current_data._saved_use_cache = None
        return False


def _osmnx():
    try:
        import osmnx as ox
    except ImportError:  # pragma: no cover - osmnx is a hard dependency of the callers
        return None
    return ox


def overpass_query(
    query: str,
    *,
    urls: tuple[str, ...] | list[str] = OVERPASS_INTERPRETER_URLS,
    attempts: int = 6,
    timeout_s: float = 180,
    min_gap_s: float = 0.0,
    backoff_s: float = 0.0,
    user_agent: str | None = None,
) -> list[dict]:
    """POST one Overpass QL *query* and return its ``elements``.

    Attempt *k* goes to ``urls[k % len(urls)]``, paced by :func:`overpass_wait`
    (*min_gap_s*) and, when *backoff_s* > 0, followed by :func:`overpass_backoff`
    on failure. The read timeout is *timeout_s* + 30 s (the query's own
    ``[timeout:]`` is the caller's). Raises the last error once every attempt
    has failed; 429 and 504 are routine on the public mirrors.
    """
    import requests

    headers = {"User-Agent": user_agent} if user_agent else {}
    attempts = max(1, int(attempts))
    last: Exception = RuntimeError("no attempt made")
    for attempt in range(attempts):
        url = urls[attempt % len(urls)]
        overpass_wait(min_gap_s)
        try:
            response = requests.post(url, data={"data": query},
                                     timeout=(20, timeout_s + 30), headers=headers)
            response.raise_for_status()
            body = response.json()
            check_overpass_remark(body)
            return body.get("elements", [])
        except Exception as exc:  # noqa: BLE001 - retried on the next mirror
            last = exc
            if backoff_s > 0 and attempt + 1 < attempts:
                overpass_backoff(attempt, backoff_s)
    raise last


# Tags that osmnx would let overwrite an element's own fields: it merges every tag into the
# element (``way.update(way.pop("tags"))``), so a tag ``id=440`` (Cartagena's building import
# carries one) replaced the OSM id, the building came back as ``way/440``, and buildings sharing a
# tag id collapsed into one in the building/part dedup. ``element`` and a relation's ``members``
# would break the same way.
_CLASHING_TAGS = ("id", "element", "members")


def keep_element_fields(elements: list) -> list:
    """Move tags that clash with osmnx's element fields to ``tag:<key>`` (in place; returns it)."""
    for el in elements:
        tags = el.get("tags")
        if tags:
            for key in _CLASHING_TAGS:
                if key in tags:
                    tags[f"tag:{key}"] = tags.pop(key)
    return elements


def _protect_element_fields() -> None:
    """Wrap osmnx's feature builder with :func:`keep_element_fields`, once per process.

    It wraps the step that reads the elements rather than the network answer, so answers osmnx
    replays from its own disk cache are fixed too.
    """
    try:
        from osmnx import features
    except ImportError:  # a stand-in osmnx (tests) has nothing to wrap
        return
    orig = getattr(features, "_process_features", None)
    if orig is None or getattr(orig, "_fields_kept", False):
        return

    def process(elements, query_tag_keys):
        return orig(keep_element_fields(elements), query_tag_keys)

    process._fields_kept = True
    features._process_features = process


def guard_osmnx_responses(ox) -> None:
    """Make osmnx fail on an Overpass "remark, no elements" or non-JSON answer, once per process.

    osmnx 2.1 only logs the remark and returns the JSON, so an overloaded mirror's "Query timed
    out" came back as an empty result, then as ``InsufficientResponseError`` ("nothing matched"),
    and an empty layer was cached as truth (Snowbird, 2026-12). The wrapper raises instead, which
    the city and trails fetchers report as a failure and the mirror loop retries elsewhere.
    """
    _protect_element_fields()
    try:
        from osmnx import _http
    except ImportError:  # a stand-in osmnx (tests) has nothing to wrap
        return
    if getattr(_http._parse_response, "_remark_checked", False):
        return
    orig = _http._parse_response

    from osmnx._errors import InsufficientResponseError

    def parse(response):
        try:
            body = orig(response)
        except InsufficientResponseError as exc:
            # osmnx raises this from _parse_response only when a 200 answer is not JSON:
            # a mirror's "at capacity" HTML page, not an area with nothing mapped.
            raise OverpassRemarkError(f"Overpass answered a non-JSON page: {exc}"[:300]) from exc
        check_overpass_remark(body)
        age = note_data_base(_endpoint_of(getattr(response, "url", "") or ""), body)
        if _REQUIRE_CURRENT and age is not None and age > MAX_DATA_LAG_S:
            raise OverpassRemarkError(
                f"Overpass mirror data is {age / 86400:.0f} days old ({response.url})"[:300])
        return body

    parse._remark_checked = True
    _http._parse_response = parse
