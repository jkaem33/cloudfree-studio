// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import type { Status } from '../api/types'
import { SkillsPanel } from './Skills'
import { ToastProvider } from './ui'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let status: Status | null = null
vi.mock('../state/studio', async (original) => ({ ...(await original<object>()), useStatus: () => status }))
afterEach(() => vi.unstubAllGlobals())

it.each([['enterprise', true], ['high', false]])('in the profile %s, skills as files are offered: %s', async (profile, offered) => {
  status = { protection: { mode: 'enterprise', profile } } as unknown as Status
  vi.stubGlobal('fetch', async (url: string) =>
    Response.json(String(url).endsWith('/usage') ? { tokens: 0, skills: {} } : { skills: [{ id: 'a', name: 'Letters', when: 'For letters.', text: 'Do it.', enabled: true }] }))
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  await act(async () => {
    root.render(<ToastProvider><SkillsPanel onDirty={() => {}} /></ToastProvider>)
    await new Promise((r) => setTimeout(r, 30))
  })
  const names = [...host.querySelectorAll('button')].map((b) => b.getAttribute('aria-label') ?? b.textContent)
  expect(names).toContain('New skill')
  expect(names.some((n) => /file/i.test(n ?? ''))).toBe(offered)
  expect(!!host.querySelector('input[type="file"]')).toBe(offered)
  act(() => root.unmount())
  host.remove()
})
