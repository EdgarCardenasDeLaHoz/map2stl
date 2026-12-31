// @vitest-environment happy-dom
/**
 * Projection compare (F-PROJCOMPARE): ordering, header parsing, the apply merge, and the overlay.
 * fetch is mocked to the plan's API contract (GET /api/terrain/projection-preview).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';

const { getSettings, saveSettings } = vi.hoisted(() => ({ getSettings: vi.fn(), saveSettings: vi.fn() }));
vi.mock('../../app/client/static/js/modules/core/api.js', () => ({
    api: { regions: { getSettings, saveSettings } },
}));

import {
    parsePreviewHeaders, orderPanels, sameAs, mergeProjection, applyProjection, previewUrl, fmtPct, errorTone,
} from '../../app/client/static/js/vue/lib/projection/compare.ts';
import ProjectionCompare from '../../app/client/static/js/vue/components/dem/ProjectionCompare.vue';

const hdrs = (o) => ({ get: (k) => (k in o ? String(o[k]) : null) });
const ready = (id, scale, area = 0, w = 200, h = 125, current = false) => ({
    id, name: id, description: '', current,
    state: { status: 'ready', url: 'blob:x', stats: { scaleErrorMax: scale, areaErrorMax: area, widthMm: w, heightMm: h, aspect: 1.6 } },
});

describe('headers', () => {
    it('reads the five stats headers', () => {
        const s = parsePreviewHeaders(hdrs({
            'X-Scale-Error-Max': 0.206, 'X-Area-Error-Max': 0.455, 'X-Print-Width-Mm': 205, 'X-Print-Height-Mm': 137, 'X-Aspect': 1.5,
        }));
        expect(s).toEqual({ scaleErrorMax: 0.206, areaErrorMax: 0.455, widthMm: 205, heightMm: 137, aspect: 1.5 });
        expect(fmtPct(s.scaleErrorMax)).toBe('20.6%');
        expect(errorTone(0.206)).toBe('bad');
        expect(errorTone(0.015)).toBe('good');
    });
    it('is null when one is missing or not a number', () => {
        expect(parsePreviewHeaders(hdrs({ 'X-Scale-Error-Max': 0.1 }))).toBeNull();
        expect(parsePreviewHeaders(hdrs({
            'X-Scale-Error-Max': 'x', 'X-Area-Error-Max': 0, 'X-Print-Width-Mm': 1, 'X-Print-Height-Mm': 1, 'X-Aspect': 1,
        }))).toBeNull();
    });
    it('builds the contract URL', () => {
        expect(previewUrl('Mexico & CA', 'laea', 400))
            .toBe('/api/terrain/projection-preview?region=Mexico+%26+CA&projection=laea&width=400');
    });
});

describe('ordering', () => {
    it('current first, then ascending scale error, unfinished last in server order', () => {
        const loading = (id) => ({ id, name: id, description: '', current: false, state: { status: 'loading' } });
        const out = orderPanels([
            ready('mercator', 0.206), loading('b'), ready('lcc', 0.01), ready('laea', 0.015, 0, 200, 131, true), loading('a'), ready('cosine', 0.106),
        ]);
        expect(out.map((p) => p.id)).toEqual(['laea', 'lcc', 'cosine', 'mercator', 'b', 'a']);
    });
    it('names a panel that repeats an earlier one', () => {
        const out = orderPanels([ready('lambert', 0.206, 0, 205, 114), ready('equal_area', 0.206, 0, 205, 114), ready('mercator', 0.206, 0.455, 205, 137)]);
        expect(sameAs(out)).toEqual({ equal_area: 'lambert' });
    });
});

describe('apply', () => {
    beforeEach(() => { getSettings.mockReset(); saveSettings.mockReset(); });

    it('merges into the saved blob and keeps everything else', () => {
        const saved = { dem: { dim: 600 }, projection: { projection: 'cosine', clip_nans: true } };
        expect(mergeProjection(saved, 'laea')).toEqual({ dem: { dim: 600 }, projection: { projection: 'laea', clip_nans: true } });
        expect(saved.projection.projection).toBe('cosine');
        expect(mergeProjection({}, 'lcc')).toEqual({ projection: { projection: 'lcc' } });
        expect(mergeProjection({ projection: 'cosine' }, 'lcc')).toEqual({ projection: { projection: 'lcc' } });
    });

    it('GETs, merges and PUTs the settings', async () => {
        getSettings.mockResolvedValue({ data: { settings: { dem: { dim: 600 }, projection: { projection: 'cosine' } } }, error: null });
        saveSettings.mockResolvedValue({ data: {}, error: null });
        expect(await applyProjection('Mex', 'laea')).toBeNull();
        expect(getSettings).toHaveBeenCalledWith('Mex');
        expect(saveSettings).toHaveBeenCalledWith('Mex', { dem: { dim: 600 }, projection: { projection: 'laea' } });
    });

    it('treats "nothing saved" as an empty blob and reports a real failure', async () => {
        getSettings.mockResolvedValue({ data: null, error: '404 not found' });
        saveSettings.mockResolvedValue({ data: {}, error: null });
        expect(await applyProjection('Mex', 'lcc')).toBeNull();
        expect(saveSettings).toHaveBeenCalledWith('Mex', { projection: { projection: 'lcc' } });
        getSettings.mockResolvedValue({ data: null, error: '500 boom' });
        saveSettings.mockClear();
        expect(await applyProjection('Mex', 'lcc')).toBe('500 boom');
        expect(saveSettings).not.toHaveBeenCalled();
    });
});

function fakePng(id) {
    const scale = { none: 0.206, cosine: 0.106, mercator: 0.206, laea: 0.015 }[id] ?? 0.1;
    return new Response(new Blob(['png']), {
        status: 200,
        headers: {
            'Content-Type': 'image/png', 'X-Scale-Error-Max': String(scale), 'X-Area-Error-Max': '0.02',
            'X-Print-Width-Mm': '200', 'X-Print-Height-Mm': '125', 'X-Aspect': '1.6',
        },
    });
}

function mockFetch(override = {}) {
    const calls = [];
    globalThis.fetch = vi.fn(async (url) => {
        calls.push(String(url));
        if (String(url).startsWith('/api/settings/projections')) {
            return new Response(JSON.stringify({ projections: ['none', 'cosine', 'mercator', 'laea'].map((id) => ({ id, name: id, description: `${id} line` })) }),
                { status: 200, headers: { 'Content-Type': 'application/json' } });
        }
        const id = new URL(String(url), 'http://x').searchParams.get('projection');
        return override[id] ? override[id]() : fakePng(id);
    });
    return calls;
}

const props = { open: true, region: 'Mexico', current: 'laea', bbox: { north: 30, south: 10, east: -80, west: -110 } };

describe('ProjectionCompare overlay', () => {
    beforeEach(() => {
        getSettings.mockReset(); saveSettings.mockReset();
        URL.createObjectURL = vi.fn(() => 'blob:fake');
        URL.revokeObjectURL = vi.fn();
        document.body.innerHTML = '';
    });

    it('loads every projection in parallel, current first, then by error, with the numbers', async () => {
        const calls = mockFetch();
        mount(ProjectionCompare, { props, attachTo: document.body });
        await flushPromises();
        const previews = calls.filter((c) => c.startsWith('/api/terrain/projection-preview'));
        expect(previews).toHaveLength(4);
        expect(previews.every((c) => c.includes('region=Mexico') && c.includes('width=400'))).toBe(true);
        const order = [...document.querySelectorAll('[data-projection]')].map((e) => e.getAttribute('data-projection'));
        expect(order).toEqual(['laea', 'cosine', 'none', 'mercator']);
        const first = document.querySelector('[data-projection="laea"]');
        expect(first.textContent).toContain('Current');
        expect(first.textContent).toContain('1.5%');
        expect(first.textContent).toContain('200 × 125 mm');
        expect(first.querySelector('.pc-use')).toBeNull();
        expect(document.querySelector('[data-projection="cosine"] .pc-use')).not.toBeNull();
    });

    it('shows a panel error without stopping the others, and a banner when no DEM is loaded', async () => {
        mockFetch({ mercator: () => new Response(JSON.stringify({ error: 'unknown projection' }), { status: 422, headers: { 'Content-Type': 'application/json' } }) });
        mount(ProjectionCompare, { props, attachTo: document.body });
        await flushPromises();
        expect(document.querySelector('[data-projection="mercator"]').textContent).toContain('unknown projection');
        expect(document.querySelectorAll('.pc-img')).toHaveLength(3);
        expect(document.querySelector('[data-testid="pc-nodem"]')).toBeNull();
        document.body.innerHTML = '';
        mockFetch(Object.fromEntries(['none', 'cosine', 'mercator', 'laea'].map((id) => [id, () => new Response('{}', { status: 409, headers: { 'Content-Type': 'application/json' } })])));
        mount(ProjectionCompare, { props, attachTo: document.body });
        await flushPromises();
        expect(document.querySelector('[data-testid="pc-nodem"]').textContent).toContain('Load the DEM in Edit first');
    });

    it('the graticule toggle draws grid lines on every ready panel', async () => {
        mockFetch();
        mount(ProjectionCompare, { props, attachTo: document.body });
        await flushPromises();
        expect(document.querySelectorAll('.pc-grat')).toHaveLength(0);
        const box = document.querySelector('[data-testid="pc-graticule"]');
        box.checked = true;
        box.dispatchEvent(new Event('change'));
        await flushPromises();
        expect(document.querySelectorAll('.pc-grat')).toHaveLength(4);
        expect(document.querySelector('.pc-grat polyline')).not.toBeNull();
    });

    it('choosing a panel saves through settings GET/merge/PUT, then applies and closes', async () => {
        mockFetch();
        getSettings.mockResolvedValue({ data: { settings: { projection: { projection: 'laea' }, dem: { dim: 600 } } }, error: null });
        saveSettings.mockResolvedValue({ data: {}, error: null });
        const w = mount(ProjectionCompare, { props, attachTo: document.body });
        await flushPromises();
        document.querySelector('[data-testid="pc-use-cosine"]').click();
        await flushPromises();
        expect(saveSettings).toHaveBeenCalledWith('Mexico', { projection: { projection: 'cosine' }, dem: { dim: 600 } });
        expect(w.emitted('applied')[0]).toEqual(['cosine']);
        expect(w.emitted('close')).toHaveLength(1);
    });

    it('a failed save stays open and says why', async () => {
        mockFetch();
        getSettings.mockResolvedValue({ data: { settings: {} }, error: null });
        saveSettings.mockResolvedValue({ data: null, error: 'disk full' });
        const w = mount(ProjectionCompare, { props, attachTo: document.body });
        await flushPromises();
        document.querySelector('[data-testid="pc-use-none"]').click();
        await flushPromises();
        expect(w.emitted('close')).toBeUndefined();
        expect(document.body.textContent).toContain('Could not save the projection: disk full');
    });

    it('the close button emits close and Escape is wired through the escape stack', async () => {
        mockFetch();
        const w = mount(ProjectionCompare, { props, attachTo: document.body });
        await flushPromises();
        document.querySelector('[data-testid="pc-close"]').click();
        expect(w.emitted('close')).toHaveLength(1);
        document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
        expect(w.emitted('close')).toHaveLength(2);
    });

    it('revokes the picture URLs when it closes', async () => {
        mockFetch();
        const w = mount(ProjectionCompare, { props, attachTo: document.body });
        await flushPromises();
        await w.setProps({ open: false });
        expect(URL.revokeObjectURL).toHaveBeenCalledTimes(4);
        expect(document.querySelector('[data-testid="projection-compare"]')).toBeNull();
    });
});

describe('one print scale', () => {
  const ready = (id, widthMm, heightMm) => ({
    id, name: id, description: '', current: false,
    state: { status: 'ready', url: 'x', stats: { scaleErrorMax: 0, areaErrorMax: 0, widthMm, heightMm, aspect: widthMm / heightMm } },
  });
  it('fits the largest width and height in the box', async () => {
    const { pxPerMm } = await import('../../app/client/static/js/vue/lib/projection/compare');
    const panels = [ready('none', 1396, 579), ready('cosine', 600, 579)];
    expect(pxPerMm(panels, 300, 230)).toBeCloseTo(300 / 1396, 6);
    expect(pxPerMm([ready('t', 100, 400)], 300, 200)).toBeCloseTo(0.5, 6);
  });
  it('sizes every panel by printed mm at that scale', async () => {
    const { pxPerMm, frameSize } = await import('../../app/client/static/js/vue/lib/projection/compare');
    const panels = [ready('none', 1396, 579), ready('cosine', 600, 579)];
    const s = pxPerMm(panels, 300, 230);
    const a = frameSize(panels[0].state.stats, s);
    const b = frameSize(panels[1].state.stats, s);
    expect(a.width).toBeCloseTo(300, 6);
    expect(b.width / a.width).toBeCloseTo(600 / 1396, 6);
    expect(b.height).toBeCloseTo(a.height, 6);
  });
  it('has no scale until a panel is ready', async () => {
    const { pxPerMm, frameSize } = await import('../../app/client/static/js/vue/lib/projection/compare');
    expect(pxPerMm([{ id: 'a', name: 'a', description: '', current: false, state: { status: 'loading' } }], 300, 230)).toBeNull();
    expect(frameSize(ready('a', 1, 1).state.stats, null)).toBeNull();
  });
});
