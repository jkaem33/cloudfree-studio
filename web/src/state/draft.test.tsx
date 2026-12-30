// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import { StudioProvider, useStudio } from './studio'

function Seed() {
  const { draft } = useStudio()
  return <>{draft.prompt}|{draft.seed}</>
}
it('opens a stored draft of any kind, because the image page draws it at every start', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const All = () => <>{JSON.stringify(useStudio().draft)}</>
  for (const [stored, shown] of [
    [{ prompt: {}, width: '5', height: -1 }, { prompt: '', width: 1216, height: 896 }],
    [{ prompt: 'a bridge', width: 512, height: 768 }, { prompt: 'a bridge', width: 512, height: 768 }],
  ]) {
    localStorage.setItem('studio.draft.v2', JSON.stringify(stored))
    const host = document.createElement('div'), root = createRoot(host)
    await act(async () => root.render(<StudioProvider enabled={false}><All /></StudioProvider>))
    expect(JSON.parse(host.textContent!)).toMatchObject(shown)
    act(() => root.unmount())
  }
  localStorage.clear()
  vi.unstubAllGlobals()
})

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
