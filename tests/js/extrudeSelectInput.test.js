/**
 * extrudeSelectInput.test.js — dropdowns in the Extrude view must be changeable by hand.
 *
 * A real <select> choice fires `input`, lets microtasks (Vue's re-render) run, then fires
 * `change`. ModelContainer bumped formTick on every `input`, and that re-render put each
 * :value / v-model select back to its old value before `change` read it: Height ramp,
 * Print profile, Colour by and Piece could not be changed (2026-12-23). Scripted events
 * fired in one task skip the re-render, which is why it went unseen.
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const src = readFileSync(join(__dirname, '..', '..', 'app', 'client', 'static', 'js', 'vue',
    'components', 'views', 'ModelContainer.vue'), 'utf8');

describe('ModelContainer formTick on input', () => {
    it('the container does not re-render on a select\'s input event', () => {
        expect(src).toMatch(/id="modelContainer"[^>]*@input="onFormInput"/);
        expect(src).not.toMatch(/@input="formTick\+\+"/);
    });

    it('onFormInput skips selects and counts every other control', () => {
        const fn = src.match(/^function onFormInput\(e: Event\) \{[\s\S]*?^\}$/m)[0]
            .replace('(e: Event)', '(e)');
        class HTMLSelectElement {}
        const formTick = { value: 0 };
        const onFormInput = new Function('formTick', 'HTMLSelectElement', `${fn}; return onFormInput;`)(
            formTick, HTMLSelectElement);
        onFormInput({ target: new HTMLSelectElement() });
        expect(formTick.value).toBe(0);
        onFormInput({ target: {} });
        expect(formTick.value).toBe(1);
    });

    it('the Height ramp reads its value on input', () => {
        const overlay = readFileSync(join(__dirname, '..', '..', 'app', 'client', 'static', 'js', 'vue',
            'components', 'views', 'model', 'ModelOverlay.vue'), 'utf8');
        expect(overlay).toMatch(/aria-label="Height ramp"[^>]*@input="onRamp"/);
    });
});
