/**
 * stores/regions.ts - the Explore page's regions: the saved list, the list controls (scope,
 * search, continent and category filters, paging), hover, the region editor target and the
 * CRUD calls.
 *
 * The region objects themselves live in `useAppStore().coordinatesData` (and the selection in
 * `selectedRegion`), because Edit and Extrude read those through `window.appState`; this store
 * is the one place that writes them (F-UNIFY Phase 6). Selecting still goes through
 * `selectCoordinate(index)` (composables/useRegionSelection.ts), which loads the region's
 * settings and fires REGION_SELECTED.
 */
import { defineStore } from 'pinia';
import { useAppStore } from './app';
import type { PrintedModels, Region } from './types';
import {
    buildListModel, categoryMenu, continentOptions, continentPool, resolveContinent,
    type IsPrinted, type ListModel, type Scope, type ViewBox,
} from '../explore/regionList';
import { selectViewportRegions } from '../lib/regions/viewport-regions';
import { printedEntry } from '../lib/regions/printed-models';
import {
    noteFor, planNotesMigration, readLocalNotes, renameLocalNote, writeLocalNote,
} from '../explore/notesMigration';
import { api as apiClient } from '../../modules/core/api.js';
import { showToast } from '../../modules/core/ui-helpers.js';
import { goToEdit, selectCoordinate } from '../composables/useRegionSelection';
import { setSelectedRegion } from '../../modules/core/app-accessors.js';

type ApiResult<T = any> = Promise<{ data: T; error: string | null }>;
export interface RegionsApi {
    list(): ApiResult;
    create(payload: Record<string, unknown>): ApiResult;
    update(name: string, payload: Record<string, unknown>): ApiResult;
    delete(name: string): ApiResult;
    getNotes?(name: string): ApiResult;
    saveNotes(name: string, notes: string): ApiResult;
}

let _api: RegionsApi | null = null;
/** Tests inject a fake; the app uses api.regions. */
export function setRegionsApi(api: RegionsApi | null): void { _api = api; }
function api(): RegionsApi {
    return _api ?? apiClient.regions;
}
function toast(msg: string, type = 'info'): void {
    showToast(msg, type);
}

// One module graph, so the printed-report request state exists once.
const _printed: { timer: ReturnType<typeof setTimeout> | null; promise: Promise<void> | null } =
    { timer: null, promise: null };
const PRINTED_POLL_MS = 3000;

export type SelectFn = (index: number, opts?: Record<string, unknown>) => Promise<void> | void;

export const useRegionsStore = defineStore('regions', {
    state: () => ({
        loading: false,
        loaded: false,
        error: '',
        scope: 'view' as Scope,
        search: '',
        continent: 'all',
        /** Category filter: 'all' | 'ski' | 'city' | 'printed' | 'untagged' (regionList.ts). */
        category: 'all',
        page: 0,
        collapsed: [] as string[],
        /** Saved-region boxes drawn on the map (the "Show boxes" switch, F-UNIFY M13). */
        boxesVisible: true,
        /** The map's visible bounds, pushed by ExploreMap.vue; null until it is laid out. */
        view: null as ViewBox | null,
        /** Region whose row or box the pointer is over (linked both ways). */
        hoverName: null as string | null,
        /** Region the editor is open on; null = list shown. */
        editingName: null as string | null,
        /** Wide table (the panel widened to the full page). */
        tableOpen: false,
        tableSearch: '',
        tableCategory: '',
        /** Bumped when the boxes must be rebuilt (a load, or a changed region). */
        drawVersion: 0,
    }),
    getters: {
        regions(): Region[] {
            return useAppStore().coordinatesData as Region[];
        },
        selectedName(): string | null {
            return (useAppStore().selectedRegion as Region | null)?.name ?? null;
        },
        continents(): string[] {
            return continentOptions(this.regions);
        },
        /** Whether a region has a printed file (GET /api/regions/printed, loadPrinted). */
        isPrinted(): IsPrinted {
            const data = useAppStore().printedModels;
            return (name: string) => !!printedEntry(name, data);
        },
        /** The category menu with live counts. */
        categories(): Array<{ value: string; label: string; count: number }> {
            return categoryMenu(this.regions, this.isPrinted);
        },
        /** The regions the continent and category filters let through: what the map and the list draw from. */
        pool(): Region[] {
            return continentPool(this.regions, this.continent, this.category, this.isPrinted) as Region[];
        },
        /** The regions the map draws: the viewport set (<= 20 that fit the view + the selected one). */
        mapRegions(): Region[] {
            if (!this.boxesVisible) return [];
            return selectViewportRegions(this.pool, this.view, this.selectedName).regions as Region[];
        },
        list(): ListModel {
            return buildListModel({
                regions: this.regions, scope: this.scope, search: this.search,
                continent: this.continent, category: this.category, isPrinted: this.isPrinted,
                page: this.page, view: this.view,
                selectedName: this.selectedName,
            });
        },
        editing(): Region | null {
            return this.editingName ? this.regions.find((r) => r.name === this.editingName) ?? null : null;
        },
    },
    actions: {
        indexOf(name: string): number {
            return this.regions.findIndex((r) => r.name === name);
        },

        /** Fetch the saved regions, then upload any browser-local notes the server lacks. */
        async load(): Promise<void> {
            this.loading = true;
            this.error = '';
            try {
                const { data, error } = await api().list();
                if (error) throw new Error(error);
                const regions = (data?.regions || []) as Region[];
                useAppStore().coordinatesData = regions;
                // The legacy `selectedRegion` object belongs to the previous list: re-point it.
                const sel = useAppStore().selectedRegion as Region | null;
                if (sel) {
                    const fresh = regions.find((r) => r.name === sel.name);
                    if (fresh && fresh !== sel) useAppStore().selectedRegion = fresh;
                }
                this.loaded = true;
                this.drawVersion++;
                void this.migrateNotes(regions);
            } catch (e) {
                this.error = e instanceof Error ? e.message : String(e);
                console.error('Error loading regions:', e);
            } finally {
                this.loading = false;
            }
        },

        /**
         * Fetch the printed-model report into `appState.printedModels`. Concurrent and later
         * callers share one request (memoised); pass {force: true}, or call invalidatePrinted(),
         * when the printed state may have changed. Polls every 3 s while the server is scanning.
         */
        loadPrinted({ force = false }: { force?: boolean } = {}): Promise<void> {
            if (force) this.invalidatePrinted();
            if (!_printed.promise) _printed.promise = this._fetchPrinted();
            return _printed.promise;
        },

        /** Forget the loaded report so the next loadPrinted() asks the server again. */
        invalidatePrinted(): void {
            if (_printed.timer) clearTimeout(_printed.timer);
            _printed.promise = null;
        },

        async _fetchPrinted(): Promise<void> {
            try {
                const res = await fetch('/api/regions/printed');
                if (res.ok) {
                    const data = (await res.json()) as PrintedModels;
                    useAppStore().printedModels = data;
                    if (data.status === 'scanning') {
                        _printed.timer = setTimeout(() => void this.loadPrinted({ force: true }), PRINTED_POLL_MS);
                    }
                } else {
                    _printed.promise = null;
                }
            } catch {
                // Offline or server restarting: the flag is optional, leave it off.
                _printed.promise = null;
            }
        },

        /** One-time: push notes saved in this browser to the server where it has none. */
        async migrateNotes(regions: Region[]): Promise<void> {
            const plan = planNotesMigration(regions, readLocalNotes());
            for (const { name, notes } of plan) {
                const { error } = await api().saveNotes(name, notes);
                if (!error) {
                    const r = this.regions.find((x) => x.name === name);
                    if (r) r.notes = notes;
                }
            }
        },

        /** The note to show for a region: the server's, else this browser's fallback copy. */
        noteOf(region: Region | null): string {
            return region ? noteFor(region, readLocalNotes()) : '';
        },

        async select(name: string, opts: Record<string, unknown> = {}): Promise<void> {
            const i = this.indexOf(name);
            if (i < 0) return;
            await (selectCoordinate as SelectFn)(i, opts);
        },

        /** Open the sidebar editor on a region, selecting it first when it is not already. */
        async openEditor(name: string): Promise<void> {
            if (this.indexOf(name) < 0) return;
            if (this.selectedName !== name) await this.select(name);
            this.editingName = name;
        },

        /** Select a region and open the Edit page on it (the "✏ Edit" button). */
        async goToEdit(name: string): Promise<void> {
            const i = this.indexOf(name);
            if (i >= 0) await goToEdit(i);
        },

        async create(payload: Record<string, unknown>): Promise<boolean> {
            const { data, error } = await api().create(payload);
            if (error) {
                toast('Could not save the region: ' + ((data as any)?.error || (data as any)?.detail || error), 'error');
                return false;
            }
            await this.load();
            return true;
        },

        /**
         * Save the editor's changes in one PUT (a different `name` renames, 409 if taken), then
         * the note. Returns the saved name, or null on failure.
         */
        async update(oldName: string, payload: { name: string; label: string; north: number; south: number;
            east: number; west: number; tags?: string[]; tags_auto?: string[]; tags_removed?: string[] },
        notes: string): Promise<string | null> {
            const region = this.regions.find((r) => r.name === oldName);
            if (!region) return null;
            const { error } = await api().update(oldName, {
                ...payload, description: (region as any).description ?? null,
            });
            if (error) { toast(`Save failed: ${error}`, 'error'); return null; }
            const name = payload.name;
            if (name !== oldName) renameLocalNote(oldName, name);
            const noteRes = await api().saveNotes(name, notes);
            if (noteRes.error) toast(`Region saved, but its notes were not: ${noteRes.error}`, 'warning');
            writeLocalNote(name, notes);
            // Keep the selection on the saved region: lists and boxes rebuild from fresh objects.
            const app = useAppStore();
            const wasSelected = (app.selectedRegion as Region | null)?.name === oldName;
            if (this.editingName === oldName) this.editingName = name;
            await this.load();
            const fresh = this.regions.find((r) => r.name === name);
            if (fresh && wasSelected) {
                setSelectedRegion(fresh);
                app.selectedRegion = fresh;
            }
            toast(name !== oldName ? `Renamed to "${name}"` : 'Region saved', 'success');
            return name;
        },

        /** Delete after a confirm; clears the selection and the editor when they were this region. */
        async remove(name: string): Promise<boolean> {
            if (!this.regions.some((r) => r.name === name)) return false;
            if (!confirm(`Delete region "${name}"? Its saved settings are deleted too.`)) return false;
            const { error } = await api().delete(name);
            if (error) { toast(`Failed to delete region: ${error}`, 'error'); return false; }
            const app = useAppStore();
            if ((app.selectedRegion as Region | null)?.name === name) {
                setSelectedRegion(null);
                app.selectedRegion = null;
            }
            if (this.editingName === name) this.editingName = null;
            toast(`Region "${name}" deleted`, 'success');
            await this.load();
            return true;
        },

        resolveContinent(region: Region): string {
            return resolveContinent(region);
        },
        setScope(scope: Scope): void { this.scope = scope; this.page = 0; },
        setSearch(q: string): void { this.search = q; this.page = 0; },
        setContinent(c: string): void { this.continent = c; this.page = 0; },
        /**
         * Tags are written server-side ("Find ski areas", maybe in another tab) after the list
         * was loaded, so choosing a category re-reads the regions.
         */
        setCategory(c: string): void {
            this.category = c;
            this.page = 0;
            if (c && c !== 'all') void this.load();
        },
        toggleGroup(continent: string): void {
            const i = this.collapsed.indexOf(continent);
            if (i >= 0) this.collapsed.splice(i, 1); else this.collapsed.push(continent);
        },
    },
});

export type RegionsStore = ReturnType<typeof useRegionsStore>;
