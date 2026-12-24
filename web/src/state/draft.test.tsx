// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import { StudioProvider, useStudio } from './studio'

function Seed() {
  const { draft } = useStudio()
  return <>{draft.prompt}|{draft.seed}</>
}
it.each([['undefined', ''], ['null', ''], ['42', '42'], [42, '']])('opens a stored draft with the seed %j', async (seed, shown) => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  localStorage.setItem('studio.draft.v2', JSON.stringify({ prompt: 'a bridge', seed }))
  const host = document.createElement('div'), root = createRoot(host)
  await act(async () => root.render(<StudioProvider enabled={false}><Seed /></StudioProvider>))
  expect(host.textContent).toBe('a bridge|' + shown)
  act(() => root.unmount())
  localStorage.clear()
  vi.unstubAllGlobals()
})
