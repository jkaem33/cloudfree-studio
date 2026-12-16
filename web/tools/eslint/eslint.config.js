// ESLint für Studio-Web. Aufruf aus web/: `npm run lint` (einmalig vorher `npm run lint:setup`).
// Mit --config gilt das Arbeitsverzeichnis (web/) als Basis, daher die Pfade src/… unten.
// Liegt in einem eigenen Ordner mit eigenem TypeScript 6, weil typescript-eslint
// TypeScript 7 (das Projekt baut damit) noch nicht lesen kann.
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
      // Die klassischen Hook-Regeln. Die React-Compiler-Regeln (refs, purity …) bleiben aus:
      // Studio nutzt bewusst Refs als Spiegel des States (streamRef.current = stream).
      'react-hooks/rules-of-hooks': 'error',
      'react-hooks/exhaustive-deps': 'warn',
      '@typescript-eslint/no-unused-vars': ['error', { argsIgnorePattern: '^_', varsIgnorePattern: '^_', caughtErrors: 'none' }],
      // leere catch-Blöcke mit Kommentar sind hier Absicht (localStorage, Zwischenablage)
      'no-empty': ['error', { allowEmptyCatch: true }],
    },
  },
  {
    files: ['src/**/*.test.{ts,tsx}'],
    languageOptions: { globals: { ...globals.browser, ...globals.node } },
  },
)
