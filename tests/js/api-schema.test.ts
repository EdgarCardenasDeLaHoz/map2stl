/**
 * api-schema.test.ts - the generated API types match the OpenAPI snapshot (F-APICONTRACT 6).
 * `npm run gen:api` rewrites app/client/static/js/vue/api/schema.d.ts from tests/fixtures/openapi.json
 * (which `python scripts/dump_openapi.py` rewrites from the server); this test regenerates in memory
 * and fails when the committed file differs.
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import openapiTS, { astToString, COMMENT_HEADER } from 'openapi-typescript';
import { describe, expect, it } from 'vitest';

const ROOT = resolve(__dirname, '../..');

describe('generated API types', () => {
    it('schema.d.ts is what gen:api would write', async () => {
        const spec = JSON.parse(readFileSync(resolve(ROOT, 'tests/fixtures/openapi.json'), 'utf8'));
        const fresh = COMMENT_HEADER + astToString(await openapiTS(spec));
        const committed = readFileSync(resolve(ROOT, 'app/client/static/js/vue/api/schema.d.ts'), 'utf8');
        expect(committed, 'stale: run `npm run gen:api`').toBe(fresh);
    });
});
