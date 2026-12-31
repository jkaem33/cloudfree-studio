// @vitest-environment jsdom
import { act, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { flushSync } from 'react-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { StudioImage } from './api/types'

/* "Use prompt" of a picture, from the viewer that was opened from the gallery. Everything around it is a stand-in. */

const picture = (patch: Partial<StudioImage>) => ({ id: 'one', sheet: 'B-0001', prompt: 'a red bridge', preset: 'entwurf', width: 1216, height: 896, seed: 7,
  created_at: '2026-12-16T12:00:00Z', ...patch }) as StudioImage
const seen = vi.hoisted(() => ({ image: {} as object, setDraft: vi.fn(), focus: vi.fn(), toast: vi.fn(), render: () => {}, draft: 'mine', forChat: [] as ((prompt: string) => void)[],
  view: { filter: 'alle', q: '' }, sidebar: {} as { onFilter: (f: string) => void; settingsOpen: boolean; modelsOpen: boolean } }))
const nothing = vi.hoisted(() => () => null)

vi.mock('./state/studio', async original => {
  const real = await original<typeof import('./state/studio')>()
  return { ...real, StudioProvider: ({ children }: { children: React.ReactNode }) => children, useStudio: () => ({
    view: seen.view, setView: (patch: object) => { seen.view = { ...seen.view, ...patch }; seen.render() }, draft: { prompt: seen.draft }, dismissHelperResult: () => {}, jobs: [], gallery: { images: [seen.image], loaded: true }, imageById: new Map(), missingImages: new Set(),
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
vi.mock('./components/Sidebar', () => ({ Sidebar: (props: typeof seen.sidebar) => { seen.sidebar = props; return null } }))
vi.mock('./components/ChatView', () => ({ ChatView: ({ onUsePrompt }: { onUsePrompt: (prompt: string) => void }) => { seen.forChat.push(onUsePrompt); return null } }))
vi.mock('./components/Settings', () => ({ SettingsPage: nothing }))
vi.mock('./components/NightShift', () => ({ NachtschichtPage: nothing }))
vi.mock('./components/Models', () => ({ ModelsPage: ({ active, from, onBack }: { active: boolean; from?: string; onBack: () => void }) => active && <button onClick={onBack}>{`back ${from}`}</button> }))
vi.mock('./components/Onboarding', () => ({ Onboarding: nothing }))
vi.mock('./components/PersistNotice', () => ({ PersistNotice: nothing }))
vi.mock('./components/Operations', () => ({ AkkuDialog: nothing }))
import { openModelsPage } from './state/models'
import { openSettings } from './components/ui'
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
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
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

it('lands at the images, not in the workspace, with the prompt of a picture that was opened from there', async () => {
  seen.image = picture({})
  window.history.replaceState(null, '', '/chat#workspace/compare')
  await act(async () => root.render(<App />))
  act(() => { window.dispatchEvent(new CustomEvent('studio:open-image', { detail: { id: 'one' } })) })
  expect(window.location.pathname + window.location.hash).toBe('/bild/one')
  await press('use prompt')
  expect(window.location.pathname + window.location.hash).toBe('/bild')
  expect(host.textContent).not.toContain('use prompt')
  expect(seen.focus).toHaveBeenCalledOnce()
})

it.each([undefined, 7])('leaves the written prompt alone when the picture has none (seed %s)', async seed => {
  await open({ prompt: '', seed, art: 'werkzeug' })
  await press('use prompt')
  expect(seen.setDraft).not.toHaveBeenCalled()
  expect(seen.toast).toHaveBeenCalledWith('This picture has no description.')
  expect(host.textContent).toContain('use prompt')
})

it('gives the chat the same function with every render, and it knows the draft of now', async () => {
  seen.forChat.length = 0
  window.history.replaceState(null, '', '/bild')
  await act(async () => root.render(<App />))
  act(() => seen.render())
  seen.draft = 'written since'
  act(() => seen.render())
  expect(seen.forChat.length).toBeGreaterThan(2)
  expect(new Set(seen.forChat).size).toBe(1)
  act(() => seen.forChat[0]('a green bridge'))
  expect(seen.setDraft).toHaveBeenLastCalledWith({ prompt: 'a green bridge' })
  seen.toast.mock.lastCall![2].onClick()
  expect(seen.setDraft).toHaveBeenLastCalledWith({ prompt: 'written since' })
  seen.draft = 'mine'
})

it('keeps Favorites and Trash in the address, for a reload and for Back', async () => {
  window.history.replaceState(null, '', '/bild')
  seen.view = { filter: 'alle', q: '' }
  await act(async () => root.render(<App />))
  const where = () => window.location.pathname + window.location.search
  await act(async () => seen.sidebar.onFilter('favoriten'))
  expect(where()).toBe('/bild?ansicht=favoriten')
  await act(async () => seen.sidebar.onFilter('papierkorb'))
  expect(where()).toBe('/bild?ansicht=papierkorb')
  const back = () => act(async () => { window.history.back(); await new Promise(ok => setTimeout(ok, 40)) })
  await back()
  expect([where(), seen.view.filter]).toEqual(['/bild?ansicht=favoriten', 'favoriten'])
  // a picture opened from there belongs to the same view, and closing it leads back to it
  await press('tile')
  expect(where()).toBe('/bild/one?ansicht=favoriten')
  await back()
  expect([where(), seen.view.filter]).toEqual(['/bild?ansicht=favoriten', 'favoriten'])
  await back()
  expect([where(), seen.view.filter]).toEqual(['/bild', 'alle'])
})

it('leads back from the models to where they were opened, and marks only them', async () => {
  window.history.replaceState(null, '', '/bild')
  await act(async () => root.render(<App />))
  await act(async () => openModelsPage())
  expect(window.location.pathname).toBe('/models')
  expect(seen.sidebar.modelsOpen).toBe(true)
  await press('back page')
  expect(window.location.pathname).toBe('/bild')
  expect(seen.sidebar.modelsOpen).toBe(false)
  await act(async () => openSettings())
  await act(async () => openModelsPage())
  await press('back settings')
  expect(window.location.pathname).toBe('/einstellungen')
})
