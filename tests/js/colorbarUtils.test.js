import { describe, it, expect } from 'vitest';
import { rampToCss, colorbarTicks } from '../../app/client/static/js/modules/export/colorbar-utils.js';

describe('colorbar-utils', () => {
    it('builds a bottom-to-top gradient', () => {
        const css = rampToCss([[0, 0, 128, 0], [1, 255, 255, 255]]);
        expect(css).toBe('linear-gradient(to top, rgb(0, 128, 0) 0.0%, rgb(255, 255, 255) 100.0%)');
    });
    it('labels max at the top, min at the bottom', () => {
        expect(colorbarTicks(5, 45)).toEqual(['45 mm', '35 mm', '25 mm', '15 mm', '5 mm']);
    });
    it('uses one decimal for a small range', () => {
        const t = colorbarTicks(0, 4);
        expect(t[0]).toBe('4.0 mm');
        expect(t[4]).toBe('0.0 mm');
    });
});
