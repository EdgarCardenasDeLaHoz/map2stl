/**
 * toolRegion.test.js — Tools pages open on the selected region (UI audit 2026-12-24, issue 9).
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { normalizeName, matchSite, pickForRegion } from '../../app/client/static/js/modules/ui/tool-region.js';

const js = join(__dirname, '..', '..', 'app', 'client', 'static', 'js');
const read = (...p) => readFileSync(join(js, ...p), 'utf8');
const areas = [
    { id: 'cartagena', label: 'Cartagena', photos: 12 },
    { id: 'granada', label: 'Granada', photos: 0 },
    { id: 'barcelona', label: 'Barcelona', photos: 3 },
];
const opts = { label: (r) => r.label, hasData: (r) => r.photos > 0, noun: 'photos' };

describe('normalizeName', () => {
    it('drops accents, case and punctuation', () => {
        expect(normalizeName('Málaga, Spain')).toBe('malaga spain');
    });
});

describe('matchSite', () => {
    it('matches exactly and by containment on whole words', () => {
        expect(matchSite('Cartagena', areas, opts).id).toBe('cartagena');
        expect(matchSite('Cartagena old town', areas, opts).id).toBe('cartagena');
    });
    it('prefers the longest match', () => {
        const items = [{ label: 'Nice' }, { label: 'Nice Old Town' }];
        expect(matchSite('Nice Old Town 2', items, { label: (x) => x.label }).label).toBe('Nice Old Town');
    });
    it('does not match inside a word', () => {
        expect(matchSite('Barcelonnette', areas, opts)).toBeNull();
    });
    it('is null with no region', () => {
        expect(matchSite('', areas, opts)).toBeNull();
    });
});

describe('pickForRegion', () => {
    it('opens on the region when it has data', () => {
        expect(pickForRegion('Barcelona', areas, opts)).toEqual({ item: areas[2], note: '' });
    });
    it('says so when the region has none, even if its site exists with no data', () => {
        const r = pickForRegion('Granada', areas, opts);
        expect(r.item).toBeNull();
        expect(r.note).toBe('No photos for Granada \u2014 pick a site.');
    });
    it('is silent when no region is selected', () => {
        expect(pickForRegion('', areas, opts)).toEqual({ item: null, note: '' });
    });
});

describe('wiring', () => {
    const views = ['PhotoSolvePage', 'PlateAlignPage', 'BenchmarkPage'];
    it.each(views)('%s follows the region and shows the note', (name) => {
        const src = read('vue', 'components', 'views', `${name}.vue`);
        expect(src).toMatch(/pickForRegion/);
        expect(src).toMatch(/regionNote/);
        expect(src).toMatch(/watch\(\(\) => store\.selectedRegion\?\.name/);
    });
    it.each([...views, 'HeightsPage'])('%s stays dark whatever the system theme', (name) => {
        expect(read('vue', 'components', 'views', `${name}.vue`)).not.toMatch(/@media \(prefers-color-scheme: light\)/);
    });
    it('Tools pages mark the body so no tab looks current', () => {
        expect(read('modules', 'ui', 'view-management.js')).toMatch(/classList\.toggle\('tool-view'/);
        expect(readFileSync(join(js, '..', 'css', 'app.css'), 'utf8')).toMatch(/body\.tool-view \.tab\.step-next/);
    });
});
