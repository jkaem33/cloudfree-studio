import { defineConfig } from 'vitest/config'

// Unit-Tests für reine Logik (Stream-Parser, Chat-Zustand, Markdown-Blöcke). Kein Browser nötig.
export default defineConfig({
  test: {
    environment: 'node',
    include: ['src/**/*.test.{ts,tsx}'],
  },
})
