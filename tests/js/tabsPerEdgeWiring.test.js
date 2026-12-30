/**
 * tabsPerEdgeWiring.test.js — "Tabs per edge" 1 | 2 control (#splitTabsPerEdge) on the Joints page:
 * the export request, the preview knob, presets and the redraw listener all read the same field.
 * The modules are side-effecting browser scripts, so the code under test is sliced out of the source.
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const js = (...p) => readFileSync(join(__dirname, '..', '..', 'app', 'client', 'static', 'js', ...p), 'utf8');

describe('export-handlers.js', () => {
    const src = js('modules', 'export', 'export-handlers.js');
    const fn = src.match(/^export function tabsPerEdgeValue\(\) \{[\s\S]*?^\}$/m);
    const read = v => new Function('document', `${fn[0].replace('export ', '')}; return tabsPerEdgeValue();`)(
        { getElementById: () => (v === undefined ? null : { value: v }) });

    it('reads 1, defaults to 2', () => {
        expect(read('1')).toBe(1);
        expect(read('2')).toBe(2);
        expect(read('')).toBe(2);
        expect(read(undefined)).toBe(2);
    });

    it('sends tabs_per_edge only for the notched shape', () => {
        expect(src).toMatch(/shape === 'notched' \? \{ tabs_per_edge: tabsPerEdgeValue\(\) \}/);
    });
});

describe('other consumers', () => {
    it('presets save and restore it beside knob_shape', () => {
        const src = js('modules', 'ui', 'presets.js');
        expect(src).toMatch(/tabs_per_edge: _int\('splitTabsPerEdge', 2\)/);
        expect(src).toMatch(/set\('splitTabsPerEdge', spl\.tabs_per_edge\)/);
    });
    it('preview knob and redraw listener use it', () => {
        expect(js('modules', 'export', 'viewer', 'pieces.js')).toMatch(/tabsPerEdge: parseInt\(document\.getElementById\('splitTabsPerEdge'\)/);
        expect(js('modules', 'events', 'event-listeners-export.js')).toMatch(/'splitTabsPerEdge'/);
    });
});
