"""Automated accessibility check: axe-core on each screen, failing on new serious/critical violations.

Existing violations are listed in a11y_allowlist.json (rule id + target selector); each rule there
has a line in docs/issues.md under "Accessibility (axe baseline 2026-12-30)". `--update-baselines`
rewrites the allowlist from today's violations; do that only after reviewing them.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tests.e2e.conftest import _run_uvicorn
from tests.e2e.screens import SCREEN_IDS, open_screen


@pytest.fixture(scope="module")
def live_server_url_testmode():
    """A server of this module's own: every screen starts an export build, and one server that
    serves the visual and the accessibility screens together stalls after about 85 of them."""
    yield from _run_uvicorn(test_mode=True)


AXE_JS = Path(__file__).resolve().parents[2] / "node_modules" / "axe-core" / "axe.min.js"
ALLOWLIST = Path(__file__).parent / "a11y_allowlist.json"
FAIL_IMPACTS = {"serious", "critical"}
# Vue scoped-style hashes (data-v-8e5bc13d) change whenever markup moves to another component,
# so they are dropped from selectors before comparing against the allowlist.
_VUE_SCOPE = re.compile(r'\[data-v-[0-9a-f]+(="")?\]')


def _norm(target: str) -> str:
    return _VUE_SCOPE.sub("", target)


def _load_allowlist() -> set[tuple[str, str]]:
    if not ALLOWLIST.exists():
        return set()
    return {(e["rule"], _norm(e["target"])) for e in json.loads(ALLOWLIST.read_text(encoding="utf-8"))}


def _violations(page) -> set[tuple[str, str]]:
    page.add_script_tag(path=str(AXE_JS))
    result = page.evaluate("() => axe.run(document, {resultTypes: ['violations']})")
    return {(v["id"], _norm(" ".join(str(t) for t in n["target"])))
            for v in result["violations"] if v["impact"] in FAIL_IMPACTS for n in v["nodes"]}


@pytest.mark.parametrize("screen", SCREEN_IDS)
def test_no_new_serious_a11y_violations(page, live_server_url_testmode, request, screen):
    assert AXE_JS.exists(), "run `npm install` first: node_modules/axe-core is missing"
    open_screen(page, live_server_url_testmode, screen)
    found = _violations(page)
    if request.config.getoption("--update-baselines"):
        old = _load_allowlist() if ALLOWLIST.exists() else set()
        merged = old | found
        ALLOWLIST.write_text(json.dumps([{"rule": r, "target": t} for r, t in sorted(merged)],
                                        indent=2) + "\n", encoding="utf-8")
        return
    new = sorted(found - _load_allowlist())
    assert not new, "new serious/critical axe violations on {}:\n  {}".format(
        screen, "\n  ".join(f"{r}: {t}" for r, t in new))
