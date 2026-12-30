/**
 * cityFullRequest.test.js — viewer/city.js's finished-model request key and the F-DETAIL
 * switches that rebuild it (listener in model-viewer.js). These are side-effecting browser modules, so
 * _fullModelRequest() is sliced out of the real source (as previewGate.test.js does).
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const exportDir = join(__dirname, '..', '..', 'app', 'client', 'static', 'js', 'modules', 'export');
const source = readFileSync(join(exportDir, 'model-viewer.js'), 'utf8');
const cityMatch = readFileSync(join(exportDir, 'viewer', 'city.js'), 'utf8')
    .match(/^export function _fullModelRequest\(\) \{[\s\S]*?^\}$/m);
const match = [cityMatch[0].replace(/^export /, '')];
const make = (body) => new Function('window', '_isCityBox',
    `${match[0]}; return _fullModelRequest;`)({ cityExportBody: () => body }, () => true);

describe('_fullModelRequest key', () => {
    const base = { layers: { buildings: { enabled: true } }, roof_shapes: 'auto', reference_landmarks: false };
    const key = (b) => make(b)().key;

    it('changes with reference_landmarks, roof_shapes and trees', () => {
        const k = key(base);
        expect(key({ ...base, reference_landmarks: true })).not.toBe(k);
        expect(key({ ...base, roof_shapes: 'off' })).not.toBe(k);
        expect(key({ ...base, layers: { ...base.layers, trees: { enabled: true } } })).not.toBe(k);
        expect(key(base)).toBe(k);
    });
});

describe('F-DETAIL switches schedule a rebuild', () => {
    it('model-viewer listens for #cityAlhambra, #cityRoofShapes, #cityTrees and the trails switches', () => {
        expect(source).toMatch(/\^\(city\(Alhambra\|RoofShapes\|Trees\)\|trailsShow\(Ski\|Hiking\|Areas\)\)\$/);
        expect(source).toMatch(/detailControl\.test\(e\.target\?\.id \|\| ''\)\) refreshCityLayers\(\)/);
    });
});
