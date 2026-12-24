/**
 * escapeStack.test.js — one Escape handler for dialogs and menus (UI audit 2026-12-24, issue 10).
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import {
    pushEscape, handleEscape, escapeDepth, escapeIsOwned,
} from '../../app/client/static/js/modules/ui/escape-stack.js';

const js = join(__dirname, '..', '..', 'app', 'client', 'static', 'js');
const read = (...p) => readFileSync(join(js, ...p), 'utf8');
const fakeDoc = { addEventListener() {} };
const esc = (extra = {}) => ({ key: 'Escape', defaultPrevented: false, preventDefault() { this.defaultPrevented = true; }, ...extra });

describe('escape stack', () => {
    it('closes only the topmost, one per press', () => {
        const log = [];
        const offA = pushEscape(() => log.push('A'), { doc: fakeDoc });
        const offB = pushEscape(() => log.push('B'), { doc: fakeDoc });
        expect(handleEscape(esc())).toBe(true);
        expect(log).toEqual(['B']);
        offB();
        expect(handleEscape(esc())).toBe(true);
        expect(log).toEqual(['B', 'A']);
        offA();
        expect(escapeDepth()).toBe(0);
        expect(handleEscape(esc())).toBe(false);
    });

    it('ignores other keys', () => {
        const off = pushEscape(() => { throw new Error('closed'); }, { doc: fakeDoc });
        expect(handleEscape({ key: 'Enter' })).toBe(false);
        off();
    });

    it('leaves Escape alone when something already used it', () => {
        const log = [];
        const off = pushEscape(() => log.push('x'), { doc: fakeDoc });
        expect(handleEscape(esc({ defaultPrevented: true }))).toBe(false);
        const own = { closest: (sel) => (sel === '[data-escape-own]' ? {} : null) };
        expect(escapeIsOwned(esc({ target: own }))).toBe(true);
        expect(handleEscape(esc({ target: own }))).toBe(false);
        expect(log).toEqual([]);
        off();
    });
});

describe('menus', () => {
    it('opening a dialog closes every open menu; a menu opening does not close a dialog', () => {
        const log = [];
        const offDialog = pushEscape(() => log.push('dialog'), { doc: fakeDoc });
        const offMenu = pushEscape(() => { log.push('menu'); offMenu(); }, { menu: true, doc: fakeDoc });
        expect(log).toEqual([]);
        const offDialog2 = pushEscape(() => log.push('dialog2'), { doc: fakeDoc });
        expect(log).toEqual(['menu']);
        offDialog2(); offDialog();
        expect(escapeDepth()).toBe(0);
    });
});

describe('wiring', () => {
    it('the header dialogs and menus register with the stack', () => {
        const h = read('vue', 'components', 'layout', 'MainHeader.vue');
        for (const ref of ['keysOpen', 'tagsOpen', 'diagOpen']) {
            expect(h).toMatch(new RegExp(`useEscapeClose\\(${ref},`));
        }
        expect(h).toMatch(/useEscapeClose\(computed\(\(\) => helpOpen\.value \|\| toolsOpen\.value\), closeHelp, \{ menu: true \}\)/);
        expect(read('vue', 'explore', 'RegionsMenu.vue')).toMatch(/useEscapeClose\(open, close, \{ menu: true \}\)/);
    });
});

describe('Diagnostics', () => {
    const h = read('vue', 'components', 'layout', 'MainHeader.vue');
    it('times out, shows the error and offers Retry', () => {
        expect(h).toMatch(/AbortController/);
        expect(h).toMatch(/@click="loadDiag"/);
        expect(h).toMatch(/Could not load diagnostics/);
    });
});
