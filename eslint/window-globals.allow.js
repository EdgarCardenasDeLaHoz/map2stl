// The only files that may assign on window / globalThis (F-GLOBALS step 14), and what each may
// assign. Everything else wires modules with imports (or appState, or modules/core/vue-bridge.js).
// Used by eslint.config.js (the no-restricted-syntax guard) and scripts/check-window-reads.mjs.
// A new entry needs a reason: tests and the console are reasons; "it was easier" is not.
const JS = 'app/client/static/js/';

export default [
    {
        file: `${JS}modules/core/test-hooks.js`,
        names: '*',
        why: 'The one module for test-facing names: Playwright (tests/e2e), the screenshot scripts '
            + 'and the console. One comment per name says which test uses it.',
    },
    {
        file: `${JS}reports.js`,
        names: ['reportsPage'],
        why: 'A classic <script> (templates/reports.html) with no import graph; tests/js/reportsTiers.test.js reads it.',
    },
    {
        file: `${JS}modules/core/state.js`,
        names: ['appState'],
        why: 'The app-state proxy. e2e (36 reads), the console and every module that reads window.appState need the one instance.',
    },
    {
        file: `${JS}vue/main-vue.ts`,
        names: ['appState'],
        why: 'Replaces the proxy with the Pinia-backed bridge (same keys, same on/off/emit); the same one instance as above.',
    },
    {
        file: `${JS}modules/core/usage-log.js`,
        names: ['usageLog', 'fetch'],
        why: 'F-USAGE: window.usageLog.pause()/resume() is a console feature, and the log wraps window.fetch to record API calls.',
    },
];
