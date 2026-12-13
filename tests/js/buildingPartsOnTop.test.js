// The 2D map draws building:part features after outlines (city-overlay.js and
// city-worker.js), so a tall outline such as Granada Cathedral (45 m) no longer
// hides its own lower parts. Both drawers are DOM-bound, so these read the source.
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const js = (...p) => readFileSync(join(__dirname, '..', '..', 'app', 'client', 'static', 'js', ...p), 'utf8');
const overlay = js('modules', 'layers', 'city-overlay.js');
const worker = js('workers', 'city-worker.js');
const render = js('modules', 'layers', 'city-render.js');

describe('building parts drawn on top of outlines', () => {
    it('isBuildingPart matches city2stl is_part', () => {
        const body = overlay.match(/export function isBuildingPart\(props\) \{([\s\S]*?)\n\}/)[1];
        const isPart = new Function('props', body);
        expect(isPart({ 'building:part': 'yes' })).toBe(true);
        expect(isPart({ 'building:part': 'roof' })).toBe(true);
        for (const v of ['no', 'None', 'nan', '', null, undefined]) {
            expect(isPart({ 'building:part': v })).toBe(false);
        }
        expect(isPart(undefined)).toBe(false);
    });
    it('both drawers put parts in the second half of the buckets', () => {
        expect(overlay).toMatch(/buckets\[bi \+ \(isBuildingPart\(feat\.properties\) \? ALPHA_BUCKETS : 0\)\]/);
        expect(worker).toMatch(/buckets\[bi \+ \(feat\.part \? ALPHA_BUCKETS : 0\)\]/);
        for (const src of [overlay, worker]) {
            expect(src).toMatch(/length: 2 \* ALPHA_BUCKETS/);
            expect(src).toMatch(/const bi = b % ALPHA_BUCKETS;/);
        }
    });
    it('the worker gets the part flag', () => {
        expect(render).toMatch(/part: isBuildingPart\(feat\.properties\)/);
    });
});
