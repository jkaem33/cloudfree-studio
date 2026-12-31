// @vitest-environment jsdom
import { act, createRef } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import { DictateChip } from './Dictation'

const said = vi.hoisted(() => vi.fn())
vi.mock('./ui', async original => ({ ...await original<object>(), useToast: () => said }))
vi.mock('../state/studio', async original => ({ ...await original<object>(), useStudio: () => ({ status: {}, connection: 'online' }) }))
vi.mock('../lib/platform', async original => ({ ...await original<object>(), dictationMode: () => 'ready' }))
vi.mock('../lib/dictation', async original => ({ ...await original<object>(), recordingToWavs: async () => [new Blob(['wav'])] }))
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks() })

/** A recorder without a microphone; `tracks` are what the browser would show as "in use". */
function microphone() {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const track = { stop: vi.fn() }
  const getUserMedia = vi.fn(async () => ({ getTracks: () => [track] }))
  Object.defineProperty(navigator, 'mediaDevices', { value: { getUserMedia }, configurable: true })
  const started = vi.fn()
  vi.stubGlobal('MediaRecorder', class {
    static isTypeSupported = () => true
    state = 'recording'; mimeType = 'audio/webm'
    ondataavailable?: (event: unknown) => void
    onstop?: () => void
    start() { started() }
    stop() { this.state = 'inactive'; this.ondataavailable?.({ data: new Blob(['sound']) }); this.onstop?.() }
  })
  return { getUserMedia, track, started }
}
const wait = (ms: number) => act(async () => { await new Promise(ok => setTimeout(ok, ms)) })

it('keeps a recording that could not be transcribed and sends it again', async () => {
  const { getUserMedia } = microphone()
  const dictate = vi.spyOn(api, 'dictate').mockRejectedValueOnce(Error('Not enough memory')).mockResolvedValue({ text: 'Hello', leer: false } as never)
  // the chip hands over a change of the text: another chat may be on screen by the time it is written
  let text = ''
  const onInsert = (change: (now: string) => string) => { text = change(text) }
  const field = createRef<HTMLTextAreaElement>()
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  await act(async () => root.render(<><textarea ref={field} /><DictateChip inputRef={field} onInsert={onInsert} /></>))
  const press = (name: string) => act(async () => { host.querySelector<HTMLButtonElement>(`button[aria-label="${name}"]`)!.click(); await new Promise(ok => setTimeout(ok, 20)) })
  await press('Dictate')
  await press('Stop dictation and insert')
  expect(said).toHaveBeenCalledWith(expect.stringContaining('Not enough memory'), 'error')
  // meanwhile the field belongs to another text: the retry still writes where it was spoken
  const elsewhere = vi.fn()
  await act(async () => root.render(<><textarea ref={field} /><DictateChip inputRef={field} onInsert={elsewhere} /></>))
  await press('Try again with the recording')
  expect(elsewhere).not.toHaveBeenCalled()
  expect([getUserMedia.mock.calls.length, dictate.mock.calls.length]).toEqual([1, 2])
  expect(text).toContain('Hello')
  expect(host.querySelector('button[aria-label="Discard the recording"]')).toBeNull()
  act(() => root.unmount())
  host.remove()
})

it.each([
  ['its page is hidden', (page: HTMLElement) => { page.hidden = true }],
  ['a window lies over it', () => { document.body.append(Object.assign(document.createElement('dialog'), { open: true })) }],
])('closes the microphone when %s, and writes what was said', async (_, leave) => {
  const { track } = microphone()
  vi.spyOn(api, 'dictate').mockResolvedValue({ text: 'Hello', leer: false } as never)
  let text = 'Before.'
  const field = createRef<HTMLTextAreaElement>()
  const host = document.body.appendChild(document.createElement('div'))
  const root = createRoot(host)
  await act(async () => root.render(<main><DictateChip inputRef={field} onInsert={change => { text = change(text) }} /></main>))
  await act(async () => host.querySelector('button')!.click())
  await wait(300)
  expect(track.stop).not.toHaveBeenCalled()
  leave(host.querySelector('main')!)
  await wait(350)
  expect(track.stop).toHaveBeenCalled()
  expect(text).toBe('Before. Hello')
  act(() => root.unmount())
  host.remove()
  document.querySelector('dialog')?.remove()
})

it('does not start a recording when the page was left while the browser asked for the microphone', async () => {
  const { track, started, getUserMedia } = microphone()
  let allow = () => {}
  getUserMedia.mockImplementation(() => new Promise(ok => { allow = () => ok({ getTracks: () => [track] }) }))
  const field = createRef<HTMLTextAreaElement>()
  const host = document.body.appendChild(document.createElement('div'))
  const root = createRoot(host)
  await act(async () => root.render(<main><DictateChip inputRef={field} onInsert={() => {}} /></main>))
  await act(async () => host.querySelector('button')!.click())
  host.querySelector('main')!.hidden = true
  await act(async () => allow())
  expect([started.mock.calls.length, track.stop.mock.calls.length]).toEqual([0, 1])
  act(() => root.unmount())
  host.remove()
})

it('does not start a recording when a tool began to work with the field while the browser asked for the microphone', async () => {
  const { track, started, getUserMedia } = microphone()
  let allow = () => {}
  getUserMedia.mockImplementation(() => new Promise(ok => { allow = () => ok({ getTracks: () => [track] }) }))
  const { host, press, end } = await chip()
  await press('Dictate')
  host.querySelector('textarea')!.disabled = true
  await act(async () => allow())
  expect([started.mock.calls.length, track.stop.mock.calls.length]).toEqual([0, 1])
  end()
})

it('waits with its words while the prompt helper writes into the field', async () => {
  microphone()
  vi.spyOn(api, 'dictate').mockResolvedValue({ text: 'a red kite', leer: false } as never)
  const { state, host, press, end } = await chip()
  const field = host.querySelector('textarea')!
  await press('Dictate')
  field.readOnly = true
  await press('Stop dictation and insert')
  await wait(150)
  expect(state.text).toBe('')
  state.text = 'Waves rolling on a beach with'
  field.readOnly = false
  await wait(150)
  expect(state.text).toBe('Waves rolling on a beach with a red kite')
  end()
})

/** A chip with its field; `press` clicks the button with this name. */
async function chip(onDone?: (text: string) => void) {
  const state = { text: '' }
  const field = createRef<HTMLTextAreaElement>()
  const host = document.body.appendChild(document.createElement('div'))
  const root = createRoot(host)
  await act(async () => root.render(<><textarea ref={field} /><DictateChip inputRef={field} onInsert={change => { state.text = change(state.text) }} onDone={onDone} /></>))
  const press = (name: string) => act(async () => { host.querySelector<HTMLButtonElement>(`button[aria-label="${name}"]`)!.click(); await new Promise(ok => setTimeout(ok, 20)) })
  return { state, host, press, end: () => { act(() => root.unmount()); host.remove() } }
}

it('writes a long recording in parts, keeps what was understood and tries the rest again', async () => {
  microphone()
  let now = 0
  vi.spyOn(performance, 'now').mockImplementation(() => now)
  const dictate = vi.spyOn(api, 'dictate')
    .mockResolvedValueOnce({ text: 'First part.', leer: false, sekunden: 110, dauer: 55 } as never)
    .mockRejectedValueOnce(Error('Not enough memory')) // while still speaking: tried again at the end
    .mockRejectedValueOnce(Error('Not enough memory'))
    .mockResolvedValue({ text: 'Second part.', leer: false } as never)
  const done = vi.fn()
  const { state, host, press, end } = await chip(done)
  await press('Dictate')
  now = 111_000
  await wait(200)
  expect(dictate).toHaveBeenCalledTimes(1)
  now = 222_000
  await wait(200)
  await press('Stop dictation and insert')
  expect(state.text).toBe('First part.')
  expect(said).toHaveBeenCalledWith(expect.stringContaining('The beginning is in the text'), 'error')
  expect(done).not.toHaveBeenCalled()
  await press('Try again with the recording')
  expect(state.text).toBe('First part. Second part. Second part.')
  expect(host.querySelector('button[aria-label="Try again with the recording"]')).toBeNull()
  end()
})

it('tells the parent when a dictation is complete, and nothing after a discard', async () => {
  microphone()
  const dictate = vi.spyOn(api, 'dictate').mockResolvedValue({ text: 'One two three', leer: false } as never)
  const done = vi.fn()
  const { state, host, press, end } = await chip(done)
  await press('Dictate')
  await act(async () => { window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' })) })
  expect(dictate).not.toHaveBeenCalled()
  expect(host.querySelector('button[aria-label="Dictate"]')).not.toBeNull()
  await press('Dictate')
  await press('Stop dictation and insert')
  expect(state.text).toBe('One two three')
  expect(done).toHaveBeenCalledExactlyOnceWith('One two three')
  end()
})
