// Fails when app/client reads `window.<name>` (also globalThis, `(window as any)`, and aliases such
// as `const w = window` / `const w = () => window as any`) for a name nothing assigns on window.
// Since F-GLOBALS the client wires modules with imports; a leftover `window.X` read of a
// function that became an export is silently `undefined`, so this guard catches it.
// Assigned names = eslint/window-globals.allow.js + the names modules/core/test-hooks.js assigns
// + browser builtins and vendor globals. Run: node scripts/check-window-reads.mjs
import { readdirSync, readFileSync } from 'node:fs';
import { join, relative, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import globals from 'globals';
import allow from '../eslint/window-globals.allow.js';

const root = fileURLToPath(new URL('..', import.meta.url));
const jsRoot = join(root, 'app/client/static/js');
const SKIP = new Set(['vendor', 'dist', 'node_modules']);
const VENDOR = ['L', 'THREE', 'JSZip', 'turf', 'Chart'];
// Not browser builtins, but legitimate window reads: debug flags set from the console.
const EXTRA = ['scheduler', 'DEBUG_PROJ_TIMING', '__map2stlBridgeReady'];

function* walk(dir) {
  for (const e of readdirSync(dir, { withFileTypes: true })) {
    if (SKIP.has(e.name)) continue;
    const p = join(dir, e.name);
    if (e.isDirectory()) yield* walk(p);
    else if (/\.(js|ts|vue)$/.test(e.name) && !e.name.endsWith('.d.ts')) yield p;
  }
}

const hooks = readFileSync(join(jsRoot, 'modules/core/test-hooks.js'), 'utf8');
const assigned = new Set([
  ...allow, ...VENDOR, ...EXTRA, ...Object.keys(globals.browser),
  ...[...hooks.matchAll(/^window\.([\w$]+)\s*=/gm)].map((m) => m[1]),
]);

function receivers(text) {
  const aliases = [...text.matchAll(/\b(?:const|let|var)\s+(\w+)\s*=\s*(?:\(window as any\)|window as any|window|globalThis)\s*(?:;|\n|$)/g)].map((m) => m[1]);
  const fnAliases = [...text.matchAll(/\b(?:const|let|var)\s+(\w+)\s*=\s*\(\s*\)\s*(?::\s*\w+\s*)?=>\s*(?:\(window as any\)|window as any|window)\s*(?:;|\n|$)/g)].map((m) => m[1]);
  return ['window', 'globalThis', '\\(window as any\\)', '\\(globalThis as any\\)', ...aliases.map((a) => `\\b${a}`), ...fnAliases.map((a) => `\\b${a}\\(\\)`)];
}

// Pass 1: every name any file writes through window (or an alias), or defines with defineProperty.
const files = [...walk(jsRoot)];
for (const file of files) {
  const text = readFileSync(file, 'utf8');
  const recv = receivers(text);
  const w = new RegExp(`(?<![\\w$.])(?:${recv.join('|')})\\??\\.([A-Za-z_$][\\w$]*)\\s*(?:\\|\\||\\?\\?)?=(?!=)`, 'g');
  for (const m of text.matchAll(w)) assigned.add(m[1]);
  for (const m of text.matchAll(/Object\.defineProperty\(\s*window\s*,\s*'([\w$]+)'/g)) assigned.add(m[1]);
}

const bad = [];
for (const file of files) {
  const text = readFileSync(file, 'utf8');
  const recv = receivers(text);
  const re = new RegExp(`(?<![\\w$.])(?:${recv.join('|')})\\??\\.([A-Za-z_$][\\w$]*)(?![\\w$])(\\s*(?:\\|\\||\\?\\?)?=(?!=))?`, 'g');
  const reB = new RegExp(`(?<![\\w$.])(?:${recv.join('|')})\\[\\s*['"]([A-Za-z_$][\\w$]*)['"]\\s*\\]`, 'g');
  text.split('\n').forEach((line, i) => {
    const t = line.trim();
    if (t.startsWith('//') || t.startsWith('*') || t.startsWith('/*')) return;
    for (const m of line.matchAll(re)) if (!m[2] && !assigned.has(m[1])) bad.push([file, i + 1, m[1]]);
    for (const m of line.matchAll(reB)) if (!assigned.has(m[1])) bad.push([file, i + 1, m[1]]);
  });
}
if (bad.length) {
  console.error('window reads of names nothing assigns on window (import them instead):');
  for (const [f, l, n] of bad) console.error(`  ${relative(root, f).split(sep).join('/')}:${l}  ${n}`);
  process.exit(1);
}
console.log('window reads OK');
