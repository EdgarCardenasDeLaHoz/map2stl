"""The screens the visual and accessibility e2e tests walk through (shared helpers)."""

from __future__ import annotations

VIEWPORT = {"width": 1300, "height": 820}

# Freeze everything that moves, so two runs of the same build give the same pixels.
FREEZE_CSS = "*{animation:none!important;transition:none!important;caret-color:transparent!important}#toastContainer{visibility:hidden!important}"

# (id, how to reach it). Tabs need a selected region; tools and dialogs are reached from the header menus.
SCREENS: list[tuple[str, str, str]] = [
    ("explore", "tab", "#tabExplore"),
    ("edit", "tab", "#tabEdit"),
    ("extrude", "tab", "#tabExtrude"),
    ("tool-heights", "tool", "Street View heights"),
    ("tool-photo", "tool", "Photo solve"),
    ("tool-plate", "tool", "Plate align"),
    ("tool-benchmark", "tool", "Benchmark"),
    ("dialog-keys", "help", "Keys & data folders"),
    ("dialog-tags", "help", "Region tags"),
    ("dialog-diagnostics", "help", "Diagnostics"),
]
SCREEN_IDS = [s[0] for s in SCREENS]


def open_screen(page, base_url: str, screen_id: str) -> None:
    """Load the app fresh, then walk to *screen_id* and let it settle."""
    kind, target = next((k, t) for i, k, t in SCREENS if i == screen_id)
    page.set_viewport_size(VIEWPORT)
    page.goto(base_url, wait_until="domcontentloaded")
    page.wait_for_function("() => !!window.appState && typeof window.selectCoordinate === 'function'",
                           timeout=15_000)
    page.add_style_tag(content=FREEZE_CSS)
    region = page.locator("span.coordinate-item-name").first
    region.wait_for(state="visible", timeout=10_000)
    region.click()
    if kind == "tab":
        page.locator(target).click()
        if target == "#tabExtrude":
            page.wait_for_function("() => !!(window.appState && window.appState.generatedModelData)",
                                   timeout=30_000)
    elif kind == "tool":
        page.locator("#toolsMenuBtn").click()
        page.get_by_role("menuitem", name=target).click()
    else:
        page.locator("#helpMenuBtn").click()
        page.get_by_role("menuitem", name=target).click()
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(800)
    page.mouse.move(0, 0)
    page.add_style_tag(content=FREEZE_CSS)
