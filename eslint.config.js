import js from '@eslint/js';
import vue from 'eslint-plugin-vue';
import prettierConfig from 'eslint-config-prettier';
import globals from 'globals';
import tseslint from 'typescript-eslint';
import vueParser from 'vue-eslint-parser';
import windowGlobalsAllow from './eslint/window-globals.allow.js';

// Third-party libraries loaded via <script> tags in the Flask/HTML templates.
const vendorGlobals = {
  L: 'readonly',
  THREE: 'readonly',
  JSZip: 'readonly',
  turf: 'readonly',
  Chart: 'readonly',
};

// F-GLOBALS: the client wires modules with imports, not `window.X =`. Names in the allowlist
// are the baseline still to be removed; any other write to window/globalThis is an error.
const WIN = '/^(window|globalThis)$/';
const allowedNames = `/^(${windowGlobalsAllow.map((n) => n.replace(/\$/g, '\\$')).join('|')})$/`;
const windowWriteMessage =
  'Do not assign on window/globalThis: import the function or use appState. ' +
  'Test hooks go in modules/core/test-hooks.js (eslint/window-globals.allow.js is the baseline).';
const windowWriteSelectors = [
  // window.X = / window.X ||= / globalThis.X ??= ; also window['X'] = (literal key)
  `AssignmentExpression[left.type='MemberExpression'][left.object.name=${WIN}][left.computed=false]:not([left.property.name=${allowedNames}])`,
  `AssignmentExpression[left.type='MemberExpression'][left.object.name=${WIN}][left.computed=true][left.property.type='Literal']:not([left.property.value=${allowedNames}])`,
  `AssignmentExpression[left.type='MemberExpression'][left.object.name=${WIN}][left.computed=true][left.property.type!='Literal']`,
  // (window as any).X = ...
  `AssignmentExpression[left.type='MemberExpression'][left.object.type='TSAsExpression'][left.object.expression.name=${WIN}][left.computed=false]:not([left.property.name=${allowedNames}])`,
  `AssignmentExpression[left.type='MemberExpression'][left.object.type='TSAsExpression'][left.object.expression.name=${WIN}][left.computed=true]`,
  // Object.assign(window, {...})
  `CallExpression[callee.object.name='Object'][callee.property.name='assign'][arguments.0.name=${WIN}]`,
].map((selector) => ({ selector, message: windowWriteMessage }));

export default [
  {
    ignores: [
      'node_modules/**',
      '**/node_modules/**',
      'dist/**',
      'build/**',
      '.git/**',
      '**/*.min.js',
      'vendor/**',
      '**/vendor/**',
      'app/client/static/dist/**',
      '.venv/**',
      'htmlcov/**',
      'docs_site/**',
      'sphinx_site/**',
      'output/**',
      'cache/**',
      'runs/**',
    ],
  },
  js.configs.recommended,
  ...vue.configs['flat/essential'],
  {
    languageOptions: {
      ecmaVersion: 'latest',
      sourceType: 'module',
      globals: {
        ...globals.browser,
        ...vendorGlobals,
      },
    },
  },
  {
    files: ['**/*.vue'],
    languageOptions: {
      parser: vueParser,
      parserOptions: {
        parser: tseslint.parser,
        ecmaVersion: 'latest',
        sourceType: 'module',
        extraFileExtensions: ['.vue'],
      },
    },
  },
  {
    files: ['**/*.ts'],
    languageOptions: { parser: tseslint.parser },
  },
  {
    files: ['**/workers/**/*.js'],
    languageOptions: { globals: { ...globals.worker } },
  },
  {
    files: ['tests/**/*.{js,ts}', '*.config.js', 'scripts/**/*.js'],
    languageOptions: { globals: { ...globals.node } },
  },
  {
    files: ['**/*.{js,ts,vue}'],
    rules: {
      'vue/multi-word-component-names': 'warn',
      'no-unused-vars': ['error', { argsIgnorePattern: '^_', caughtErrors: 'none' }],
      'no-console': process.env.NODE_ENV === 'production' ? 'warn' : 'off',
    },
  },
  {
    // Type-only identifiers (interfaces, type params) confuse the core rules.
    files: ['**/*.{ts,vue}'],
    plugins: { '@typescript-eslint': tseslint.plugin },
    rules: {
      'no-undef': 'off',
      'no-unused-vars': 'off',
      '@typescript-eslint/no-unused-vars': [
        'error',
        { argsIgnorePattern: '^_', caughtErrors: 'none' },
      ],
    },
  },
  {
    files: ['app/client/**/*.{js,ts,vue}'],
    ignores: ['**/vendor/**'],
    rules: { 'no-restricted-syntax': ['error', ...windowWriteSelectors] },
  },
  {
    // The one module allowed to assign test-facing names (F-GLOBALS step 3).
    files: ['app/client/static/js/modules/core/test-hooks.js'],
    rules: { 'no-restricted-syntax': 'off' },
  },
  // Must be last: turns off stylistic rules that conflict with Prettier.
  { rules: prettierConfig.rules },
];
