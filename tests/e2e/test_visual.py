"""Visual regression: each tab, settings section and dialog against a committed baseline.

Settings sections are photographed as the settings panel element (see screens.screenshot_screen);
`--update-baselines` also rewrites settings_inventory.json (the control labels of each section).

Baselines live in tests/e2e/__screenshots__/. Refresh them on purpose with
`--update-baselines` after a change that is meant to alter the look.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from tests.e2e.conftest import _run_uvicorn
from tests.e2e.screens import (
    SCREEN_IDS,
    SETTINGS_IDS,
    open_screen,
    screenshot_screen,
    section_controls,
    update_inventory,
)


@pytest.fixture(scope="module")
def live_server_url_testmode():
    """A server of this module's own: every screen starts an export build, and one server that
    serves the visual and the accessibility screens together stalls after about 85 of them."""
    yield from _run_uvicorn(test_mode=True)


BASELINE_DIR = Path(__file__).parent / "__screenshots__"
CHANNEL_DELTA = 24      # a pixel "differs" when any channel moves by more than this
MAX_DIFF_FRACTION = 0.005  # fail when more than 0.5% of pixels differ


def _diff(baseline: Path, actual: Path) -> tuple[float, Image.Image | None]:
    a = np.asarray(Image.open(baseline).convert("RGB"), dtype=np.int16)
    b = np.asarray(Image.open(actual).convert("RGB"), dtype=np.int16)
    if a.shape != b.shape:
        return 1.0, None
    changed = (np.abs(a - b) > CHANNEL_DELTA).any(axis=2)
    out = (b * 0.35 + 255 * 0.65).astype(np.uint8)
    out[changed] = (255, 0, 0)
    return float(changed.mean()), Image.fromarray(out)


# Machine-specific content (key status, local data folders, the temp cache path): not a stable picture.
MACHINE_SPECIFIC = {"dialog-keys", "dialog-diagnostics"}


@pytest.mark.parametrize("screen", [s for s in SCREEN_IDS if s not in MACHINE_SPECIFIC])
def test_screen_matches_baseline(page, live_server_url_testmode, request, screen):
    open_screen(page, live_server_url_testmode, screen)
    BASELINE_DIR.mkdir(exist_ok=True)
    baseline = BASELINE_DIR / f"{screen}.png"
    actual = BASELINE_DIR / f"{screen}.actual.png"
    diff = BASELINE_DIR / f"{screen}.diff.png"
    shot = screenshot_screen(page, screen)

    if request.config.getoption("--update-baselines"):
        baseline.write_bytes(shot)
        if screen in SETTINGS_IDS:
            update_inventory(screen, section_controls(page, screen))
        return
    if not baseline.exists():
        baseline.write_bytes(shot)
        pytest.skip(f"no baseline for {screen}: wrote {baseline.name}; rerun to compare")

    actual.write_bytes(shot)
    fraction, diff_img = _diff(baseline, actual)
    if fraction <= MAX_DIFF_FRACTION:
        actual.unlink()
        diff.unlink(missing_ok=True)
        return
    if diff_img is not None:
        diff_img.save(diff)
    pytest.fail(f"{screen}: {fraction:.2%} of pixels differ (limit {MAX_DIFF_FRACTION:.1%}); "
                f"see {actual.name} and {diff.name}")
