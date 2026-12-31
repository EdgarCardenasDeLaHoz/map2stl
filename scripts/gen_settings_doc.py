"""Render both settings registries to ``docs/reference/environment.md``.

    python scripts/gen_settings_doc.py            # table to stdout
    python scripts/gen_settings_doc.py --write    # rewrite the block in the page

``tests/test_settings_doc.py`` fails when the page's block differs from this output.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PAGE = REPO_ROOT / "docs" / "reference" / "environment.md"
BEGIN, END = "<!-- settings-table:begin -->", "<!-- settings-table:end -->"

#: Read outside the registries (secrets and tool paths stay with their readers).
THIRD_PARTY = (
    ("OPENTOPO_API_KEY", "geo2stl/opentopo.py"),
    ("GOOGLE_MAPS_API_KEY, GOOGLE_MAPS_SIGN_SECRET, GOOGLE_STREETVIEW_API_KEY", "Google providers"),
    ("FLICKR_API_KEY", "skyline"),
    ("EARTHENGINE_TOKEN, GOOGLE_APPLICATION_CREDENTIALS", "geo2stl/sat2stl.py"),
    ("MAPS_ROOT, ALIGN_DATA_DIR, ALIGN_GROUND_TRUTH_DIR", "city2stl/registration/align_paths.py"),
    ("MAP2STL_TRUTH_WORKERS", "skyline/config.py (own env table)"),
)


def _rows(vars_) -> list[str]:
    out = []
    for v in vars_:
        names = ", ".join(f"`{n}`" for n in v.names)
        default = "-" if v.default in (None, ()) else f"`{v.default}`"
        out.append(f"| {names} | {v.parse} | {default} | {v.owner} | {v.doc.replace('|', '/')} |")
    return out


def table() -> str:
    sys.path.insert(0, str(REPO_ROOT))
    from app.server.settings import APP_VARS
    from geo2stl.settings import LIBRARY_VARS

    head = ["| Variable (aliases) | Parse | Default | Owner | Meaning |", "|---|---|---|---|---|"]
    lines = ["### Library (`geo2stl/settings.py`)", "", *head, *_rows(LIBRARY_VARS), "",
             "### App (`app/server/settings.py`)", "", *head, *_rows(APP_VARS), "",
             "### Read outside the registries", "", "| Name | Reader |", "|---|---|"]
    lines += [f"| {n} | {r} |" for n, r in THIRD_PARTY]
    return "\n".join(lines)


def render_page(text: str) -> str:
    head, rest = text.split(BEGIN, 1)
    _, tail = rest.split(END, 1)
    return f"{head}{BEGIN}\n{table()}\n{END}{tail}"


if __name__ == "__main__":
    if "--write" in sys.argv:
        PAGE.write_text(render_page(PAGE.read_text(encoding="utf-8")), encoding="utf-8", newline="")
    else:
        print(table())
