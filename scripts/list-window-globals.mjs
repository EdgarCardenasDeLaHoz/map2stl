// Lists the `window.X =` / `globalThis.X =` / `window['X'] =` / `(window as any).X =` writes under
// app/client/static/js (vendor and dist excluded), per file, and whether the file may make them
// (eslint/window-globals.allow.js). Exits 1 when a write is not allowed. The no-restricted-syntax
// guard in eslint.config.js and scripts/check-window-reads.mjs (which also sees writes through
// an alias such as `const w = window`) are what `npm run lint` runs; this is the report.
//   node scripts/list-window-globals.mjs
import { readdirSync, readFileSync } from 'node:fs';
import { join, relative, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import allow from '../eslint/window-globals.allow.js';

const root = fileURLToPath(new URL('..', import.meta.url));
const jsRoot = join(root, 'app/client/static/js');
const SKIP = new Set(['vendor', 'dist', 'node_modules']);

const DOT = /(?:\(\s*)?\b(?:window|globalThis)(?:\s+as\s+[\w<>[\], ]+\s*\))?\s*\.\s*([A-Za-z_$][\w$]*)\s*(?:\|\||\?\?|&&)?=(?!=)/g;
const BRACKET = /\b(?:window|globalThis)\s*\[\s*['"]([A-Za-z_$][\w$]*)['"]\s*\]\s*(?:\|\||\?\?|&&)?=(?!=)/g;

function* walk(dir) {
  for (const e of readdirSync(dir, { withFileTypes: true })) {
    if (SKIP.has(e.name)) continue;
    const p = join(dir, e.name);
    if (e.isDirectory()) yield* walk(p);
    else if (/\.(js|ts|vue)$/.test(e.name)) yield p;
  }
}

const allowed = new Map(allow.map((a) => [a.file, a.names]));
const rows = [];
let bad = 0;
for (const file of walk(jsRoot)) {
  const text = readFileSync(file, 'utf8');
  const rel = relative(root, file).split(sep).join('/');
  const names = new Set();
  for (const re of [DOT, BRACKET]) {
    re.lastIndex = 0;
    for (const m of text.matchAll(re)) names.add(m[1]);
  }
  if (!names.size) continue;
  const ok = allowed.get(rel);
  for (const n of names) {
    const fine = ok === '*' || (Array.isArray(ok) && ok.includes(n));
    if (!fine) bad += 1;
    rows.push([relative(jsRoot, file).split(sep).join('/'), n, fine ? 'allowed' : 'NOT ALLOWED']);
  }
}
for (const [f, n, s] of rows.sort()) console.log(f.padEnd(40), n.padEnd(28), s);
console.log(`${rows.length} (file, name) writes, ${bad} not allowed`);
if (bad) process.exit(1);
