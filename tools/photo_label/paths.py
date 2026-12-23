"""Repo paths, the photo-folder layout and the file names beside a photo (labels, flags, depth, guesses).

Also puts the repo root and this folder on `sys.path`, so every sibling module can import `city2stl` and `geo2stl`."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from regions import Config

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
for _p in (REPO_ROOT, HERE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
from geo2stl import cache as _geo_cache  # noqa: E402  (needs REPO_ROOT on sys.path)

_CACHE_ROOT = Path(_geo_cache.CACHE_ROOT)   # MAP2STL_CACHE, else <repo>/cache
IMG_EXT = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
DEFAULT_OSM = _CACHE_ROOT / "5d947d851a9f2b205205e503611a5df310e7e87e.json"
DEFAULT_DEM = _CACHE_ROOT / "opentopo" / "d6eb6dd762c161a4afb3471521b53e14.tif"
DEFAULT_PHOTOS = REPO_ROOT / "runs" / "photo"
ANNOTATIONS = REPO_ROOT / "city2stl" / "skyline" / "sites" / "annotations"
SKYLINE_REPORTS = REPO_ROOT / "city2stl" / "skyline" / "runs" / "region_reports"   # read-only: `seeds.skyline_pairs`
REGIONS_FILE = HERE / "regions.json"
MODEL_DIR = REPO_ROOT / "runs" / "photo_label_model"
TILES_CACHE_DIR = REPO_ROOT / "runs" / "photo_label_tiles"


class BadRequest(ValueError):
    """A request the server cannot act on (missing or malformed field): HTTP 400."""


class NotFound(ValueError):
    """The request names something that does not exist (an unknown photo): HTTP 404."""


class Conflict(ValueError):
    """The request clashes with what is stored (two photos mapping to one label file): HTTP 409."""


def image_size(path: Path) -> tuple[int, int]:
    from PIL import Image
    with Image.open(path) as im:
        return im.size


_EXT_RANK = {".png": 0, ".jpg": 1, ".jpeg": 1, ".webp": 2}
_DERIVED = re.compile(r"^(overlay|landmarks_)|_depth|_labels|_baseline|_roofwall", re.I)
_SEED_NONFRAME = re.compile(r"^pano_|_(mask|seg)$", re.I)   # masks / segmentations beside the frames (pano.png is the strip photo)


def _is_seed_nonframe(p: Path) -> bool:
    """True for masks and segmentations (`pano_seg`, `*_mask`, `*_seg`) inside `03_seeds/seed_*/`; the stitched
    strip `pano.png` is a photo (cylindrical pose, see `pano_seed`)."""
    return p.parent.parent.name == "03_seeds" and bool(_SEED_NONFRAME.search(p.stem))


def _is_seed_strip(p: Path) -> bool:
    """True for `03_seeds/seed_*/pano.png`, the stitched 360 deg strip (listed with a cylindrical pose)."""
    return p.name.lower() == "pano.png" and p.parent.parent.name == "03_seeds"


def _is_seed_frame(p: Path) -> bool:
    """True for a single pinhole frame (`N_HHH.png`) of a seed folder that also holds the stitched strip
    `pano.png`: the page lists the strip instead (`photos.list_photos`), but `_photo_files`, `pano_seed`
    and `safe_photo` still know the frame, since registration and screening use it with its known camera."""
    return (p.parent.parent.name == "03_seeds" and not _is_seed_strip(p)
            and any((p.parent / f"pano{e}").is_file() for e in (".png", ".jpg", ".jpeg", ".webp")))


def _natural(s: str) -> list:
    """Sort key putting `seed_2` before `seed_10`."""
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def _photo_files(cfg: Config) -> list[tuple[str, Path, Path]]:
    """(root key, root folder, file) per folder+stem across the roots (png, else jpg, else webp).

    Order: the roots as `regions.json` lists them (`cfg.photo_roots`; Cartagena has `seeds` before `commons`),
    then folder, then inside a folder the stitched strip (`_is_seed_strip`) first and the rest by name. A root
    nested inside another (granada `commons` under `runs/photo`) is listed only under its own key."""
    best: dict[tuple, tuple[str, Path, Path]] = {}
    for key, root in cfg.photo_roots.items():
        if not root.is_dir():
            continue
        nested = [r for r in cfg.photo_roots.values() if root in r.parents]   # a root inside this one lists its own files
        for p in sorted(root.rglob("*")):
            ext = p.suffix.lower()
            if ext not in IMG_EXT or _DERIVED.search(p.stem) or _is_seed_nonframe(p) or any(r in p.parents for r in nested):
                continue
            k = (key, p.parent, p.stem)
            if k not in best or _EXT_RANK[ext] < _EXT_RANK[best[k][2].suffix.lower()]:
                best[k] = (key, root, p)
    order = {k: i for i, k in enumerate(cfg.photo_roots)}
    return sorted(best.values(), key=lambda t: (order[t[0]], _natural(t[2].parent.relative_to(t[1]).as_posix()),
                                                not _is_seed_strip(t[2]), _natural(t[2].name)))


def photo_rel(key: str, root: Path, p: Path) -> str:
    rel = p.relative_to(root).as_posix()
    return f"{key}/{rel}" if key else rel


def flags_path(cfg: Config) -> Path:
    """Bad-photo flags of a region, beside its label files."""
    return cfg.annotations_dir / f"{cfg.region}_photo_flags.json"


def safe_photo(cfg: Config, rel: str) -> Path | None:
    """The image file `rel` names inside one of the photo roots, else None.

    A keyed root owns the paths starting `<key>/`; the unkeyed root takes everything else.
    """
    cands = [(root, rel[len(key) + 1:]) for key, root in cfg.photo_roots.items()
             if key and rel.startswith(key + "/")]
    if "" in cfg.photo_roots:
        cands.append((cfg.photo_roots[""], rel))
    for root, sub in cands:
        base = root.resolve()
        p = (base / sub).resolve()
        if base in p.parents and p.suffix.lower() in IMG_EXT and p.is_file():
            return p
    return None


def require_photo(cfg: Config, rel) -> Path:
    """The image file `rel` names (see `safe_photo`); BadRequest when `rel` is missing or not a string,
    NotFound when no such photo exists."""
    if not isinstance(rel, str) or not rel:
        raise BadRequest("missing photo")
    photo = safe_photo(cfg, rel)
    if photo is None:
        raise NotFound(f"no such photo: {rel}")
    return photo


def label_path(cfg: Config, rel: str) -> Path:
    """The label file of photo `rel`, `<region>_<rel without suffix, runs of other characters as _>.json`.

    Different photos can collapse to one name (`a/b.jpg` and `a_b.jpg`); the names are kept as they are
    so existing files keep their photo, and `photos.py` refuses to read or overwrite a file whose
    own `file` field names another photo (`label_owner_matches`)."""
    if not isinstance(rel, str) or not rel:
        raise BadRequest("missing photo")
    stem = Path(rel).with_suffix("").as_posix()
    safe = re.sub(r"[^A-Za-z0-9_-]+", "_", stem).strip("_") or "photo"
    return cfg.annotations_dir / f"{cfg.region}_{safe}.json"


def mtime_ns(p: Path) -> int:
    """mtime of a file, or the newest `heights.json` of a seed-export folder; 0 when absent."""
    files = [*p.glob("seed_*/heights.json"), p / "heights.json"] if p.is_dir() else [p]
    return max((f.stat().st_mtime_ns for f in files if f.is_file()), default=0)


def same_photo(a: str, b: str) -> bool:
    """Whether two photo paths are one photo: equal up to the extension (png / jpg / webp of a stem are one entry)."""
    return Path(a).with_suffix("").as_posix() == Path(b).with_suffix("").as_posix()


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _guess_cache_path(photo: Path) -> Path:
    return photo.with_name(photo.stem + "_guesses.json")


def depth_path(photo: Path) -> Path:
    return photo.with_name(photo.stem + "_depth.npy")


def _abs(p) -> Path:
    p = Path(p)
    return p if p.is_absolute() else REPO_ROOT / p
