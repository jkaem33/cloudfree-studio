// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Model } from '../api/models'
import type { Status } from '../api/types'
import { setLang } from '../i18n'
import { draftOf, setDraft } from '../lib/drafts'
import { openTool } from '../lib/workspaceTools'
import { ToastProvider } from './ui'
import { Workspace } from './Workspace'

/* Reading aloud and writing down in the workspace window, with a microphone and a server that are not there. */
;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
const studio = vi.hoisted(() => ({ status: {} as Partial<Status>, connection: 'online', records: true }))
vi.mock('../state/studio', async original => ({ ...await original<object>(), useStudio: () => studio }))
vi.mock('../lib/dictation', async original => ({ ...await original<object>(), canDictate: () => studio.records, recordingToWavs: async () => [new Blob(['wav'])] }))
const heard = vi.hoisted(() => vi.fn())
vi.mock('../lib/readFiles', async original => ({ ...await original<object>(), writeDown: heard }))

const model = (id: string, role: string, name = id) => ({
  id, name, variant: 'v', role, roles: [role], state: 'installed', verified: true, supported: true, backend: 'sherpa',
  retired: false, requires: [], license: { requires_acceptance: false, accepted: true, name: 'MIT' }, fit: { fit: 'good' },
  size_bytes: 1, recommended: false, active: false,
}) as unknown as Model
let slow: Promise<void> | undefined
let host: HTMLElement, root: Root, microphone: { stop: ReturnType<typeof vi.fn> }

beforeEach(async () => {
  setLang('en')
  localStorage.clear()
  setDraft('work.speech', 'Earlier text.')
  setDraft('work.transcript', '')
  heard.mockReset()
  slow = undefined
  studio.status = { diktat: { model: 'Whisper Small', state: 'unloaded', available: true } as never }
  const models = [model('alpha', 'chat'), model('piper-a', 'tts', 'Anna · English'), model('piper-b', 'tts', 'Bob · English'), model('whisper-tiny-onnx', 'asr', 'Whisper Tiny')]
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  vi.stubGlobal('fetch', async (path: string) => {
    if (path === '/api/models') return Response.json({ models, active: { chat: 'alpha' }, jobs: [] })
    if (path === '/api/agent') return Response.json({ runs: [], rounds_max: 6, steps_max: 60, kept: 20 })
    if (path === '/api/agent/states') return Response.json({ states: [] })
    if (path.includes('/tts')) await slow
    if (path.includes('/tts')) return new Response('RIFF', { headers: { 'Content-Type': 'audio/wav' } })
    if (path.includes('/diktat')) return Response.json({ text: 'Spoken text.', leer: false, sekunden: 5 })
    return Response.json([])
  })
  let n = 0
  Object.assign(URL, { createObjectURL: () => 'blob:' + ++n, revokeObjectURL: () => {} })
  Object.assign(HTMLMediaElement.prototype, { pause() {}, load() {} })
  Element.prototype.scrollIntoView = () => {}
  Element.prototype.scrollTo = () => {}
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () {
    if (!this.open) return
    this.open = false
    this.dispatchEvent(new Event('close'))
  }
  microphone = { stop: vi.fn() }
  Object.defineProperty(navigator, 'mediaDevices', { value: { getUserMedia: async () => ({ getTracks: () => [microphone] }) }, configurable: true })
  vi.stubGlobal('MediaRecorder', class {
    static isTypeSupported = () => true
    state = 'recording'; mimeType = 'audio/webm'
    ondataavailable?: (event: unknown) => void
    onstop?: () => void
    start() {}
    stop() { this.state = 'inactive'; this.ondataavailable?.({ data: new Blob(['sound']) }); this.onstop?.() }
  })
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
  await act(async () => root.render(<ToastProvider><Workspace /></ToastProvider>))
  await open()
  await act(async () => openTool('speak'))
  await wait(50)
})
afterEach(() => { act(() => root.unmount()); host.remove(); vi.unstubAllGlobals() })

const wait = (ms: number) => act(async () => { await new Promise(ok => setTimeout(ok, ms)) })
const open = () => act(async () => host.querySelector('button')!.click())
const dialog = () => document.querySelector<HTMLDialogElement>('dialog.workspace:not(.layer-editor)')!
const pane = (id: string) => document.querySelector<HTMLElement>(`[data-pane="${id}"]`)!
async function press(name: string, within = pane('speak')) {
  await act(async () => [...within.querySelectorAll('button')].find(b => (b.getAttribute('aria-label') || b.textContent)!.includes(name))!.click())
  await wait(30)
}

/** The microphone runs, and the caret stands at the end of the text. */
async function dictate() {
  const text = pane('speak').querySelector('textarea')!
  text.setSelectionRange(text.value.length, text.value.length)
  await press('Dictate')
}

it('writes down a dictation that was still running when the tool started, and closes the microphone', async () => {
  let done = () => {}
  slow = new Promise(ok => { done = ok })
  await dictate()
  await press('Read aloud')
  await wait(400)
  expect(draftOf('work.speech')).toBe('Earlier text. Spoken text.')
  expect(microphone.stop).toHaveBeenCalled()
  await act(async () => done())
})

it('writes down a dictation that was still running when the window was closed', async () => {
  await dictate()
  await act(async () => dialog().close())
  await wait(400)
  expect(draftOf('work.speech')).toBe('Earlier text. Spoken text.')
  expect(microphone.stop).toHaveBeenCalled()
})

it('keeps a recording quiet when the window is opened again, and says when it no longer fits', async () => {
  await press('Read aloud')
  const player = pane('speak').querySelector('audio')
  expect(player?.autoplay).toBe(true)
  await act(async () => dialog().close())
  await open()
  expect(pane('speak').querySelector('audio')).toBe(player)  // a new one would begin to play
  const other = 'Made from another text, voice or speed.'
  expect(pane('speak').textContent).not.toContain(other)
  const voice = pane('speak').querySelector('select')!
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value')!.set!.call(voice, 'piper-b')
    voice.dispatchEvent(new Event('change', { bubbles: true }))
  })
  expect(pane('speak').textContent).toContain(other)
})

it('where nothing can be recorded, talking says what helps in this browser or app', async () => {
  const agent = vi.spyOn(navigator, 'userAgent', 'get')
  try {
    await act(async () => openTool('talk'))
    expect(pane('talk').textContent).toContain('Start talking')
    studio.records = false
    const says = async () => { await act(async () => root.render(<ToastProvider key={Math.random()}><Workspace /></ToastProvider>)); await open(); await act(async () => openTool('talk')); await wait(30); return pane('talk').textContent }
    expect(await says()).toContain('This browser cannot record. Open Studio in a current version of')
    window.__cloudfreeApp = 'desktop'
    expect(await says()).toContain('This app cannot record here. Open Studio in the browser: menu “File”')
    delete window.__cloudfreeApp
    agent.mockReturnValue('Mozilla/5.0 (Macintosh) AppleWebKit/605.1.15 CloudfreeApp/1.0')
    expect(await says()).toContain('Privacy & Security › Microphone')
  } finally {
    studio.records = true
    delete window.__cloudfreeApp
    agent.mockRestore()
  }
})

it('names the recognition that Studio uses, and the recording each text is from', async () => {
  await act(async () => openTool('transcribe'))
  const place = pane('transcribe')
  expect([...place.querySelectorAll('option')].map(o => o.textContent)).toEqual(['Whisper Small', 'Whisper Tiny v'])
  heard.mockImplementation(async (file: File, { add }: { add: (text: string) => void }) => { add('one of ' + file.name); add('two') })
  const take = async (...files: File[]) => {
    const input = place.querySelector<HTMLInputElement>('input[type=file]')!
    Object.defineProperty(input, 'files', { value: files, configurable: true })
    await act(async () => { input.dispatchEvent(new Event('change', { bubbles: true })) })
    await wait(30)
  }
  const sound = (name: string) => new File(['x'], name, { type: 'audio/wav' })
  await take(sound('a.wav'))
  expect(draftOf('work.transcript')).toBe('one of a.wav\n\ntwo')
  setDraft('work.transcript', '')
  await take(sound('a.wav'), sound('b.wav'))
  expect(draftOf('work.transcript')).toBe('a.wav\n\none of a.wav\n\ntwo\n\nb.wav\n\none of b.wav\n\ntwo')
})

it('puts the same recording in place of what it wrote the last time, and leaves edited words alone', async () => {
  await act(async () => openTool('transcribe'))
  const input = pane('transcribe').querySelector<HTMLInputElement>('input[type=file]')!
  const take = async (...files: File[]) => {
    Object.defineProperty(input, 'files', { value: files, configurable: true })
    await act(async () => { input.dispatchEvent(new Event('change', { bubbles: true })) })
    await wait(30)
  }
  const first = new File(['x'], 'a.wav', { type: 'audio/wav', lastModified: 1 }), other = new File(['x'], 'b.wav', { type: 'audio/wav', lastModified: 1 })
  heard.mockImplementationOnce(async (_, { add }) => { add('Begin.'); throw Error('The model stopped.') })
  await take(first)
  expect(draftOf('work.transcript')).toBe('Begin.')
  heard.mockImplementation(async (file: File, { add }: { add: (text: string) => void }) => { add('Begin of ' + file.name); add('End.') })
  await take(other)
  await take(first)
  expect(draftOf('work.transcript')).toBe('Begin of a.wav\n\nEnd.\n\nBegin of b.wav\n\nEnd.')
  // stopped or failed in the middle: the complete text from before stays, and the next complete one takes the place of both
  heard.mockImplementationOnce(async (_, { add }) => { add('[0 s] Begin'); throw Error('The model stopped.') })
  await take(first)
  expect(draftOf('work.transcript')).toBe('Begin of a.wav\n\nEnd.\n\nBegin of b.wav\n\nEnd.\n\n[0 s] Begin')
  await take(first)
  expect(draftOf('work.transcript')).toBe('Begin of a.wav\n\nEnd.\n\nBegin of b.wav\n\nEnd.')
  setDraft('work.transcript', 'My own words')
  await take(first)
  expect(draftOf('work.transcript')).toBe('My own words\n\nBegin of a.wav\n\nEnd.')
  // a name over the words stays, also when only this one is written down again
  setDraft('work.transcript', '')
  await take(first, other)
  await take(other)
  expect(draftOf('work.transcript')).toBe('a.wav\n\nBegin of a.wav\n\nEnd.\n\nb.wav\n\nBegin of b.wav\n\nEnd.')
})
