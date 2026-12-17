import { defineConfig } from 'vitest/config'

// Unit tests for pure logic (stream parser, chat state, Markdown blocks). No browser needed.
export default defineConfig({
  test: {
    environment: 'node',
    include: ['src/**/*.test.{ts,tsx}'],
  },
})
