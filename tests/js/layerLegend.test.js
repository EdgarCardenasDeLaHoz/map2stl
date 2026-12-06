import { describe, it, expect } from 'vitest';
import { LAYER_COLORS, layerLabel, layerColor, layerLegend, hexToRgb01, partColor }
    from '../../app/client/static/js/modules/export/city-fullmodel.js';

describe('layer legend helpers', () => {
    it('groups building-like parts under Buildings', () => {
        for (const n of ['buildings', 'churches', 'towers', 'walls', 'fortifications']) {
            expect(layerLabel(n)).toBe('Buildings');
        }
        expect(layerColor('churches')).toBe(LAYER_COLORS.Buildings);
    });
    it('labels ground layers and unknown parts', () => {
        expect(layerLabel('green')).toBe('Parks');
        expect(layerLabel('waterways')).toBe('Water');
        expect(layerLabel('water')).toBe('Water');
        expect(layerLabel('mystery')).toBe('Other');
    });
    it('palette colours are all distinct', () => {
        const v = Object.values(LAYER_COLORS);
        expect(new Set(v).size).toBe(v.length);
    });
    it('legend merges sublayers, keeps palette order, lists only what is drawn', () => {
        const l = layerLegend(['roads', 'towers', 'terrain', 'buildings']);
        expect(l.map(x => x.label)).toEqual(['Terrain', 'Buildings', 'Roads']);
        expect(l[1].names).toEqual(['towers', 'buildings']);
        expect(l[1].color).toBe(LAYER_COLORS.Buildings);
        expect(layerLegend([])).toEqual([]);
    });
    it('the built-up plateau has its own legend entry and colour, listed under the terrain', () => {
        expect(layerLabel('builtup')).toBe('Built-up');
        expect(layerColor('builtup')).not.toBe(layerColor('roads'));
        const l = layerLegend(['buildings', 'builtup', 'terrain']);
        expect(l.map(x => x.label)).toEqual(['Terrain', 'Built-up', 'Buildings']);
    });
    it('hexToRgb01 converts', () => {
        expect(hexToRgb01('#ff8000')).toEqual([1, 128 / 255, 0]);
    });
    it('partColor is unchanged for the other modes', () => {
        expect(partColor('buildings', '#123456')).toBe('#123456');
        expect(partColor('roads')).toBe('#b08b6a');
    });
});
