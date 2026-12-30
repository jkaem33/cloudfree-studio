// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { anyUnsaved } from '../lib/unsaved'
import { Timeline } from './Timeline'

let host: HTMLElement, root: ReturnType<typeof createRoot>, failed: string, length: number, decoded: number
const perform = async (work: (signal: AbortSignal) => Promise<void>) => {
  await work(new AbortController().signal).catch(err => { failed = err.message })
}
const later = () => act(async () => { await new Promise(ok => setTimeout(ok, 20)) })
const named = (text: string) => [...host.querySelectorAll('button')].find(b => b.textContent === text)!

beforeEach(async () => {
  failed = ''
  length = 2
  decoded = 0
  vi.stubGlobal('Audio', class {
    get duration() { return length }
    set src(_: string) { queueMicrotask(() => (this as { onloadedmetadata?: () => void }).onloadedmetadata?.()) }
    removeAttribute() {}
    load() {}
  })
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  vi.stubGlobal('OfflineAudioContext', class {
    decodeAudioData = async () => ({ duration: (decoded++, 2), length: 96000, numberOfChannels: 1, sampleRate: 48000, getChannelData: () => new Float32Array(96000) })
  })
  // jsdom has no canvas: the waveform is not looked at here
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(new Proxy({}, { get: () => () => {}, set: () => true }) as never)
  Object.assign(URL, { createObjectURL: () => 'blob:x', revokeObjectURL: () => {} })
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
  await act(async () => root.render(<Timeline busy={false} perform={perform} active cpu="" noCaptions="" />))
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})
const sound = () => new File(['x'], 'voice.wav', { type: 'audio/wav' })
const add = async (file: File) => { window.dispatchEvent(new CustomEvent('studio:clip', { detail: { file } })); await later() }

it('brings a removed clip back with the undo shortcut and warns before the window closes', async () => {
  await add(sound())
  expect(host.textContent).toContain('voice.wav')
  expect(anyUnsaved()).toBe(true)
  await act(async () => named('Remove').click())
  expect(host.textContent).not.toContain('voice.wav')
  await act(async () => { host.querySelector('.timeline')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'z', metaKey: true, bubbles: true })) })
  expect(host.textContent).toContain('voice.wav')
})

it('does not decode a sound file that is hours long', async () => {
  length = 3 * 3600
  await add(sound())
  expect(failed).toContain('10 minutes')
  expect(decoded).toBe(0)
  expect(host.textContent).not.toContain('voice.wav')
})

it('names a source file that was moved instead of saving a broken project', async () => {
  const file = sound()
  await add(file)
  file.slice = () => { throw Error('gone') }
  await act(async () => named('Save the project').click())
  await later()
  expect(failed).toContain('voice.wav')
  expect(anyUnsaved()).toBe(true)
})

it('says that it has taken a clip, but not when it refused it', async () => {
  const taken = vi.fn()
  const offer = async () => { window.dispatchEvent(new CustomEvent('studio:clip', { detail: { file: sound(), onAdd: taken } })); await later() }
  for (let i = 0; i < 12; i++) await offer()
  expect(taken).toHaveBeenCalledTimes(12)
  await offer()
  expect(failed).toContain('12')
  expect(taken).toHaveBeenCalledTimes(12)
})
