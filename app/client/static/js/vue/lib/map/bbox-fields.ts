/**
 * vue/lib/map/bbox-fields.ts - the Edit page's N/S/E/W box fields (BboxPanel.vue's inputs bind
 * to `bboxFields`; legacy modules fill it through composables/useBboxEditor.ts::setBboxInputValues).
 *
 * Reactive state from `@vue/reactivity` (the same system `vue` re-exports), not a Pinia store:
 * legacy modules import this chain in node tests that stub `document`, and `vue`'s DOM
 * runtime cannot load there. Values stay as typed (number from the input, or a "12.34567" string
 * written by code); '' is empty.
 */
// eslint-disable-next-line vue/prefer-import-from-vue -- 'vue' loads the DOM runtime, which node tests cannot (see above)
import { reactive } from '@vue/reactivity';

export type BboxField = number | string;

export const bboxFields = reactive({
    north: '' as BboxField,
    south: '' as BboxField,
    east: '' as BboxField,
    west: '' as BboxField,
});

/** The four fields as numbers (NaN when empty or not a number). */
export function bboxNumbers(): { n: number; s: number; e: number; w: number } {
    const f = (v: BboxField) => parseFloat(String(v));
    return { n: f(bboxFields.north), s: f(bboxFields.south), e: f(bboxFields.east), w: f(bboxFields.west) };
}

/** Fill the fields, rounded to 5 decimals. */
export function setBboxFields(n: unknown, s: unknown, e: unknown, w: unknown): void {
    const fmt = (v: unknown) => parseFloat(String(v)).toFixed(5);
    bboxFields.north = fmt(n);
    bboxFields.south = fmt(s);
    bboxFields.east = fmt(e);
    bboxFields.west = fmt(w);
}
