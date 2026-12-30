/**
 * viewer/camera.js — orbit, pan and zoom controls, the camera fit and reset.
 * Split from model-viewer.js (F-SPLITFILES); behaviour unchanged.
 */

import { V, _gcode } from './state.js';
import { _cutUnderMouse, _endCutDrag, _hideModelForPieces, _moveCutDrag, _pickPiece, _startCutDrag } from './pieces.js';
import { _hoverBuilding } from './city.js';

let _panDelta  = null;   // THREE.Vector3    for _orbitPan
let _panFwd    = null;   // THREE.Vector3    for _orbitPan
let _panUp     = null;   // THREE.Vector3    for _orbitPan
let _panRight  = null;   // THREE.Vector3    for _orbitPan
let _rotOffset = null;   // THREE.Vector3    for _orbitRotate
let _rotSph    = null;   // THREE.Spherical  for _orbitRotate
let orbitTarget   = null;   // THREE.Vector3 — initialised in initModelViewer
let _prevMouse    = { x: 0, y: 0 };
let _isPanning    = false;
let _isDragging   = false;
let _loopId = 0;                // the render loop that is current; a re-init starts a new one
let _resizeObserver = null;     // reference for cleanup on re-init

// ─────────────────────────────────────────────────────────────────────────────
// Viewer init
// ─────────────────────────────────────────────────────────────────────────────

export function initModelViewer() {
    const container = document.getElementById('modelViewer');
    if (!container) return;

    // Dispose old renderer so the GPU context is released on re-init
    if (V.modelRenderer) {
        V.modelRenderer.dispose();
        V.modelRenderer = null;
    }
    if (_resizeObserver) {
        _resizeObserver.disconnect();
        _resizeObserver = null;
    }

    container.innerHTML = '';
    container.classList.add('pos-relative');

    V.modelScene = new THREE.Scene();
    V.modelScene.background = new THREE.Color(0x1a1a1a);

    orbitTarget = new THREE.Vector3(0, 0, 0);

    // Initialise reusable scratch vectors now that THREE is confirmed available
    _rotSph    = new THREE.Spherical();
    _rotOffset = new THREE.Vector3();
    _panRight  = new THREE.Vector3();
    _panUp     = new THREE.Vector3();
    _panFwd    = new THREE.Vector3();
    _panDelta  = new THREE.Vector3();

    const aspect = container.clientWidth / Math.max(container.clientHeight, 1);
    V.modelCamera  = new THREE.PerspectiveCamera(50, aspect, 0.1, 2000);
    V.modelCamera.position.set(0, 120, 160);
    V.modelCamera.lookAt(orbitTarget);

    try {
        V.modelRenderer = new THREE.WebGLRenderer({ antialias: true });
    } catch (e) {
        console.error('WebGL unavailable for 3D viewer:', e);
        container.innerHTML = '<div class="viewer-unavailable">3D preview unavailable (WebGL not supported by this browser/GPU)</div>';
        return;
    }
    V.modelRenderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    V.modelRenderer.setSize(container.clientWidth, container.clientHeight);
    container.appendChild(V.modelRenderer.domElement);

    // Lighting: hemisphere + two directional lights
    V.modelScene.add(new THREE.HemisphereLight(0x8aafd4, 0x4a4035, 0.6));
    const dl1 = new THREE.DirectionalLight(0xffffff, 0.9);
    dl1.position.set(60, 120, 80);
    V.modelScene.add(dl1);
    const dl2 = new THREE.DirectionalLight(0xffd0a0, 0.3);
    dl2.position.set(-60, 40, -80);
    V.modelScene.add(dl2);

    // HUD overlay
    const hud = document.createElement('div');
    hud.id = 'viewerHud';
    hud.className = 'hud-overlay';
    container.appendChild(hud);

    _setupOrbitControls();
    // The checkbox may have been ticked before the first preview built the viewer.
    if (document.getElementById('viewerWireframe')?.checked) V._wireframeActive = true;

    // Watches the container rather than the window: a window resize while the
    // Extrude view was hidden used to be ignored, leaving the canvas at the old
    // size when the view came back. A hidden container reports 0×0 and is sized
    // again when it is shown.
    _resizeObserver = new ResizeObserver(() => {
        const w = container.clientWidth, h = container.clientHeight;
        if (!w || !h) return;
        V.modelCamera.aspect = w / h;
        V.modelCamera.updateProjectionMatrix();
        V.modelRenderer.setSize(w, h);
        V.needsRender = true;
    });
    _resizeObserver.observe(container);

    const loop = ++_loopId;
    (function animate() {
        if (loop !== _loopId) return;
        requestAnimationFrame(animate);
        // Nothing to draw while the Extrude view or the browser tab is hidden; a
        // change made meanwhile stays pending in needsRender until it is shown.
        if (document.hidden || !container.isConnected || container.offsetParent === null) return;
        if (V.viewerAutoRotate && !_isDragging && !V._cutDrag) _orbitBy(0.005, 0);
        if (V.needsRender) {
            const hidden = V._piecesMode || V._gcodeMode ? _hideModelForPieces() : null;
            V.modelRenderer.render(V.modelScene, V.modelCamera);
            hidden?.forEach(([o, v]) => { o.visible = v; });
            V.needsRender = false;
        }
    })();
}

// ─────────────────────────────────────────────────────────────────────────────
// Orbit / pan / zoom controls
// Left-drag = orbit,  Shift+drag = pan,  wheel = zoom toward the cursor (exponential in deltaY)
// ─────────────────────────────────────────────────────────────────────────────

function _setupOrbitControls() {
    const el = V.modelRenderer.domElement;

    let downAt = null;   // Pieces view: a click without a drag selects a piece
    el.addEventListener('mousedown', e => {
        downAt = e.button === 0 && !e.shiftKey ? { x: e.clientX, y: e.clientY } : null;
        if (!V._piecesMode && !V._gcodeMode && e.button === 0 && !e.shiftKey && _startCutDrag(e)) { e.preventDefault(); return; }
        _isDragging = true;
        _isPanning  = e.shiftKey || e.button === 1;
        _prevMouse  = { x: e.clientX, y: e.clientY };
        _interacting();
        e.preventDefault();
    });

    el.addEventListener('mousemove', e => {
        if (V._cutDrag) { _moveCutDrag(e); return; }
        if (!_isDragging) {
            el.style.cursor = V._piecesMode || V._gcodeMode ? '' : _cutUnderMouse(e)?.cursor || '';
            _hoverBuilding(e);
            return;
        }
        if (window.appState.heightHover) window.appState.heightHover = null;
        const dx = e.clientX - _prevMouse.x;
        const dy = e.clientY - _prevMouse.y;
        _prevMouse = { x: e.clientX, y: e.clientY };
        _interacting();
        if (_isPanning) _orbitPan(dx, dy); else _orbitRotate(dx, dy);
    });

    el.addEventListener('mouseup', e => {
        _isDragging = false; _endCutDrag();
        if (V._piecesMode && !V._gcodeMode && downAt && Math.hypot(e.clientX - downAt.x, e.clientY - downAt.y) < 4) _pickPiece(e);
        downAt = null;
    });
    el.addEventListener('mouseleave', () => { _isDragging = false; _endCutDrag(); window.appState.heightHover = null; });

    el.addEventListener('wheel', e => {
        e.preventDefault();
        _wheelZoom(e);
    }, { passive: false });

    // Touch: single-finger orbit, two-finger pinch-zoom
    let touches = [];
    let pinchDist0 = 0;

    el.addEventListener('touchstart', e => {
        touches = Array.from(e.touches);
        if (touches.length === 1) {
            _isDragging = true; _isPanning = false;
            _prevMouse = { x: touches[0].clientX, y: touches[0].clientY };
        } else if (touches.length === 2) {
            _isDragging = false;
            pinchDist0 = Math.hypot(
                touches[0].clientX - touches[1].clientX,
                touches[0].clientY - touches[1].clientY
            );
        }
        e.preventDefault();
    }, { passive: false });

    el.addEventListener('touchmove', e => {
        e.preventDefault();
        const ts = Array.from(e.touches);
        if (ts.length === 1 && _isDragging) {
            const dx = ts[0].clientX - _prevMouse.x;
            const dy = ts[0].clientY - _prevMouse.y;
            _prevMouse = { x: ts[0].clientX, y: ts[0].clientY };
            _interacting();
            _orbitRotate(dx, dy);
        } else if (ts.length === 2) {
            const dist    = Math.hypot(ts[0].clientX - ts[1].clientX, ts[0].clientY - ts[1].clientY);
            const camDist = V.modelCamera.position.distanceTo(orbitTarget);
            const newDist = Math.max(_zoomMinDist, Math.min(ZOOM_MAX_DIST, camDist * (pinchDist0 / Math.max(dist, 1))));
            _rotOffset.copy(V.modelCamera.position).sub(orbitTarget).normalize().multiplyScalar(newDist);
            V.modelCamera.position.copy(orbitTarget).add(_rotOffset);
            pinchDist0 = dist;
            _interacting();
            V.needsRender = true;
        }
    }, { passive: false });

    el.addEventListener('touchend', () => { _isDragging = false; });
}

// ── Zoom ────────────────────────────────────────────────────────────────────
// A wheel notch (deltaY 100 px) changes the distance by ~18 %, a trackpad's small
// deltas by proportionally less. Zooming in dollies toward the point under the cursor.
const WHEEL_ZOOM_K     = 0.0017;   // ln(1.18) / 100 px
const WHEEL_MAX_PX     = 300;      // per event, so a fast flick cannot jump the whole range
const ZOOM_MAX_DIST    = 800;
const ZOOM_MIN_DEFAULT = 10;
const ZOOM_MIN_FRAC    = 0.02;     // of the fitted distance (~3 for a 150 fit)
const INTERACT_IDLE_MS = 150;      // full resolution returns this long after the last input
let _zoomMinDist = ZOOM_MIN_DEFAULT;
let _zoomHit = null;               // { x, y, point } cursor hit cached for the current wheel burst
let _zoomHitAt = 0;
let _interactTimer = null;
let _lowRes = false;

/** Drawing-buffer pixel ratio only; the canvas CSS size is left alone. */
function _setPixelRatio(ratio) {
    if (!V.modelRenderer || V.modelRenderer.getPixelRatio() === ratio) return;
    const sz = V.modelRenderer.getSize(new THREE.Vector2());
    V.modelRenderer.setPixelRatio(ratio);
    V.modelRenderer.setSize(sz.x, sz.y, false);
    V.needsRender = true;
}

/** Drag or zoom in progress: draw at pixel ratio 1, restore the full ratio after a short idle. */
function _interacting() {
    if (!V.modelRenderer) return;
    if (!_lowRes) { _lowRes = true; _setPixelRatio(1); }
    clearTimeout(_interactTimer);
    _interactTimer = setTimeout(() => {
        _lowRes = false;
        _interactTimer = null;
        _zoomHit = null;
        _setPixelRatio(Math.min(window.devicePixelRatio, 2));
    }, INTERACT_IDLE_MS);
}

/** Point on the terrain under the client position (cached within a wheel burst), or null. */
function _cursorHit(e) {
    const now = performance.now();
    if (_zoomHit && now - _zoomHitAt < 400
        && Math.abs(_zoomHit.x - e.clientX) < 3 && Math.abs(_zoomHit.y - e.clientY) < 3) {
        return _zoomHit.point;
    }
    // The terrain mesh stands in for the city parts: they hold ~2 M triangles and
    // a raycast through them per wheel event would cost more than the zoom saves.
    let point = null;
    if (V.terrainMesh && V.modelCamera) {
        const rect = V.modelRenderer.domElement.getBoundingClientRect();
        const ndc = new THREE.Vector2(((e.clientX - rect.left) / rect.width) * 2 - 1,
            -((e.clientY - rect.top) / rect.height) * 2 + 1);
        V._raycaster = V._raycaster || new THREE.Raycaster();
        V._raycaster.setFromCamera(ndc, V.modelCamera);
        point = V._raycaster.intersectObject(V.terrainMesh, false)[0]?.point.clone() || null;
    }
    _zoomHit = { x: e.clientX, y: e.clientY, point };
    _zoomHitAt = now;
    return point;
}

/** Wheel zoom: exponential in deltaY; zooming in keeps the point under the cursor in place. */
function _wheelZoom(e) {
    const px = e.deltaY * (e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? 400 : 1);
    const delta = Math.max(-WHEEL_MAX_PX, Math.min(WHEEL_MAX_PX, px));
    if (!delta) return;
    const dist    = V.modelCamera.position.distanceTo(orbitTarget);
    const newDist = Math.max(_zoomMinDist, Math.min(ZOOM_MAX_DIST, dist * Math.exp(delta * WHEEL_ZOOM_K)));
    const f = newDist / dist;
    if (f === 1) return;
    const hit = f < 1 ? _cursorHit(e) : null;
    if (hit) {
        // Scale both camera and target about the hit point: it stays under the cursor.
        V.modelCamera.position.sub(hit).multiplyScalar(f).add(hit);
        orbitTarget.sub(hit).multiplyScalar(f).add(hit);
    } else {
        _rotOffset.copy(V.modelCamera.position).sub(orbitTarget).multiplyScalar(f);
        V.modelCamera.position.copy(orbitTarget).add(_rotOffset);
    }
    _interacting();
    V.needsRender = true;
}

function _orbitRotate(dx, dy) {
    _orbitBy(dx * 0.012, dy * 0.012);
}

/** Turn the camera about orbitTarget: dTheta around the vertical, dPhi towards the top (radians). */
function _orbitBy(dTheta, dPhi) {
    _rotOffset.copy(V.modelCamera.position).sub(orbitTarget);
    _rotSph.setFromVector3(_rotOffset);
    _rotSph.theta -= dTheta;
    _rotSph.phi    = Math.max(0.05, Math.min(Math.PI - 0.05, _rotSph.phi - dPhi));
    _rotOffset.setFromSpherical(_rotSph);
    V.modelCamera.position.copy(orbitTarget).add(_rotOffset);
    V.modelCamera.lookAt(orbitTarget);
    V.needsRender = true;
}

function _orbitPan(dx, dy) {
    const dist     = V.modelCamera.position.distanceTo(orbitTarget);
    const panSpeed = dist * 0.001;
    V.modelCamera.getWorldDirection(_panFwd);
    _panRight.crossVectors(_panFwd, V.modelCamera.up).normalize().negate();
    _panUp.copy(V.modelCamera.up).normalize();
    _panDelta.copy(_panRight).multiplyScalar(dx * panSpeed)
        .addScaledVector(_panUp, -dy * panSpeed);
    orbitTarget.add(_panDelta);
    V.modelCamera.position.add(_panDelta);
    V.needsRender = true;
}

// ─────────────────────────────────────────────────────────────────────────────
// Camera fit
// ─────────────────────────────────────────────────────────────────────────────

/** Bounds of every displayed model mesh: the terrain or the finished model, and the buildings. */
export function _visibleBounds() {
    const box = new THREE.Box3();
    if (V._gcodeMode && V.gcodeGroup && _gcode.box) return _gcode.box.clone();
    if (V._piecesMode && V.piecesGroup) {
        V.piecesGroup.traverseVisible(o => { if (o.isMesh) box.expandByObject(o); });
        if (!box.isEmpty()) return box;
    }
    // Box3.setFromObject counts hidden children too (the preview terrain under the
    // finished model, a disabled layer's part), so only the visible meshes go in.
    for (const root of [V.terrainMesh, V.cityQuickMesh, V.cityFullGroup]) {
        root?.traverseVisible(o => { if (o.isMesh) box.expandByObject(o); });
    }
    return box;
}

export function _fitCamera(box) {
    if (!V.modelCamera || box.isEmpty()) return;
    const center  = box.getCenter(new THREE.Vector3());
    const size    = box.getSize(new THREE.Vector3());
    const maxDim  = Math.max(size.x, size.y, size.z);
    const fov     = V.modelCamera.fov * Math.PI / 180;
    const fitDist = (maxDim / 2) / Math.tan(fov / 2) * 1.4;
    _zoomMinDist = Math.max(1, fitDist * ZOOM_MIN_FRAC);
    orbitTarget.copy(center);
    V.modelCamera.position.set(
        center.x,
        center.y + fitDist * 0.55,
        center.z + fitDist * 0.85
    );
    V.modelCamera.lookAt(orbitTarget);
    V.needsRender = true;
}

export function resetViewerCamera() {
    _fitCamera(_visibleBounds());
}
