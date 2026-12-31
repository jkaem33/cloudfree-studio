// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { anyUnsaved } from '../lib/unsaved'
vi.mock('../state/studio', async original => ({ ...await original<object>(), useStudio: () => ({ status: {}, jobs: [] }) }))
vi.mock('./LayerEditor', () => ({ LayerEditor: ({ onDirty, disabled }: { onDirty?: (dirty: boolean) => void; disabled?: boolean }) =>
  <><button disabled={disabled} onClick={() => onDirty?.(true)}>add layer</button><button onClick={() => onDirty?.(false)}>save layers</button></> }))
import { setDraft } from '../lib/drafts'
import { RenderModels } from './Creative'

let host: HTMLElement, root: Root, sent: number, media: string
const button = (text: string) => [...host.querySelectorAll('button')].filter(b => b.textContent?.includes(text)).at(-1)!
const press = (text: string) => act(async () => { button(text).click(); await new Promise(ok => setTimeout(ok, 30)) })
const show = (busy = false) => act(async () => root.render(<RenderModels shown busy={busy}
  perform={async task => { await task(new AbortController().signal) }} />))
const save = () => act(async () => {
  const link = host.querySelector<HTMLAnchorElement>('a[download]')!
  link.addEventListener('click', event => event.preventDefault())
  link.click()
})
const option = (name: string, kind: string) => ({ name, kind, file: name, license: 'License', sha256: name, label: name })
async function choose(name: string) {
  await act(async () => { window.dispatchEvent(new CustomEvent('studio:render', { detail: name })); await new Promise(ok => setTimeout(ok, 30)) })
  await act(async () => { [...host.querySelectorAll('label')].find(l => l.textContent?.includes('I accept'))!.querySelector('input')!.click() })
}
beforeEach(async () => {
  localStorage.clear()
  setDraft('work.prompt', 'a bridge')
  sent = 0
  media = 'image/png'
  let n = 0
  Object.assign(URL, { createObjectURL: () => 'blob:' + n++, revokeObjectURL: () => {} })
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  vi.stubGlobal('fetch', async (_: string, init?: RequestInit) => {
    if (init?.method !== 'POST') return Response.json([option('picture', 'image'), option('film', 'video')])
    sent++
    return new Response(JSON.stringify({ frames: 1, seconds: 1, size: 3, media }) + '\nabc')
  })
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
  await show()
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

it('asks before a new result replaces unsaved layers, also when the result itself is saved', async () => {
  const question = vi.spyOn(window, 'confirm').mockReturnValue(false)
  await choose('picture')
  await press('Create picture')
  expect(sent).toBe(1)
  await save()
  await press('add layer')
  await press('Create picture')
  expect([question.mock.calls.length, sent]).toEqual([1, 1])
  expect(question.mock.calls[0][0]).toContain('layers')
  question.mockReturnValue(true)
  await press('Create picture')
  expect([question.mock.calls.length, sent]).toEqual([2, 2])
  // The layers went with the old result: the new one asks for itself only
  await save()
  await press('Create picture')
  expect([question.mock.calls.length, sent]).toEqual([2, 3])
  await save()
  await press('add layer')
  await press('save layers')
  await press('Create picture')
  expect([question.mock.calls.length, sent]).toEqual([2, 4])
})

it('keeps the short fields of a style that is being imported, but not the consent', async () => {
  const label = (text: string) => [...host.querySelectorAll('label')].find(l => l.textContent!.includes(text))!.querySelector('input')!
  const fill = (text: string, value: string) => act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(label(text), value)
    label(text).dispatchEvent(new Event('input', { bubbles: true }))
  })
  await fill('Name without spaces', 'ink')
  await fill('SHA-256', 'ABC')
  act(() => root.unmount())
  root = createRoot(host)
  await show()
  expect([label('Name without spaces').value, label('SHA-256').value]).toEqual(['ink', 'abc'])
  expect(localStorage.getItem('studio.text.style.name')).toBe('ink')
  localStorage.clear()
})

it('says when a clip is ready', async () => {
  media = 'video/mp4'
  await choose('film')
  const said = () => [...host.querySelectorAll('[role=status]')].map(e => e.textContent).join('')
  expect(said()).toBe('')
  await press('Create clip')
  expect(said()).not.toBe('')
})

it('starts no layers on a result while the next one is on its way', async () => {
  await choose('picture')
  await press('Create picture')
  await show(true)
  expect(button('add layer').disabled).toBe(true)
})

it('keeps a clip under the words it was made from', async () => {
  media = 'video/mp4'
  await choose('film')
  await press('Create clip')
  setDraft('work.prompt', 'something else')
  const kept = vi.fn(async () => Response.json({ id: 'a', state: 'done', created_at: '2026-12-31T00:00:00Z' }))
  vi.stubGlobal('fetch', kept)
  await press('Keep in Videos')
  expect(kept.mock.calls[0]).toContain('/api/videos/file?title=a+bridge')
  expect(host.textContent).toContain('The film is in your videos now.')
})

it('counts a clip as saved only when the timeline has taken it', async () => {
  const offers: { onAdd?: () => void }[] = []
  const receive = (event: Event) => { offers.push((event as CustomEvent).detail) }
  window.addEventListener('studio:clip', receive)
  try {
    media = 'video/mp4'
    await choose('film')
    await press('Create clip')
    await press('Add to timeline')
    expect([offers.length, anyUnsaved()]).toEqual([1, true])
    act(() => offers[0].onAdd!())
    expect(anyUnsaved()).toBe(false)
  } finally { window.removeEventListener('studio:clip', receive) }
})
