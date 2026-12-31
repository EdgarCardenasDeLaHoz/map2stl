// @vitest-environment happy-dom
import { describe, it, expect, vi } from 'vitest';
import { mount } from '@vue/test-utils';
import { nextTick } from 'vue';

const { onBboxTyped, reloadFromInputs } = vi.hoisted(() => ({
    onBboxTyped: vi.fn(() => ({ latOk: false, lonOk: true })), reloadFromInputs: vi.fn(),
}));
vi.mock('../../../app/client/static/js/vue/composables/useBboxEditor.ts', () => ({
    onBboxTyped, reloadFromInputs, saveBboxToRegion: vi.fn(),
    useBboxMiniMap: () => ({ show: vi.fn(), dispose: vi.fn() }),
    useGridRedraw: () => () => {},
}));

import BboxPanel from '../../../app/client/static/js/vue/components/views/BboxPanel.vue';
import { bboxFields, setBboxFields } from '../../../app/client/static/js/vue/lib/map/bbox-fields.ts';

describe('BboxPanel', () => {
    it('shows the fields set by code, and flags a bad latitude only after typing', async () => {
        const w = mount(BboxPanel);
        setBboxFields(10, 5, 20, 15);
        await nextTick();
        expect(w.find('#bboxNorth').element.value).toBe('10.00000');
        expect(w.find('#bboxNorth').attributes('style') || '').not.toContain('border');
        await w.find('#bboxNorth').setValue('1');
        expect(bboxFields.north).toBe(1);
        expect(onBboxTyped).toHaveBeenCalled();
        expect(w.find('#bboxNorth').attributes('style')).toContain('border-color');
        expect(w.find('#bboxEast').attributes('style') || '').not.toContain('border');
    });

    it('Enter and Reload both reload', async () => {
        const w = mount(BboxPanel);
        await w.find('#bboxNorth').trigger('keydown', { key: 'Enter' });
        await w.find('#bboxReloadBtn').trigger('click');
        expect(reloadFromInputs).toHaveBeenCalledTimes(2);
    });

    it('the Map button opens the mini-map container', async () => {
        const w = mount(BboxPanel);
        expect(w.find('#bboxMiniMap').classes()).toContain('hidden');
        await w.find('#editBboxOnMapBtn').trigger('click');
        expect(w.find('#bboxMiniMap').classes()).not.toContain('hidden');
        expect(w.find('#editBboxOnMapBtn').classes()).toContain('mini-map-open');
    });
});
