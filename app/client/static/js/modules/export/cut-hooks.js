/**
 * modules/export/cut-hooks.js — what the rest of the app lends to cut-state.js.
 *
 * cut-state.js cannot import these (they import it, and a module that runs first must not read
 * what a later one registers at import time), so they register here: ui/presets.js (the whole
 * form, the autosave) and export/model-viewer.js (the 3D rebuild). Empty until then.
 */
export const cutHooks = { collectSettings: null, scheduleSave: null, rebuild: null };
export function registerCutHooks(hooks) { Object.assign(cutHooks, hooks); }
