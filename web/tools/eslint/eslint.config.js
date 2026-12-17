// ESLint for the Studio web UI. Run from web/: `npm run lint` (once before: `npm run lint:setup`).
// With --config the working directory (web/) is the base, hence the src/… paths below.
// Lives in its own folder with its own TypeScript 6, because typescript-eslint
// cannot read TypeScript 7 yet (the project builds with it).
import js from '@eslint/js'
import globals from 'globals'
import reactHooks from 'eslint-plugin-react-hooks'
import tseslint from 'typescript-eslint'

export default tseslint.config(
  { ignores: ['**/node_modules/**', '**/dist/**', 'tools/**'] },
  {
    files: ['src/**/*.{ts,tsx}'],
    extends: [js.configs.recommended, ...tseslint.configs.recommended],
    languageOptions: {
      ecmaVersion: 2022,
      globals: globals.browser,
    },
    plugins: {
      'react-hooks': reactHooks,
    },
    rules: {
      // The classic hook rules. The React Compiler rules (refs, purity …) stay off:
      // Studio deliberately uses refs as mirrors of state (streamRef.current = stream).
      'react-hooks/rules-of-hooks': 'error',
      'react-hooks/exhaustive-deps': 'warn',
      '@typescript-eslint/no-unused-vars': ['error', { argsIgnorePattern: '^_', varsIgnorePattern: '^_', caughtErrors: 'none' }],
      // empty catch blocks with a comment are intentional here (localStorage, clipboard)
      'no-empty': ['error', { allowEmptyCatch: true }],
    },
  },
  {
    files: ['src/**/*.test.{ts,tsx}'],
    languageOptions: { globals: { ...globals.browser, ...globals.node } },
  },
)
