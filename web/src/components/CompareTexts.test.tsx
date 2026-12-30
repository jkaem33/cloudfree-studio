// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import { setDraft } from '../lib/drafts'
import { CompareTexts } from './CompareTexts'
import { ToastProvider } from './ui'

const work = vi.hoisted(() => ({ times: 0 }))
vi.mock('../lib/diff', async original => {
  const real = await original<typeof import('../lib/diff')>()
  return { ...real, diffLines: (before: string, after: string) => { work.times++; return real.diffLines(before, after) } }
})
;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

afterEach(() => { setDraft('work.before', ''); setDraft('work.after', '') })

it('compares two texts once, not again whenever the workspace is drawn', async () => {
  setDraft('work.before', 'a\nb')
  setDraft('work.after', 'a\nc')
  const host = document.createElement('div')
  const root = createRoot(host)
  const draw = (busy: boolean) => act(async () => root.render(<ToastProvider>
    <CompareTexts source="" busy={busy} blocked={null} read={async () => ''} fail={() => {}} explain={() => {}} />
  </ToastProvider>))
  await draw(false)
  const times = work.times
  expect(times).toBeGreaterThan(0)
  for (const busy of [true, false, true, false]) await draw(busy)
  expect(work.times).toBe(times)
  act(() => root.unmount())
})
