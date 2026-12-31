"""docs/reference/environment.md embeds the table generated from the settings registries."""
import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "gen_settings_doc.py"


def test_environment_page_is_fresh():
    spec = importlib.util.spec_from_file_location("gen_settings_doc", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    page = mod.PAGE.read_text(encoding="utf-8")
    assert mod.render_page(page) == page, "stale: run python scripts/gen_settings_doc.py --write"
    assert "`MAP2STL_OFFLINE`" in page
