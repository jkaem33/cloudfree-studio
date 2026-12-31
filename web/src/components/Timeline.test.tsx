// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { anyUnsaved } from '../lib/unsaved'
import type { Video } from '../api/videos'
import { putVideo } from '../state/videos'
import { Timeline } from './Timeline'

vi.mock('../lib/timelineStage', async original => ({
  ...await original<object>(),
  videoFacts: async () => ({ duration: length, width: 1920, height: 1080 }),
  openStage: () => ({ setup: async () => {}, seek: async () => {}, start: async () => {}, draw: () => {}, pause: () => {}, close: () => {} }),
}))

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

describe('a film', () => {
  const clip = (name: string) => new File(['picture'], name, { type: 'video/mp4' })
  const places = () => [...host.querySelectorAll<HTMLElement>('.timeline-track span')].map(s => [s.style.marginLeft, s.style.width].map(parseFloat).map(Math.round))
  let orders: { head: { title: string; cut: { width: number; height: number; duration: number; edits: { start: number; end: number; at: number }[] } } }[]
  const film = (more: Partial<Video>) => ({ id: 'f'.repeat(16), rev: 1, state: 'running', kind: 'film', cut: true, title: 'Beach (cut)', created_at: '2026-01-01T00:00:00Z', percent: 40, url: null, ...more }) as Video

  beforeEach(async () => {
    orders = []
    vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
      if (String(url).endsWith('/api/videos/cut')) {
        const body = init!.body as Blob, size = new DataView(await body.slice(0, 4).arrayBuffer()).getUint32(0, true)
        orders.push({ head: JSON.parse(await body.slice(4, 4 + size).text()) })
        return Response.json(film({}), { status: 201 })
      }
      return Response.json({ videos: [], models: [], blocked: null, trash: 0 })
    })
    length = 8
    await add(clip('Beach.mp4'))
    length = 4
    await add(clip('Hills.mp4'))
  })

  it('has no black gap after a clip was shortened or removed', async () => {
    expect(places()).toEqual([[0, 67], [67, 33]])
    const to = [...host.querySelectorAll<HTMLInputElement>('.media-track input')].find(i => i.closest('label')?.textContent?.startsWith('To'))!
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(to, '4')
      to.dispatchEvent(new Event('input', { bubbles: true }))
    })
    expect(places()).toEqual([[0, 50], [50, 50]])
    await act(async () => named('Remove').click())
    expect(places()).toEqual([[0, 100]])
  })

  it('takes back a dragged end with the undo shortcut, wherever the focus was', async () => {
    const elsewhere = document.body.appendChild(document.createElement('button'))
    const [track] = host.querySelectorAll<HTMLElement>('.timeline-track'), end = track.querySelector('[data-edge=end]')!
    Object.defineProperty(track, 'clientWidth', { value: 1200 })
    Object.assign(end, { setPointerCapture: () => {} })
    const drag = async (from: HTMLElement) => {
      from.focus()
      for (const [type, clientX] of [['pointerdown', 800], ['pointermove', 700], ['pointerup', 700]] as const)
        await act(async () => { end.dispatchEvent(new MouseEvent(type, { clientX, bubbles: true, cancelable: true })) })
      expect(places()).not.toEqual([[0, 67], [67, 33]])
      await act(async () => { document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key: 'z', ctrlKey: true, bubbles: true, cancelable: true })) })
      expect(places()).toEqual([[0, 67], [67, 33]])
    }
    await drag(elsewhere)
    await drag(host.querySelector<HTMLElement>('.media-track input')!)
    elsewhere.remove()
  })

  it('shows its parts as large as before under a song that is much longer', async () => {
    length = 200
    await add(sound())
    expect(places().slice(0, 2)).toEqual([[0, 67], [67, 33]])
  })

  it('is written by the server as large as its videos, and stands in the place of the preview when it is ready', async () => {
    await act(async () => named('Create the film').click())
    await later()
    expect(failed).toBe('')
    expect(orders[0].head).toMatchObject({ title: 'Beach (cut)', cut: { width: 1920, height: 1080, duration: 12, edits: [{ start: 0, end: 8, at: 0 }, { start: 0, end: 4, at: 8 }] } })
    // it goes on while this window does something else
    expect(host.textContent).toContain('Being made: 40')
    expect(host.querySelector('canvas.timeline-view')!.hasAttribute('hidden')).toBe(false)
    await act(async () => putVideo(film({ rev: 2, state: 'done', url: '/api/videos/f/file' })))
    expect(host.querySelector('video.timeline-view')).not.toBeNull()
    expect(host.querySelector('canvas.timeline-view')!.hasAttribute('hidden')).toBe(true)
    // the next change shows the preview again, and the finished film stays with the videos
    await act(async () => named('Remove').click())
    expect(host.querySelector('video.timeline-view')).toBeNull()
    expect(host.querySelector('canvas.timeline-view')!.hasAttribute('hidden')).toBe(false)
    expect(host.textContent).toContain('is ready and with your videos')
  })
})
