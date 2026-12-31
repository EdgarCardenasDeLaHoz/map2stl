// What the client still puts on window (F-GLOBALS step 14). Modules wire each other with imports;
// the names below are the app-state proxy and the test hooks (modules/core/test-hooks.js).

interface Window {
    // The reactive app state (modules/core/state.js; main-vue.ts replaces it with the Pinia bridge)
    appState?: Record<string, unknown> & {
        on?: (key: string, cb: (val: unknown) => void) => void;
    };

    // Test hooks (modules/core/test-hooks.js); tests/e2e and the screenshot scripts call them
    getCoordinatesData?: () => unknown[];
    selectCoordinate?: (index: number) => unknown;
    setUiTools?: (on: boolean, page?: 'edit' | 'extrude') => void;
    haversineDiagKm?: (north: number, south: number, east: number, west: number) => number;
    CITY_MAX_DIAG_KM?: number;
    __stackedUpdateCount?: number;
}
