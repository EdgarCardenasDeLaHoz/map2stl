"""Every MAP2STL_* / STRM2STL_* environment read goes through the settings registries (F-CONFIG)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ("app", "geo2stl", "city2stl")   # skyline/ keeps its own env table
REGISTRIES = {ROOT / "geo2stl" / "settings.py", ROOT / "app" / "server" / "settings.py"}
READ = re.compile(r"environ|getenv")
NAME = re.compile(r"""["'](?:MAP2STL|STRM2STL)_[A-Z0-9_]+["']""")


def test_no_direct_env_reads_of_map2stl_names():
    hits = []
    for pkg in PACKAGES:
        for path in (ROOT / pkg).rglob("*.py"):
            if path in REGISTRIES or "node_modules" in path.parts:
                continue
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if READ.search(line) and NAME.search(line):
                    hits.append(f"{path.relative_to(ROOT)}:{n}")
    assert not hits, f"read these through geo2stl.settings / app.server.settings: {hits}"
