// @vitest-environment jsdom
import { act, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { flushSync } from 'react-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { StudioImage } from './api/types'

/* "Use prompt" of a picture, from the viewer that was opened from the gallery. Everything around it is a stand-in. */

const picture = (patch: Partial<StudioImage>) => ({ id: 'one', sheet: 'B-0001', prompt: 'a red bridge', preset: 'entwurf', width: 1216, height: 896, seed: 7,
  created_at: '2026-12-16T12:00:00Z', ...patch }) as StudioImage
const seen = vi.hoisted(() => ({ image: {} as object, setDraft: vi.fn(), focus: vi.fn(), toast: vi.fn(), render: () => {} }))
const nothing = vi.hoisted(() => () => null)

vi.mock('./state/studio', async original => {
  const real = await original<typeof import('./state/studio')>()
  return { ...real, StudioProvider: ({ children }: { children: React.ReactNode }) => children, useStudio: () => ({
    view: { filter: 'alle', q: '' }, draft: { prompt: 'mine' }, jobs: [], gallery: { images: [seen.image], loaded: true }, imageById: new Map(), missingImages: new Set(),
    subscribeJobTransitions: () => () => {}, ensureImage: () => {}, setDraft: seen.setDraft, requestPromptFocus: seen.focus,
  }) }
})
vi.mock('./state/chats', async original => ({ ...await original<object>(), useChats: () => {
  // As in Studio: a new object with every render
  const [, set] = useState(0)
  seen.render = () => flushSync(() => set(n => n + 1))
  return { chats: [], activeId: null, selectChat: () => {}, newChat: () => {} }
} }))
vi.mock('./components/ui', async original => ({ ...await original<object>(), useToast: () => seen.toast }))
vi.mock('./components/ImageMode', () => ({ ImageMode: ({ onOpenImage }: { onOpenImage: (img: object) => void }) => <button onClick={() => onOpenImage(seen.image)}>tile</button> }))
vi.mock('./components/Viewer', () => ({ Viewer: ({ onUsePrompt }: { onUsePrompt: (img: object) => void }) => <button onClick={() => onUsePrompt(seen.image)}>use prompt</button> }))
vi.mock('./components/BigIdeas', async original => ({ ...await original<object>(), StoryboardPage: nothing, useStoryboards: () => ({}) }))
vi.mock('./components/Sidebar', () => ({ Sidebar: nothing }))
vi.mock('./components/ChatView', () => ({ ChatView: nothing }))
vi.mock('./components/Settings', () => ({ SettingsPage: nothing }))
vi.mock('./components/NightShift', () => ({ NachtschichtPage: nothing }))
vi.mock('./components/Models', () => ({ ModelsPage: nothing }))
vi.mock('./components/Onboarding', () => ({ Onboarding: nothing }))
vi.mock('./components/PersistNotice', () => ({ PersistNotice: nothing }))
vi.mock('./components/Operations', () => ({ AkkuDialog: nothing }))
import App from './App'

let host: HTMLElement, root: Root
const press = (text: string) => act(async () => {
  [...host.querySelectorAll('button')].find(b => b.textContent === text)!.click()
  await new Promise(ok => setTimeout(ok, 40))
})
async function open(patch: Partial<StudioImage> = {}) {
  seen.image = picture(patch)
  window.history.replaceState(null, '', '/bild')
  await act(async () => root.render(<App />))
  await press('tile')
  expect(host.textContent).toContain('use prompt')
}
beforeEach(() => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener: () => {}, removeEventListener: () => {} }))
  for (const f of [seen.setDraft, seen.focus, seen.toast]) f.mockReset()
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

it('closes the viewer although the page renders while the browser steps back', async () => {
  await open()
  // The new draft renders the page before the browser has stepped back, the focus in the middle of its event
  seen.setDraft.mockImplementation(() => queueMicrotask(() => act(() => seen.render())))
  seen.focus.mockImplementation(() => seen.render())
  await press('use prompt')
  expect(seen.setDraft).toHaveBeenCalledWith({ prompt: 'a red bridge', negative: '', width: 1216, height: 896, seed: '7' })
  expect(seen.focus).toHaveBeenCalledOnce()
  expect(window.location.pathname).toBe('/bild')
  expect(host.textContent).not.toContain('use prompt')
})

it.each([undefined, 7])('leaves the written prompt alone when the picture has none (seed %s)', async seed => {
  await open({ prompt: '', seed, art: 'werkzeug' })
  await press('use prompt')
  expect(seen.setDraft).not.toHaveBeenCalled()
  expect(seen.toast).toHaveBeenCalledWith('This picture has no prompt.')
  expect(host.textContent).toContain('use prompt')
})
