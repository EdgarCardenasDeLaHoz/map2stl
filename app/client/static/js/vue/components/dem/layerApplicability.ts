/**
 * layerApplicability.ts — whether a layer's controls apply to the open region.
 * City and trail data are only fetched for areas up to CITY_COARSE_MAX_DIAG_KM across; a larger
 * region keeps its stored setting but shows the layer as not applicable (switch off and disabled,
 * the reason inline, the settings panel inert). Used by EditLayersPanel.vue and LayerSettings.vue.
 */
import { bboxDiagonalKm } from '../../../modules/export/print-scale.js';

export const DEFAULT_CITY_MAX_KM = 25;

type Box = { north: number; south: number; east: number; west: number };

/** The two layers whose data is capped by area. */
export function isAreaLimited(layerId: string): boolean {
  return layerId === 'city' || layerId === 'trails';
}

/** True when the region's diagonal is over the limit. No region: not too large. */
export function areaTooLarge(box: Box | null | undefined, maxKm: number | null | undefined): boolean {
  if (!box) return false;
  return bboxDiagonalKm(box) > (maxKm ?? DEFAULT_CITY_MAX_KM);
}

/** The reason shown inline, or '' when the layer applies. */
export function notApplicableReason(
  layerId: string, box: Box | null | undefined, maxKm: number | null | undefined,
): string {
  if (!isAreaLimited(layerId) || !areaTooLarge(box, maxKm)) return '';
  const lim = Math.round(maxKm ?? DEFAULT_CITY_MAX_KM);
  return `Area too large for ${layerId === 'city' ? 'city detail' : 'trail data'} \u2014 limit ${lim} km`;
}

/** The switch as shown: a stored "on" reads off while the layer cannot apply (the store is untouched). */
export function switchShownOn(inModel: boolean, reason: string): boolean {
  return inModel && !reason;
}
