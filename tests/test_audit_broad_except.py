"""scripts/audit_broad_except.py classifies broad handlers (F-ERRORS step 1)."""
import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "audit_broad_except.py"
spec = importlib.util.spec_from_file_location("audit_broad_except", SCRIPT)
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)

FIXTURE = '''
import logging
log = logging.getLogger(__name__)

def a():
    try:
        x()
    except Exception:
        log.warning("bad")
        return None

def b():
    try:
        x()
    except Exception:
        return 0

def c():
    for i in y:
        try:
            x()
        except Exception:
            continue

def d():
    try:
        x()
    except Exception:
        raise

def e():
    try:
        x()
    except Exception as exc:
        raise ValueError("no") from exc

def f():
    try:
        x()
    except Exception:
        return error_response("boom", 500)

def g():
    try:
        x()
    except Exception:
        log.exception("bad")

def h():
    try:
        x()
    except Exception:  # noqa: BLE001 reason: unreviewed (F-ERRORS)
        state.failed = True

def i():
    try:
        x()
    except ValueError:
        return 1
'''


def test_fixture_classification():
    rows = audit.scan_source(FIXTURE, "pkg/mod.py")
    got = {r["site"].split("::")[1]: r["category"] for r in rows}
    assert got == {
        "a": "log + default", "b": "silent return", "c": "pass / continue", "d": "re-raises",
        "e": "converts", "f": "HTTP error", "g": "log only", "h": "silent other",
    }
    assert [r["unreviewed"] for r in rows if r["site"].endswith("::h")] == [True]


def test_render_has_counts_and_sites():
    rows = [{**r, "package": "geo2stl"} for r in audit.scan_source(FIXTURE, "geo2stl/mod.py")]
    page = audit.render(rows)
    assert "| **all** | 8 |" in page
    assert "`geo2stl/mod.py::b`" in page
    assert "**1**" in page
