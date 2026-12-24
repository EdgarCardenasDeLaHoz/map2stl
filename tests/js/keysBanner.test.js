/**
 * keysBanner.test.js — the "Keys & data folders" modal no longer opens itself at load; a slim banner
 * under the header names the sources that are not set up (UI audit 2026-12-24, option A).
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import {
    missingSources, bannerText, isDismissed, dismiss, KEYS_BANNER_DISMISSED,
} from '../../app/client/static/js/modules/ui/keys-banner.js';

const header = readFileSync(join(__dirname, '..', '..', 'app', 'client', 'static', 'js', 'vue', 'components', 'layout', 'MainHeader.vue'), 'utf8');
const mem = () => { const m = new Map(); return { getItem: k => m.get(k) ?? null, setItem: (k, v) => m.set(k, v) }; };
const ok = { authenticated: true }, bad = { authenticated: false };

describe('missingSources', () => {
    it('is empty when everything is configured', () => {
        expect(missingSources({ earth_engine: ok, opentopo: ok })).toEqual([]);
    });
    it('names only the failing sources', () => {
        expect(missingSources({ earth_engine: bad, opentopo: ok })).toEqual(['Earth Engine']);
        expect(missingSources({ earth_engine: ok, opentopo: bad })).toEqual(['OpenTopography']);
        expect(missingSources({ earth_engine: bad, opentopo: bad })).toEqual(['Earth Engine', 'OpenTopography']);
    });
    it('bannerText reads naturally', () => {
        expect(bannerText(['Earth Engine'])).toMatch(/^Earth Engine not set up/);
        expect(bannerText(['Earth Engine', 'OpenTopography'])).toMatch(/^Earth Engine and OpenTopography not set up/);
    });
});

describe('dismissal', () => {
    it('persists for the session', () => {
        const s = mem();
        expect(isDismissed(s)).toBe(false);
        dismiss(s);
        expect(isDismissed(s)).toBe(true);
        expect(s.getItem(KEYS_BANNER_DISMISSED)).toBe('1');
    });
});

describe('MainHeader.vue wiring', () => {
    it('does not open the dialog on load', () => {
        const mounted = header.slice(header.indexOf('const missing = ref'), header.indexOf('async function startEeAuth'));
        expect(mounted).toMatch(/missingSources\(data\)/);
        expect(mounted).not.toMatch(/openKeys\(\)\s*;\s*\n\s*\} catch/);
        expect(header).not.toMatch(/map2stl_keysPrompted/);
    });
    it('banner has Set up (opens the dialog) and a dismiss button', () => {
        expect(header).toMatch(/class="keys-banner"[\s\S]*@click="bannerSetUp"[\s\S]*@click="dismissBanner"/);
        expect(header).toMatch(/function bannerSetUp\(\) \{ openKeys\(\); \}/);
    });
    it('banner is hidden until the status request resolves', () => {
        expect(header).toMatch(/const missing = ref<string\[\]>\(\[\]\)/);
        expect(header).toMatch(/bannerOpen = computed\(\(\) => missing\.value\.length > 0/);
    });
    it('Settings still lists the dialog', () => {
        expect(header).toMatch(/label: 'Keys & data folders'[^\n]*openKeys\(\)/);
    });
});
