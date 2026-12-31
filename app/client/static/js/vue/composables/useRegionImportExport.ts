/**
 * vue/composables/useRegionImportExport.ts — import/export saved regions as JSON.
 *
 * useRegionImportExport() → { exportRegionsJson(), importRegionsJsonFile(file) }
 *   exportRegionsJson()          — download all regions + saved settings
 *   importRegionsJsonFile(file)  — import regions from a JSON file, then reload the list
 * Used by explore/RegionsMenu.vue.
 */
import { api } from '../../modules/core/api.js';
import { showToast } from '../../modules/core/ui-helpers.js';
import { useRegionsStore } from '../stores/regions';

function _downloadJson(filename: string, payload: unknown): void {
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
}

function _parseImportedRegions(payload: any): any[] | null {
    if (Array.isArray(payload)) return payload;
    if (payload && Array.isArray(payload.regions)) return payload.regions;
    return null;
}

function _validateRegionShape(region: any): { ok: false; error: string } | { ok: true; region: any } {
    if (!region || typeof region !== 'object') {
        return { ok: false, error: 'Region must be an object' };
    }

    const required = ['name', 'north', 'south', 'east', 'west'];
    for (const key of required) {
        if (!(key in region)) {
            return { ok: false, error: `Missing required field: ${key}` };
        }
    }

    const north = Number(region.north);
    const south = Number(region.south);
    const east = Number(region.east);
    const west = Number(region.west);
    if ([north, south, east, west].some(Number.isNaN)) {
        return { ok: false, error: 'Bounding box values must be numeric' };
    }
    if (north <= south) {
        return { ok: false, error: 'north must be greater than south' };
    }
    if (east <= west) {
        return { ok: false, error: 'east must be greater than west' };
    }

    return {
        ok: true,
        region: {
            name: String(region.name),
            north,
            south,
            east,
            west,
            description: region.description ?? null,
            label: region.label ?? null,
            parameters: region.parameters && typeof region.parameters === 'object'
                ? region.parameters
                : undefined,
            settings: region.settings && typeof region.settings === 'object'
                ? region.settings
                : null,
            notes: typeof region.notes === 'string' ? region.notes : '',
            // Region tags (ski filter) travel with the export; older files have none.
            tags: Array.isArray(region.tags) ? region.tags : undefined,
            tags_auto: Array.isArray(region.tags_auto) ? region.tags_auto : undefined,
            tags_removed: Array.isArray(region.tags_removed) ? region.tags_removed : undefined,
        },
    };
}

async function exportRegionsJson(): Promise<void> {
    const { data, error } = await api.regions.list();
    if (error) {
        showToast(`Export failed: ${error}`, 'error');
        return;
    }

    const regions = data?.regions || [];
    if (!regions.length) {
        showToast('No saved regions to export.', 'warning');
        return;
    }

    const regionsWithSettings = await Promise.all(regions.map(async (region: any) => {
        const { data: settingsData, error: settingsError } = await api.regions.getSettings(region.name);
        return {
            ...region,
            settings: settingsError ? {} : (settingsData?.settings || {}),
        };
    }));

    _downloadJson('regions.json', {
        version: 1,
        exported_at: new Date().toISOString(),
        region_count: regionsWithSettings.length,
        regions: regionsWithSettings,
    });

    showToast(`Exported ${regionsWithSettings.length} regions`, 'success');
}

async function importRegionsJsonFile(file: File | null | undefined): Promise<void> {
    if (!file) return;

    let parsed;
    try {
        parsed = JSON.parse(await file.text());
    } catch (error: any) {
        showToast(`Import failed: ${error?.message || error}`, 'error');
        return;
    }

    const importedRegions = _parseImportedRegions(parsed);
    if (!importedRegions || !importedRegions.length) {
        showToast('Import failed: no regions found in JSON file.', 'error');
        return;
    }

    let imported = 0;
    let failed = 0;

    for (const rawRegion of importedRegions) {
        const checked = _validateRegionShape(rawRegion);
        if (!checked.ok) {
            failed += 1;
            continue;
        }

        const { settings, notes, ...regionPayload } = checked.region;
        const { error } = await api.regions.create(regionPayload);
        if (error) {
            failed += 1;
            continue;
        }

        if (notes && notes.trim()) {
            const { error: notesError } = await api.regions.saveNotes(regionPayload.name, notes);
            if (notesError) {
                failed += 1;
                continue;
            }
        }

        if (settings && Object.keys(settings).length > 0) {
            const { error: settingsError } = await api.regions.saveSettings(regionPayload.name, settings);
            if (settingsError) {
                failed += 1;
                continue;
            }
        }

        imported += 1;
    }

    await useRegionsStore().load();

    if (imported > 0) {
        const message = failed > 0
            ? `Imported ${imported} regions (${failed} skipped)`
            : `Imported ${imported} regions`;
        showToast(message, failed > 0 ? 'info' : 'success');
        return;
    }

    showToast('Import failed: no regions were imported.', 'error');
}

export function useRegionImportExport() {
    return { exportRegionsJson, importRegionsJsonFile };
}
