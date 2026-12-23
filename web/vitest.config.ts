import { defineConfig } from 'vitest/config'

// Unit tests for pure logic (stream parser, chat state, Markdown blocks). No browser needed.
export default defineConfig({
  test: {
    // brand.test.tsx reads the colour tokens, look.test.tsx the two shared style sheets; Vitest hands out
    // every other style sheet as an empty text
    css: { include: [/styles\/(tokens|app|controls)\.css/] },
    environment: 'node',
    include: ['src/**/*.test.{ts,tsx}'],
  },
})
