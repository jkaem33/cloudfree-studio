// @vitest-environment jsdom
import { act } from 'react'
import { expect, it, vi } from 'vitest'

vi.mock('./App', () => ({ default: () => null }))

it('tells the Mac app the theme once the saved values are there', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener: () => {} }))
  document.body.innerHTML = '<div id="root"></div>'
  // main.tsx starts the page after hydrate() has brought this from the server
  localStorage.setItem('studio.theme', 'dark')
  const told: (string | null)[] = []
  window.addEventListener('studio:theme', () => told.push(localStorage.getItem('studio.theme')))
  const { start } = await import('./Root')
  act(() => start())
  expect(told).toEqual(['dark'])
  expect(document.documentElement.dataset.theme).toBe('dark')
  vi.unstubAllGlobals()
})
