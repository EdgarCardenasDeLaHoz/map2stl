"""Reading a skyline report's ``report_summary.json`` sidecar without importing skyline.

``skyline.service.run_region`` writes the sidecar beside ``heights.json``; the export path
(``panorama_heights``) and the skyline readers both read it through :func:`read_sidecar`
(F-PHOTOLABEL step 4 moved it here from ``skyline.report_index``, which re-exports it).
"""

from __future__ import annotations

import json
from pathlib import Path

#: The sidecar file name in a report folder, and its schema version.
SIDECAR = "report_summary.json"
SCHEMA = 1


def read_sidecar(report_dir: Path) -> dict | None:
    """The report's sidecar, or None: absent (a report from before 2026-10-31), unreadable, of
    another schema, or older than its ``heights.json`` (a later run rewrote the heights without
    one). The caller then parses ``index.html`` / ``heights.json`` as before."""
    path = Path(report_dir) / SIDECAR
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        heights = Path(report_dir) / "heights.json"
        if heights.is_file() and heights.stat().st_mtime > path.stat().st_mtime:
            return None
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) and doc.get("schema") == SCHEMA else None
