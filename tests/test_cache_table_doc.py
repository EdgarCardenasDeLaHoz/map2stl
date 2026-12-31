"""docs/reference/caches.md embeds the table generated from geo2stl.cache_registry.CACHES."""
import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "cache_table.py"


def test_cache_page_is_fresh():
    spec = importlib.util.spec_from_file_location("cache_table", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    page = mod.PAGE.read_text(encoding="utf-8")
    assert mod.render_page(page) == page, "stale: run python scripts/cache_table.py --write"
    assert "| `dem` |" in page
