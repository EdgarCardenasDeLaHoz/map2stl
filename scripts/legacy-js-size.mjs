// Prints the size of the legacy ES-module client (app/client/static/js/modules/) per folder, and
// the Vue side for comparison (F-VUEMIGRATE). Usage: node scripts/legacy-js-size.mjs
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';

const ROOT = 'app/client/static/js';

function walk(dir, out = []) {
    for (const name of readdirSync(dir)) {
        const p = join(dir, name);
        if (statSync(p).isDirectory()) walk(p, out);
        else if (/\.(js|ts|vue)$/.test(name)) out.push(p);
    }
    return out;
}
const lines = (p) => readFileSync(p, 'utf8').split('\n').length;

const rows = {};
for (const p of walk(join(ROOT, 'modules'))) {
    const rel = relative(join(ROOT, 'modules'), p).replace(/\\/g, '/');
    const folder = rel.includes('/') ? rel.split('/')[0] : '(root)';
    (rows[folder] ??= { files: 0, lines: 0 });
    rows[folder].files += 1;
    rows[folder].lines += lines(p);
}
let total = 0;
console.log('modules/ folder'.padEnd(18), 'files'.padStart(6), 'lines'.padStart(8));
for (const [k, v] of Object.entries(rows).sort((a, b) => b[1].lines - a[1].lines)) {
    console.log(k.padEnd(18), String(v.files).padStart(6), String(v.lines).padStart(8));
    total += v.lines;
}
console.log('legacy total'.padEnd(18), ''.padStart(6), String(total).padStart(8));
const vue = walk(join(ROOT, 'vue')).reduce((n, p) => n + lines(p), 0);
console.log('vue/ total'.padEnd(18), ''.padStart(6), String(vue).padStart(8));
