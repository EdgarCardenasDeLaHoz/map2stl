"""Print the cache reference table generated from ``geo2stl.cache_registry.CACHES``.

    python scripts/cache_table.py            # markdown table to stdout
    python scripts/cache_table.py --write    # rewrite the block in docs/reference/caches.md

``tests/test_cache_table_doc.py`` fails when the page's block differs from this output.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PAGE = REPO_ROOT / "docs" / "reference" / "caches.md"
BEGIN, END = "<!-- cache-table:begin -->", "<!-- cache-table:end -->"


def _ttl(ttl_s: int | None) -> str:
    if ttl_s is None:
        return "-"
    days = ttl_s / 86400
    return f"{days:g} d"


def table() -> str:
    sys.path.insert(0, str(REPO_ROOT))
    from geo2stl.cache_registry import CACHES

    rows = ["| Cache | Kind | TTL | Cap | Prune | Region clear | Location | Owner | What |",
            "|---|---|---|---|---|---|---|---|---|"]
    for c in CACHES:
        clear = f"yes ({c.bbox_format})" if c.bbox_clear else "no"
        cap = "-" if c.max_entries is None else str(c.max_entries)
        rows.append(f"| `{c.name}` | {c.kind} | {_ttl(c.ttl_s)} | {cap} | {c.prune} | {clear} | "
                    f"{('`' + c.location + '`') if c.location else 'CACHE_ROOT/name'} | "
                    f"`{c.owner}` | {c.description.replace('|', '/')} |")
    return "\n".join(rows)


def render_page(text: str) -> str:
    head, rest = text.split(BEGIN, 1)
    _, tail = rest.split(END, 1)
    return f"{head}{BEGIN}\n{table()}\n{END}{tail}"


if __name__ == "__main__":
    if "--write" in sys.argv:
        PAGE.write_text(render_page(PAGE.read_text(encoding="utf-8")), encoding="utf-8", newline="")
    else:
        print(table())
