/**
 * panoHeights.test.js: the Street View heights request field, the single-reading filter and
 * the colour classes (app/client/static/js/modules/layers/pano-heights.js).
 */
import { describe, it, expect } from 'vitest';
import { panoramaHeightsParam, withoutSingles, heightClass, heightClassCounts } from '../../app/client/static/js/modules/layers/pano-heights.js';

const f = (props) => ({ type: 'Feature', properties: props });

describe('panoramaHeightsParam', () => {
  it('is auto by default, off when off, the report name when one is chosen', () => {
    expect(panoramaHeightsParam(undefined)).toBe('auto');
    expect(panoramaHeightsParam({ mode: 'off', report: 'x', singles: true })).toBe('off');
    expect(panoramaHeightsParam({ mode: 'auto', report: 'Cartagena v20', singles: true })).toEqual(['Cartagena v20']);
  });
});

describe('withoutSingles', () => {
  const single = f({ height_m: 22, height_source: 'panorama_single', height_tier: 'single', height_report: 'r', height_prev_m: 10, height_prev_source: 'default' });
  const both = f({ height_m: 40, height_source: 'panorama_corroborated', height_tier: 'corroborated' });
  it('returns the same list when singles are included', () => {
    const l = [single, both];
    expect(withoutSingles(l, true)).toBe(l);
  });
  it('gives a single reading its previous height and source back', () => {
    const [a, b] = withoutSingles([single, both], false);
    expect(a.properties).toEqual({ height_m: 10, height_source: 'default', height_single_off: true });
    expect(b).toBe(both);
  });
  it('pins a flagged building for the export even after the preview took it back', () => {
    const [prev] = withoutSingles([single], false);
    const [a] = withoutSingles([prev], false, { pin: true });
    expect(a.properties.height_source).toBe('user_override');
    expect(a.properties.height_m).toBe(10);
  });
  it('pins it as a user height for the export', () => {
    const [a] = withoutSingles([single], false, { pin: true });
    expect(a.properties.height_source).toBe('user_override');
    expect(a.properties.height_m).toBe(10);
  });
});

describe('heightClass', () => {
  it('maps sources to the four colours', () => {
    expect(heightClass({ height_source: 'panorama_corroborated' })).toBe('corroborated');
    expect(heightClass({ height_source: 'panorama_single' })).toBe('single');
    expect(heightClass({ height_source: 'osm_tag' })).toBe('osm');
    expect(heightClass({ height_source: 'survey_fill' })).toBe('osm');
    expect(heightClass({ height_source: 'default' })).toBe('estimate');
    expect(heightClass({})).toBe('estimate');
  });
  it('counts', () => {
    expect(heightClassCounts([f({ height_source: 'osm_tag' }), f({}), f({})])).toMatchObject({ osm: 1, estimate: 2 });
  });
});

import { hoverCard, streetViewCount, hexToRgb } from '../../app/client/static/js/modules/layers/pano-heights.js';
describe('viewer helpers', () => {
  it('hover card shows what the height replaced', () => {
    const c = hoverCard({ name: 'Hotel', height_m: 65.94, height_source: 'panorama_corroborated', height_prev_m: 10, height_prev_source: 'default', height_report: 'Cartagena_v20' });
    expect(c).toMatchObject({ name: 'Hotel', height: '65.9 m', cls: 'corroborated' });
    expect(c.prev).toBe('Was 10 m (estimate) · report Cartagena v20');
  });
  it('counts Street View buildings and parses colours', () => {
    expect(streetViewCount([f({ height_source: 'panorama_single' }), f({ height_source: 'osm_tag' })])).toBe(1);
    expect(hexToRgb('#ff0000')).toEqual([1, 0, 0]);
  });
});
