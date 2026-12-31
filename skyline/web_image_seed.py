"""skyline.web_image_seed — Web-sourced skyline seeds.

Sources (tried in order, results merged and deduplicated, no API key needed):
  1. Wikipedia article lead image — the canonical skyline shot for each city.
  2. Wikimedia Commons text search — broader pool of skyline images.

Position comes from ``_KNOWN_VIEWPOINTS`` (curated lat/lon per city).
Heading comes from ``_KNOWN_HEADINGS`` or, when the caller supplies it,
from ``region_bbox_center`` (more accurate).

Usage (called by region_pdf.generate_region_report)
----------------------------------------------------
    from .web_image_seed import web_skyline_seeds
    web_seeds, web_image_cache = web_skyline_seeds(
        city_name=region_name,
        max_images=3,
        cache_dir=output_pdf.parent / "web_images",
        region_bbox_center=(bbox_lat, bbox_lon),
    )
    seeds.extend(web_seeds)
    # Pass web_image_cache to _seed_multiview_registration(..., web_image_cache=web_image_cache)
"""

from __future__ import annotations

import hashlib
import logging
import math
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import requests

from geo2stl.geo import M_PER_DEG_SPHERE

if TYPE_CHECKING:
    from .region_types import SkylinePoint

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Curated viewpoints: where a photographer stands to capture the skyline.
# Used as the seed lat/lon when web images carry no GPS metadata.
# ---------------------------------------------------------------------------
_KNOWN_VIEWPOINTS: dict[str, tuple[float, float]] = {
    "cartagena":           (10.3932,  -75.4832),  # south bay, facing old city
    "chicago":             (41.8663,  -87.6069),  # Adler Planetarium pier
    "miami":               (25.7642,  -80.2086),  # Virginia Key
    "toronto":             (43.6187,  -79.3830),  # Toronto Islands
    "vancouver":           (49.3028, -123.0876),  # Lonsdale Quay
    "sydney":              (-33.8612, 151.2141),  # Mrs Macquarie's Chair
    "singapore":           ( 1.2781,  103.8618),  # Marina Bay south waterfront
    "rio_de_janeiro":      (-22.9531,  -43.1779), # Niterói waterfront
    "tel_aviv":            (32.0855,   34.7784),  # beachfront facing CBD
    "honolulu":            (21.3005, -157.8673),  # Aloha Tower waterfront
    "benidorm":            (38.5301,   -0.1290),  # south beach
    "boston":              (42.3736,  -71.0600),  # Cambridge side of Charles River
    "seattle":             (47.6300, -122.3543),  # Kerry Park, Queen Anne
    "melbourne":           (-37.8218, 144.9646),  # Southbank promenade
    "busan":               (35.1544,  129.1357),  # Gwangalli Beach
    "panama_city":         ( 8.9957,  -79.5141),  # Cinta Costera waterfront
    "hong_kong":           (22.2988,  114.1722),  # Tsim Sha Tsui waterfront
    "philadelphia":        (39.9552,  -75.1328),  # Camden NJ waterfront
    "philadelphia_pa_usa": (39.9552,  -75.1328),
}

# Bearing from each viewpoint toward the city's high-rise cluster.
# Used when region_bbox_center is not supplied by the caller.
_KNOWN_HEADINGS: dict[str, float] = {
    "cartagena":           295.0,  # south bay → old city (NW)
    "chicago":             307.0,  # Adler Pier → Loop (NW)
    "miami":                54.0,  # Virginia Key → downtown (NE)
    "toronto":              0.0,   # Islands → downtown (N)
    "vancouver":           236.0,  # Lonsdale → downtown (SW)
    "sydney":              225.0,  # Mrs Macquarie's → CBD (SW)
    "singapore":           326.0,  # Marina Bay south → CBD (NNW)
    "rio_de_janeiro":        5.0,  # Niterói → Centro (N)
    "tel_aviv":            125.0,  # beachfront → Azrieli towers (SE)
    "honolulu":             41.0,  # Aloha Tower → downtown (NE)
    "benidorm":              0.0,  # south beach → towers (N)
    "boston":              167.0,  # Cambridge → downtown (S)
    "seattle":             140.0,  # Kerry Park → downtown (SE)
    "melbourne":             0.0,  # Southbank → CBD (N)
    "busan":                60.0,  # Gwangalli → Marine City (NE)
    "panama_city":         270.0,  # Cinta Costera → towers (W)
    "hong_kong":           215.0,  # Tsim Sha Tsui → HK Island (SW)
    "philadelphia":        270.0,  # Camden → Center City (W)
    "philadelphia_pa_usa": 270.0,
}

_WIKIPEDIA_API   = "https://en.wikipedia.org/w/api.php"
_WIKIMEDIA_API   = "https://commons.wikimedia.org/w/api.php"
_UA              = "map2stl/1.0 skyline-seed (github.com/map2stl)"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Initial bearing from (lat1,lon1) to (lat2,lon2) in degrees [0,360)."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(phi2)
    y = (math.cos(phi1) * math.sin(phi2)
         - math.sin(phi1) * math.cos(phi2) * math.cos(dl))
    return (math.degrees(math.atan2(x, y)) + 360.0) % 360.0


def _url_cache_path(url: str, cache_dir: Path) -> Path:
    digest = hashlib.md5(url.encode()).hexdigest()[:12]
    return cache_dir / f"{digest}.jpg"


def _download_image(url: str, cache_dir: Path | None) -> np.ndarray | None:
    """Download URL → RGB numpy array via cv2; return None on failure."""
    try:
        import cv2  # noqa: PLC0415
    except ImportError:
        return None

    if cache_dir is not None:
        cache_path = _url_cache_path(url, cache_dir)
        if cache_path.exists():
            img = cv2.imdecode(
                np.frombuffer(cache_path.read_bytes(), dtype=np.uint8),
                cv2.IMREAD_COLOR,
            )
            if img is not None:
                return cv2.cvtColor(img, cv2.COLOR_BGR2RGB)

    try:
        resp = requests.get(url, timeout=15, headers={"User-Agent": _UA})
        resp.raise_for_status()
    except Exception as exc:  # noqa: BLE001 reason: per-item fetch or parse; one bad item must not lose the batch or run
        logger.debug("web_image download failed %s: %s", url, exc)
        return None

    raw = np.frombuffer(resp.content, dtype=np.uint8)
    img = cv2.imdecode(raw, cv2.IMREAD_COLOR)
    if img is None:
        return None

    if cache_dir is not None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_path.write_bytes(resp.content)

    return cv2.cvtColor(img, cv2.COLOR_BGR2RGB)


# ---------------------------------------------------------------------------
# Image sources
# ---------------------------------------------------------------------------

def _wikipedia_lead_image(city_name: str) -> list[dict]:
    """Return the Wikipedia article lead image for a city (0 or 1 result).

    Tries the plain city name first, then "<City> skyline".  The lead image
    on major city articles is almost always the canonical skyline shot.
    """
    display = city_name.replace("_", " ").title()
    for title in [display, f"{display} skyline"]:
        params = {
            "action": "query",
            "titles": title,
            "prop": "pageimages",
            "piprop": "thumbnail",
            "pithumbsize": 1280,
            "format": "json",
            "redirects": "1",
        }
        try:
            resp = requests.get(_WIKIPEDIA_API, params=params, timeout=10,
                                headers={"User-Agent": _UA})
            resp.raise_for_status()
            pages = resp.json().get("query", {}).get("pages", {})
            for page in pages.values():
                if page.get("pageid", -1) < 0:
                    continue  # article not found
                url = (page.get("thumbnail") or {}).get("source")
                if url:
                    return [{"url": url, "lat": None, "lon": None,
                             "title": page.get("title", title)}]
        except Exception as exc:  # noqa: BLE001 reason: per-item fetch or parse; one bad item must not lose the batch or run
            logger.debug("Wikipedia lead image failed for %r: %s", title, exc)
    return []


def _wikimedia_search(city_name: str, max_photos: int = 3) -> list[dict]:
    """Search Wikimedia Commons for skyline images (no API key needed)."""
    params = {
        "action": "query",
        "list": "search",
        "srsearch": f"{city_name.replace('_', ' ')} skyline",
        "srnamespace": "6",
        "srlimit": max_photos * 4,
        "format": "json",
    }
    try:
        resp = requests.get(_WIKIMEDIA_API, params=params, timeout=10,
                            headers={"User-Agent": _UA})
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:  # noqa: BLE001 reason: per-item fetch or parse; one bad item must not lose the batch or run
        logger.debug("Wikimedia search failed for %r: %s", city_name, exc)
        return []

    titles = [r["title"] for r in data.get("query", {}).get("search", [])]
    results = []
    for title in titles[:max_photos * 2]:
        info_params = {
            "action": "query",
            "titles": title,
            "prop": "imageinfo",
            "iiprop": "url",
            "iiurlwidth": "1280",
            "format": "json",
        }
        try:
            ir = requests.get(_WIKIMEDIA_API, params=info_params, timeout=8,
                              headers={"User-Agent": _UA})
            ir.raise_for_status()
            pages = ir.json().get("query", {}).get("pages", {})
            for page in pages.values():
                iinfo = (page.get("imageinfo") or [{}])[0]
                url = iinfo.get("thumburl") or iinfo.get("url")
                if url:
                    results.append({"url": url, "lat": None, "lon": None,
                                    "title": title})
        except Exception as exc:  # noqa: BLE001 reason: Wikimedia image info request failed; logged at debug
            logger.debug("Wikimedia image info request failed: %s", exc)
        if len(results) >= max_photos:
            break
    return results


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def commons_skyline_seeds(
    city_name: str,
    bbox_nsew: tuple[float, float, float, float],
    max_images: int = 5,
    cache_dir: Path | None = None,
) -> tuple[list[SkylinePoint], dict[str, np.ndarray]]:
    """F-WEB2: seeds from located Wikimedia Commons skyline photos, posed from their own data.

    Location from the Commons camera coordinates, heading from EXIF GPSImgDirection (else the
    bearing to the bbox centre), FOV from the 35 mm-equivalent focal length (else 60 deg).
    The registration sweep refines heading as for any seed. Writes ``commons_photos.json``
    (title, pose, author, licence) beside the images: Commons files need attribution.
    """
    import json  # noqa: PLC0415

    from .commons_photos import FETCH_WIDTH, find_skyline_photos, is_dark  # noqa: PLC0415
    from .region_types import SkylinePoint  # noqa: PLC0415

    cache_dir = Path(cache_dir) if cache_dir is not None else None
    label = city_name.replace("_", " ").strip()
    # Rank more than needed: night photos are only found after download.
    photos = find_skyline_photos(label, bbox_nsew, max_photos=max_images * 3)
    centre = ((bbox_nsew[0] + bbox_nsew[1]) / 2, (bbox_nsew[2] + bbox_nsew[3]) / 2)
    seeds: list[SkylinePoint] = []
    cache: dict[str, np.ndarray] = {}
    manifest = []
    for p in photos:
        if len(seeds) >= max_images:
            break
        img = _download_image(p.url, cache_dir)
        if img is None:
            continue
        if img.shape[1] > FETCH_WIDTH:
            # The thumbnail URL asks for FETCH_WIDTH, but Commons serves some photos (and older
            # caches hold them) at full size: 3840 px photos made every array of their seed 3.5x
            # larger and took Miami's run to 8 GB (memory audit 2026-10-05).
            import cv2  # noqa: PLC0415

            img = cv2.resize(img, (FETCH_WIDTH, round(img.shape[0] * FETCH_WIDTH / img.shape[1])),
                             interpolation=cv2.INTER_AREA)
        if is_dark(img):
            print(f"[commons_seed] skip (dark): {p.title!r}")
            continue
        name = f"commons_{len(seeds) + 1}"
        heading = p.heading_deg if p.heading_deg is not None else _bearing(p.lat, p.lon, *centre)
        fov = p.hfov_deg if p.hfov_deg is not None else 60.0
        seeds.append(SkylinePoint(name=name, lat=p.lat, lon=p.lon, heading=float(heading),
                                  source="web", score=0.8, fov=float(fov), pitch=0.0,
                                  pano_id=None))
        cache[name] = img
        manifest.append({"seed": name, "title": p.title, "page": p.page_url, "lat": p.lat,
                         "lon": p.lon, "heading_deg": heading,
                         "heading_from": "exif" if p.heading_deg is not None else "bbox centre",
                         "hfov_deg": fov, "taken": p.taken, "author": p.author,
                         "licence": p.licence, "image_px": list(img.shape[1::-1])})
        print(f"[commons_seed] {name}: {p.title!r} @ {p.lat:.5f},{p.lon:.5f} "
              f"heading {heading:.0f} fov {fov:.0f}")
    if cache_dir is not None and manifest:
        cache_dir.mkdir(parents=True, exist_ok=True)
        (cache_dir / "commons_photos.json").write_text(json.dumps(manifest, indent=1),
                                                            encoding="utf-8")
    return seeds, cache


def _outside_m(lat: float, lon: float, bbox_nsew: tuple[float, float, float, float]) -> float:
    """Distance (m) from a point to the box (0 inside)."""
    import math

    n, s, e, w = bbox_nsew
    dy = max(0.0, lat - n, s - lat) * M_PER_DEG_SPHERE
    dx = max(0.0, lon - e, w - lon) * M_PER_DEG_SPHERE * math.cos(math.radians(lat))
    return math.hypot(dx, dy)


def web_skyline_seeds(
    city_name: str,
    max_images: int = 3,
    cache_dir: Path | None = None,
    region_bbox_center: tuple[float, float] | None = None,
    bbox_nsew: tuple[float, float, float, float] | None = None,
    max_outside_m: float = 2000.0,
) -> tuple[list[SkylinePoint], dict[str, np.ndarray]]:
    """Fetch web skyline images and return (SkylinePoint list, image cache).

    Parameters
    ----------
    city_name          : Region name matching ``_KNOWN_VIEWPOINTS`` keys
                         (e.g. "cartagena", "hong_kong").
    max_images         : Maximum number of seeds to return (default 3).
    cache_dir          : Directory for downloaded image disk cache.
    region_bbox_center : (lat, lon) of city centre; improves heading accuracy.
    bbox_nsew          : the region box; a seed placed more than ``max_outside_m`` outside it
                         is dropped. Images without GPS take the city's curated viewpoint, and
                         Cartagena's sat 4.3 km east of the region (inland), so every web seed
                         there looked at the city from the wrong place (2026-10-06).
    """
    from .region_types import SkylinePoint  # noqa: PLC0415

    city_key = city_name.lower().replace(" ", "_")
    viewpoint = _KNOWN_VIEWPOINTS.get(city_key)

    # --- gather candidates from Wikipedia then Wikimedia, deduplicating ---
    candidates: list[dict] = []
    seen_urls: set[str] = set()

    def _add(items: list[dict]) -> None:
        for item in items:
            u = item.get("url") or ""
            if u and u in seen_urls:
                return
            if u:
                seen_urls.add(u)
            candidates.append(item)

    wiki_lead = _wikipedia_lead_image(city_name)
    _add(wiki_lead)
    logger.info("[web_seed] Wikipedia lead image: %d result(s) for %r",
                len(wiki_lead), city_name)

    commons_results = _wikimedia_search(city_name, max_images)
    _add(commons_results)
    logger.info("[web_seed] Wikimedia Commons: %d result(s) for %r",
                len(commons_results), city_name)

    print(f"[web_seed] {city_name!r}: {len(candidates)} total candidates "
          f"(Wikipedia + Wikimedia Commons)")

    if not candidates and viewpoint is None:
        logger.info("[web_seed] no images and no known viewpoint for %r", city_name)
        return [], {}

    # Ensure at least one seed when we have a known viewpoint but no images.
    if not candidates and viewpoint is not None:
        candidates = [{"url": None, "lat": viewpoint[0], "lon": viewpoint[1],
                       "title": f"{city_name} skyline (position-only fallback)"}]

    seeds: list[SkylinePoint] = []
    image_cache: dict[str, np.ndarray] = {}

    for idx, cand in enumerate(candidates):
        if len(seeds) >= max_images:
            break

        url = cand.get("url")
        img: np.ndarray | None = None
        if url:
            img = _download_image(url, cache_dir)
        if img is None:
            continue

        # Position: image GPS (Flickr) → known viewpoint → skip
        lat = cand.get("lat")
        lon = cand.get("lon")
        if lat is None or lon is None:
            if viewpoint is not None:
                lat, lon = viewpoint
            else:
                logger.debug("[web_seed] no location for %r, skipping", url)
                continue

        # Heading: bbox centre (accurate) → known heading table → rough N
        if region_bbox_center is not None:
            heading = _bearing(lat, lon, *region_bbox_center)
        elif city_key in _KNOWN_HEADINGS:
            heading = _KNOWN_HEADINGS[city_key]
        else:
            heading = 0.0  # due north — pipeline will correct via anchor recovery

        if bbox_nsew is not None and _outside_m(float(lat), float(lon), bbox_nsew) > max_outside_m:
            print(f"[web_seed] skip {cand.get('title', '')!r}: {lat:.4f},{lon:.4f} is "
                  f"{_outside_m(float(lat), float(lon), bbox_nsew) / 1000:.1f} km outside the region")
            continue
        seed_name = f"web_{idx + 1}"
        seed = SkylinePoint(
            name=seed_name,
            lat=float(lat),
            lon=float(lon),
            heading=float(heading),
            source="web",
            score=0.8,
            fov=80.0,
            pitch=0.0,
            pano_id=None,
        )
        seeds.append(seed)
        image_cache[seed_name] = img
        print(
            f"[web_seed] {seed_name}: {cand.get('title', '')!r}  "
            f"lat={lat:.4f} lon={lon:.4f}  heading={heading:.0f}°"
        )

    return seeds, image_cache
