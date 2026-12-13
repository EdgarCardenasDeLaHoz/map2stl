"""Photo listing, bad-photo flags and label files: the data behind /api/photos, /api/photo/flag and /api/labels."""
from __future__ import annotations

import json
import threading
from typing import TYPE_CHECKING

from footprints import name_at
from paths import (
    Conflict,
    _is_seed_frame,
    _is_seed_strip,
    _photo_files,
    flags_path,
    image_size,
    label_path,
    photo_rel,
    require_photo,
    safe_photo,
    same_photo,
)

from geo2stl.cache import atomic_write_json

if TYPE_CHECKING:
    from regions import Config

_FLAGS_LOCK = threading.Lock()
_LABELS_LOCK = threading.Lock()


def load_flags(cfg: Config) -> dict[str, dict]:
    try:
        data = json.loads(flags_path(cfg).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def list_photos(cfg: Config, include_bad: bool = False) -> list[dict]:
    """One entry per folder+stem (png, else jpg, else webp); derived outputs are hidden.
    Photos flagged bad (api_photo_flag) are left out unless `include_bad`, which lists them
    with `bad: true` (unflagged entries keep the {path, w, h} shape). A seed strip adds
    `projection: "pano_cylindrical"`. The list follows `_photo_files` order (seed roots first, strip first
    in its folder) and leaves out the single frames of a seed folder that has a strip (`_is_seed_frame`):
    they stay in `_photo_files` and open by path."""
    flags = load_flags(cfg)
    out = []
    for key, root, p in _photo_files(cfg):
        if _is_seed_frame(p):
            continue
        rel = photo_rel(key, root, p)
        bad = rel in flags
        if bad and not include_bad:
            continue
        try:
            w, h = image_size(p)
        except Exception:  # noqa: BLE001 - an unreadable image is just not listed
            continue
        out.append({"path": rel, "w": w, "h": h, **({"bad": True} if bad else {}),
                    **({"projection": "pano_cylindrical"} if _is_seed_strip(p) else {})})
    return out


def _set_flag(cfg: Config, rel: str, bad: bool, reason: str = "", keep: bool = False) -> int:
    """Write (`bad`) or remove the flag of `rel`; with `keep` an existing flag is left as it is
    (a hand reason is never overwritten). Returns the number of flagged photos."""
    import datetime
    with _FLAGS_LOCK:
        flags = load_flags(cfg)
        if bad and not (keep and rel in flags):
            flags[rel] = {"reason": reason,
                          "flagged": datetime.datetime.now().isoformat(timespec="seconds")}
        elif not bad:
            flags.pop(rel, None)
        fp = flags_path(cfg)
        atomic_write_json(fp, flags, indent=2, ensure_ascii=False)
        return len(flags)


def api_photo_flag(cfg: Config, body: dict) -> dict:
    """Mark (`bad` true) or unmark a photo as unusable; persists to `<region>_photo_flags.json`
    as {photo rel: {reason, flagged: ISO date}}. Returns {ok, bad, count_flagged}."""
    rel = body.get("photo")
    if not isinstance(rel, str) or safe_photo(cfg, rel) is None:
        return {"ok": False, "error": f"no such photo: {rel}"}
    bad = bool(body.get("bad", True))
    return {"ok": True, "bad": bad,
            "count_flagged": _set_flag(cfg, rel, bad, str(body.get("reason") or ""))}


def _owner_clash(p, rel: str) -> bool:
    """True when the label file `p` exists and its `file` field names a different photo than `rel`
    (two photos whose paths map to one file name). A file without `file` belongs to whoever asks."""
    try:
        owner = json.loads(p.read_text(encoding="utf-8")).get("file")
    except (OSError, ValueError, AttributeError):
        return False
    return isinstance(owner, str) and not same_photo(owner, rel)


def _read_label_doc(p) -> dict:
    """The label file `p` as a dict; {} when missing, unreadable or not a JSON object."""
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def api_get_labels(cfg: Config, rel: str) -> dict:
    """Saved pairs of photo `rel` (BadRequest without one); none for a photo that has no file, or whose
    label file belongs to another photo with the same file name. Unknown photos are not a 404 here:
    the page asks for labels of whatever it lists, and a stale name simply has none."""
    p = label_path(cfg, rel)
    if not p.is_file() or _owner_clash(p, rel):
        return {"photo": rel, "labels": []}
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        doc = None
    if not isinstance(doc, dict):          # valid JSON that is not an object (or garbage): treat as empty
        return {"photo": rel, "labels": []}
    if isinstance(doc.get("labels"), list):      # a skyline row never belongs to a label file (see `api_save_labels`)
        doc["labels"] = [r for r in doc["labels"] if not (isinstance(r, dict) and r.get("source") == "skyline")]
    return doc


def api_get_skyline(cfg: Config, rel: str) -> dict:
    """Read-only skyline pairs of a seed strip (`seeds.skyline_pairs`), for the page's cyan auto dots. Never
    saved (`api_save_labels` drops them). Unknown photo: NotFound; a photo with none (or no report): empty."""
    from seeds import skyline_pairs
    photo = require_photo(cfg, rel)
    try:
        return {"photo": rel, "skyline": skyline_pairs(photo, cfg)}
    except (OSError, ValueError, KeyError, TypeError):
        return {"photo": rel, "skyline": []}


def api_save_labels(cfg: Config, body: dict) -> dict:
    rel = body.get("photo")
    photo = require_photo(cfg, rel)
    w, h = body.get("image_px") or image_size(photo)
    fc = cfg.footprints()
    labels = []
    for lab in body.get("labels", []):
        if lab.get("source") == "skyline":      # read-only reference points: never written to the label file
            continue
        lat, lon = float(lab["lat"]), float(lab["lon"])
        nm = name_at(fc, lat, lon)
        row = {"label": str(lab.get("label") or nm or "P"), "osm_names": [nm] if nm else [],
               "x": float(lab["x"]), "y": float(lab["y"]), "lat": lat, "lon": lon}
        if lab.get("h_ellipsoid_m") is not None:
            row["h_ellipsoid_m"] = float(lab["h_ellipsoid_m"])
        if lab.get("auto"):
            row["auto"] = True
        labels.append(row)
    cam = body.get("camera")
    if isinstance(cam, dict) and (cam.get("column_only") or cam.get("elev_m") is None):
        body, cam = {k: v for k, v in body.items() if k != "camera"}, None   # a column-only pose is not a camera
    is_pano = _is_seed_strip(photo) or (isinstance(cam, dict) and cam.get("projection") == "pano_cylindrical")
    doc = {"region": cfg.region, "file": rel, "image_px": [int(w), int(h)],
           "projection": "pano_cylindrical" if is_pano else "pinhole", "labels": labels}
    p = label_path(cfg, rel)
    if isinstance(cam, dict) and cam:  # the solved camera, so the page can draw buildings without re-solving
        doc["camera"] = cam
        doc["camera_source"] = str(body.get("camera_source") or "solve")
    elif "camera" not in body:         # an edit with no camera: keep the stored one, marked stale (explicit null deletes)
        old = _read_label_doc(p)
        if isinstance(old.get("camera"), dict) and old["camera"]:
            doc["camera"] = old["camera"]
            doc["camera_source"] = old.get("camera_source", "solve")
            doc["camera_stale"] = True
    with _LABELS_LOCK:
        if _owner_clash(p, rel):
            raise Conflict(f"{p.name} already holds the labels of another photo; rename one of the two")
        atomic_write_json(p, doc, indent=2, ensure_ascii=False)
    return {"ok": True, "saved": str(p), "n": len(labels)}


def _photo_rgb(cfg: Config, rel: str):
    import cv2
    photo = require_photo(cfg, rel)
    img = cv2.imread(str(photo), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"cannot read photo: {rel}")
    return cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
