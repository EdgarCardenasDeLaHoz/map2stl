"""The screens the visual and accessibility e2e tests walk through (shared helpers).

Three kinds of screen:
* the three tabs and the tool pages / dialogs, in their default state (``SCREENS`` rows of
  ``(id, kind, target)``);
* *settings screens*: one per settings section of a tab, with that section opened and the
  settings panel itself photographed (``SETTINGS``);
* the same settings screens also yield a list of the visible control labels, kept in
  ``settings_inventory.json`` for the Extrude settings review.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

VIEWPORT = {"width": 1300, "height": 820}
INVENTORY = Path(__file__).parent / "settings_inventory.json"
TOWN = "ZZ E2E Town"  # the city-sized seed region: the Extrude tab then shows its Layers card

# Freeze everything that moves, so two runs of the same build give the same pixels.
FREEZE_CSS = "*{animation:none!important;transition:none!important;caret-color:transparent!important}#toastContainer{visibility:hidden!important}"

PANEL = {"explore": "#sidebar", "edit": "#demRightPanel", "extrude": "#modelRightPanel"}
TAB_BTN = {"explore": "#tabExplore", "edit": "#tabEdit", "extrude": "#tabExtrude"}

# Edit tab: which View / Fetch / Composite tabs each layer enables (the others are disabled).
EDIT_LAYER_TABS: dict[str, tuple[str, ...]] = {
    "terrain": ("view", "fetch", "composite"),
    "canvas": ("view", "fetch", "composite"),
    "borders": ("view", "fetch"),
    "mesh": ("fetch", "composite"),
    "trails": ("view", "fetch", "composite"),
    "city": ("view", "fetch", "composite"),
    "satellite": ("fetch", "composite"),
    "landcover": ("view", "fetch", "composite"),
    "water": ("view", "fetch", "composite"),
    "finalHeight": ("view",),
}
# Edit tab sub-pages (the "›" rows): id, layer, tab, row label.
EDIT_SUBS = [
    ("curve", "terrain", "view", "Height curve"),
    ("landmarks", "terrain", "fetch", "Landmarks"),
    ("grid", "canvas", "view", "Grid & map options"),
    ("presets", "canvas", "fetch", "Saved presets"),
    ("landuse", "landcover", "view", "Land-use colours"),
    ("mesh", "mesh", "fetch", "Import a mesh"),
    ("plate", "mesh", "composite", "Plate registration"),
]
EXTRUDE_MORE = [("vertical", "Vertical & surface"), ("engraving", "Engraving & contours"),
                ("cross-section", "Cross-section"), ("model-score", "Model score"), ("3d-view", "3D view")]
TOWN_LAYERS = [("buildings", "Buildings"), ("roads", "Roads"), ("rail", "Rail"), ("trails", "Trails"),
               ("parks", "Parks / green"), ("builtup", "Built-up area"), ("water", "Water")]

# A settings screen: id, tab, region (None = the first one), steps. A step is a tuple whose
# first item names an action in `_run_step`.
_Entry = tuple[str, str, "str | None", list[tuple]]


def _settings() -> list[_Entry]:
    out: list[_Entry] = [
        ("extrude-size", "extrude", None, []),
        *[(f"extrude-more-{k}", "extrude", None, [("more", label)]) for k, label in EXTRUDE_MORE],
        ("extrude-cut-new", "extrude", None, [("button", "+ New cut")]),
        ("extrude-preflight", "extrude", None, [("header", "Check before printing")]),
        ("extrude-pieces", "extrude", None, [("view", "Pieces")]),
        ("extrude-pieces-joints", "extrude", None, [("view", "Pieces"), ("button", "Joints")]),
        ("extrude-print", "extrude", None, [("view", "Print")]),
        ("extrude-town-size", "extrude", TOWN, []),
        *[(f"extrude-town-layer-{k}", "extrude", TOWN, [("button", label)]) for k, label in TOWN_LAYERS],
        ("explore-region-editor", "explore", None, [("editor",)]),
        ("explore-notes", "explore", None, [("editor",), ("notes",)]),
    ]
    for layer, tabs in EDIT_LAYER_TABS.items():
        for tab in tabs:
            out.append((f"edit-{layer}-{tab}", "edit", None, [("layer", layer), ("tab", tab), ("advanced",)]))
    for sub, layer, tab, label in EDIT_SUBS:
        out.append((f"edit-sub-{sub}", "edit", None, [("layer", layer), ("tab", tab), ("sub", label)]))
    return out


SETTINGS = _settings()
_SETTINGS_BY_ID = {e[0]: e for e in SETTINGS}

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
    ("edit-compare-projections", "compare", "#tabEdit"),   # the full-screen Compare projections view
    *[(e[0], "settings", e[0]) for e in SETTINGS],
]
SCREEN_IDS = [s[0] for s in SCREENS]
SETTINGS_IDS = [e[0] for e in SETTINGS]


_COMPARE_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")
_COMPARE_HEADERS = {"X-Scale-Error-Max": "0.05", "X-Area-Error-Max": "0.02", "X-Print-Width-Mm": "200",
                    "X-Print-Height-Mm": "125", "X-Aspect": "1.6", "Cache-Control": "no-store"}
_STEPS = {"edit-compare-projections": ("edit", [("layer", "canvas"), ("tab", "fetch"), ("compare",)])}


def _run_step(page, tab: str, step: tuple) -> None:
    panel = page.locator(PANEL[tab])
    action = step[0]
    if action == "more":
        panel.locator("button.grow-btn", has_text=step[1]).click()
    elif action == "button":
        panel.get_by_role("button", name=step[1]).first.click()
    elif action == "header":
        panel.locator(".collapsible-header", has_text=step[1]).click()
    elif action == "view":
        page.locator(".vm-switch button", has_text=step[1]).click()
    elif action == "layer":  # the row is a focusable parent of other controls: click it from script
        page.evaluate("id => document.querySelector(`#editLayersPanel [data-layer='${id}']`).click()", step[1])
    elif action == "tab":
        # Not-applicable layers (city, trails in a big region) are inert: click from script. A layer
        # with one tab has no tab bar.
        page.evaluate("""t => [...document.querySelectorAll('#demRightPanel .ls-tab')]
            .find(e => e.textContent.trim() === t)?.click()""", step[1].capitalize())
    elif action == "advanced":
        page.evaluate("""() => {
            const b = document.querySelector('#demRightPanel .ls-adv');
            if (b && b.textContent.trim() === 'Show advanced') b.click();
        }""")
    elif action == "sub":
        panel.locator(f".sr-go[aria-label='Open {step[1]}']").click()
    elif action == "editor":
        page.evaluate("() => document.querySelector('.coordinate-item-edit').click()")
        page.locator("#sidebarEditView").wait_for(state="visible")
    elif action == "compare":
        # The preview route is stubbed with a flat PNG (no DEM is loaded in the test server).
        page.route("**/api/terrain/projection-preview**", lambda r: r.fulfill(
            status=200, content_type="image/png", headers=_COMPARE_HEADERS, body=_COMPARE_PNG))
        page.locator("#demRightPanel").get_by_role("button", name="Compare projections").click()
        page.locator("[data-testid=projection-compare] .pc-img").last.wait_for(timeout=15_000)
    elif action == "notes":
        page.locator("#sbNotesToggle").click()
    else:
        raise ValueError(f"unknown step {step!r}")
    page.wait_for_timeout(250)


def open_screen(page, base_url: str, screen_id: str) -> None:
    """Load the app fresh, then walk to *screen_id* and let it settle."""
    kind, target = next((k, t) for i, k, t in SCREENS if i == screen_id)
    region_name, steps = None, []
    if kind == "compare":
        _, steps = _STEPS[screen_id]
        kind, target = "tab", TAB_BTN["edit"]
    elif kind == "settings":
        _, tab, region_name, steps = _SETTINGS_BY_ID[screen_id]
        kind, target = "tab", TAB_BTN[tab]
    page.set_viewport_size(VIEWPORT)
    if region_name:  # a city-sized region starts a real OSM fetch job: never run it from a test
        page.route("**/api/cities/start", lambda route: route.fulfill(
            status=503, content_type="application/json", body='{"detail": "city fetch disabled in e2e"}'))
    page.goto(base_url, wait_until="domcontentloaded")
    page.wait_for_function("() => !!window.appState && typeof window.selectCoordinate === 'function'",
                           timeout=15_000)
    page.add_style_tag(content=FREEZE_CSS)
    names = page.locator("span.coordinate-item-name", has_text=region_name) if region_name \
        else page.locator("span.coordinate-item-name")
    region = names.first
    region.wait_for(state="visible", timeout=10_000)
    try:
        region.click(timeout=10_000)
    except PlaywrightTimeoutError:
        # On a slow CI runner the globe can still be laid out over the region list when the
        # click lands ("#globe subtree intercepts pointer events"); selecting the region is
        # the point here, not the pointer path, so deliver the click to the row itself.
        region.dispatch_event("click")
    if kind == "tab":
        if target != "#tabExplore":
            page.locator(target).click()
        if target == "#tabExtrude":
            page.wait_for_function("() => !!(window.appState && window.appState.generatedModelData)",
                                   timeout=30_000)
            page.wait_for_timeout(500)
    elif kind == "tool":
        page.locator("#toolsMenuBtn").click()
        page.get_by_role("menuitem", name=target).click()
    else:
        page.locator("#helpMenuBtn").click()
        page.get_by_role("menuitem", name=target).click()
    try:  # a city-sized region keeps fetching its buildings, so the network may never go idle
        page.wait_for_load_state("networkidle", timeout=5_000 if region_name else 30_000)
    except PlaywrightTimeoutError:
        if not region_name:
            raise
    page.wait_for_timeout(800)
    for step in steps:
        _run_step(page, _STEPS[screen_id][0] if screen_id in _STEPS else _SETTINGS_BY_ID[screen_id][1], step)
    if steps:  # the Edit panel adds its sampling readout and Reload button a moment after a layer opens
        page.wait_for_timeout(1500)
    page.mouse.move(0, 0)
    page.add_style_tag(content=FREEZE_CSS)


_OVERFLOW_JS = """sel => {
  const root = document.querySelector(sel);
  let extra = 0;
  for (const e of [root, ...root.querySelectorAll('*')]) {
    if (!['auto', 'scroll'].includes(getComputedStyle(e).overflowY)) continue;
    extra = Math.max(extra, e.scrollHeight - e.clientHeight);
  }
  return extra;
}"""


def screenshot_screen(page, screen_id: str) -> bytes:
    """The PNG to compare: the whole page, or for a settings screen the settings panel itself.

    A panel that scrolls is photographed whole: the viewport grows by the hidden height for the
    shot, so off-screen controls are captured, then goes back.
    """
    entry = _SETTINGS_BY_ID.get(screen_id)
    if entry is None:
        return page.screenshot()
    sel = PANEL[entry[1]]
    for _ in range(3):
        extra = page.evaluate(_OVERFLOW_JS, sel)
        if extra <= 0:
            break
        page.set_viewport_size({"width": VIEWPORT["width"], "height": page.viewport_size["height"] + extra})
        page.wait_for_timeout(300)
    page.mouse.move(0, 0)
    shot = page.locator(sel).screenshot()
    page.set_viewport_size(VIEWPORT)
    return shot


_CONTROLS_JS = """sel => {
  const root = document.querySelector(sel);
  const txt = s => (s || '').replace(/\\s+/g, ' ').trim();
  const shown = e => e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';
  const nameOf = e => {
    const al = e.getAttribute('aria-label');
    if (txt(al)) return txt(al);
    const by = e.getAttribute('aria-labelledby');
    if (by) {
      const t = txt(by.split(/\\s+/).map(i => (document.getElementById(i) || {}).textContent || '').join(' '));
      if (t) return t;
    }
    if (e.labels && e.labels.length) return txt([...e.labels].map(l => l.textContent).join(' '));
    if (e.tagName === 'BUTTON' || e.getAttribute('role') || e.tagName === 'SUMMARY' || e.tagName === 'A') {
      const t = txt(e.textContent);
      if (t) return t;
    }
    return txt(e.getAttribute('placeholder')) || txt(e.title);
  };
  const out = [];
  const add = s => { if (s.length > 80) s = s.slice(0, 79) + '…'; if (!out.includes(s)) out.push(s); };
  const pick = 'input:not([type=hidden]), select, textarea, button, summary, a[href], [role=switch], ' +
    '[role=radio], [role=tab], label, legend, h2, h3, h4, .mcap, .mname';
  for (const e of root.querySelectorAll(pick)) {
    if (!shown(e)) continue;
    if (e.matches('label, legend, h2, h3, h4, .mcap, .mname')) {
      const t = txt(e.textContent);
      if (t) add(t);
      continue;
    }
    add(nameOf(e) || `(unnamed ${e.tagName.toLowerCase()}${e.id ? '#' + e.id : ''})`);
  }
  return out;
}"""


def section_controls(page, screen_id: str) -> list[str]:
    """Labels of the visible controls in the panel of a settings screen (while it is open)."""
    return page.evaluate(_CONTROLS_JS, PANEL[_SETTINGS_BY_ID[screen_id][1]])


def update_inventory(screen_id: str, controls: list[str]) -> None:
    """Record *controls* for a settings screen in settings_inventory.json: {tab: {section: [labels]}}."""
    data = json.loads(INVENTORY.read_text(encoding="utf-8")) if INVENTORY.exists() else {}
    _, tab, _, _ = _SETTINGS_BY_ID[screen_id]
    data.setdefault(tab, {})[screen_id[len(tab) + 1:]] = controls
    ordered: dict[str, dict[str, list[str]]] = {}
    for sid, t, _, _ in SETTINGS:  # screen order; drops sections that no longer exist
        sec = sid[len(t) + 1:]
        if sec in data.get(t, {}):
            ordered.setdefault(t, {})[sec] = data[t][sec]
    with INVENTORY.open("w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(ordered, indent=2, ensure_ascii=False) + "\n")
