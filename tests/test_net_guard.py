"""No raw HTTP outside ``geo2stl/net.py`` (the one layer: policies, retries, budgets, offline).

Scans ``geo2stl/``, ``city2stl/`` and ``app/`` minus ``app/session/``. Distinct from
``tests/test_network_guard.py``, which checks that the test run itself has no network.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCAN = ("geo2stl", "city2stl", "app")
SKIP_DIRS = {"session", "node_modules", "__pycache__"}
ALLOWED = {ROOT / "geo2stl" / "net.py"}
PATTERN = re.compile(r"(?<!`)\brequests\.(get|post|head|put|delete|request|Session)\b|\burlopen\(|\bhttpx\.")


def _violations():
    out = []
    for top in SCAN:
        for path in (ROOT / top).rglob("*.py"):
            rel = path.relative_to(ROOT)
            if path in ALLOWED or SKIP_DIRS & set(rel.parts[:-1]):
                continue
            for n, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                code = line.split("#", 1)[0]
                if PATTERN.search(code):
                    out.append(f"{rel.as_posix()}:{n}: {line.strip()}")
    return out


def test_no_raw_http_outside_net():
    found = _violations()
    assert not found, "use geo2stl.net.request/get/post/head/session instead:\n" + "\n".join(found)
