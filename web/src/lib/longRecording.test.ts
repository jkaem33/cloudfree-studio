// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { PartClock, PartRecorder, wordCount, type Part } from './longRecording'
import { parseVoice, sendsDictation, setVoicePrefs } from './voicePrefs'

beforeEach(() => { vi.useFakeTimers({ toFake: ['performance', 'setTimeout'] }) })
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); localStorage.clear() })

/** Recorders that report their end late, like a real one. */
function recorders(broken = Infinity) {
  const all: { state: string }[] = []
  vi.stubGlobal('MediaRecorder', class {
    static isTypeSupported = () => true
    state = 'inactive'; mimeType = 'audio/webm'
    ondataavailable?: (event: unknown) => void
    onstop?: () => void
    name: string
    constructor() {
      if (all.length >= broken) throw Error('no second recorder')
      all.push(this)
      this.name = 'part ' + all.length
    }
    start() { this.state = 'recording' }
    stop() { this.state = 'inactive'; setTimeout(() => { this.ondataavailable?.({ data: new Blob([this.name]) }); this.onstop?.() }, 5) }
  })
  return all
}
const later = (ms: number) => vi.advanceTimersByTime(ms)

it('ends a part at a pause after a minute, and at the latest after 110 seconds', () => {
  const clock = new PartClock()
  expect(clock.ends(0.001, 30, 30_000)).toBe(false) // a pause, but too early
  expect(clock.ends(0.2, 61, 61_000)).toBe(false)
  expect(clock.ends(0.001, 62, 62_000)).toBe(false)
  expect(clock.ends(0.001, 62.4, 62_400)).toBe(true)
  // a level nobody can measure is no pause
  const deaf = new PartClock()
  for (let s = 0; s < 110; s++) expect(deaf.ends(null, s, s * 1000)).toBe(false)
  expect(deaf.ends(null, 110, 110_000)).toBe(true)
})

it('hands on the parts in order, and the last one after the end', async () => {
  const all = recorders()
  const parts: Part[] = []
  const end = vi.fn()
  const recorder = new PartRecorder({} as MediaStream, (part) => parts.push(part), end)
  later(111_000)
  recorder.tick(0.2)
  expect(all.map((r) => r.state)).toEqual(['inactive', 'recording'])
  later(4_000)
  recorder.stop()
  later(10)
  expect(await Promise.all(parts.map((p) => p.blob.text()))).toEqual(['part 1', 'part 2'])
  expect(parts.map((p) => Math.round(p.seconds))).toEqual([111, 4])
  expect(end).toHaveBeenCalledExactlyOnceWith(false)
})

it('hands on nothing after a discard', () => {
  recorders()
  const part = vi.fn(), end = vi.fn()
  const recorder = new PartRecorder({} as MediaStream, part, end)
  later(3000)
  recorder.stop(true)
  later(10)
  expect(part).not.toHaveBeenCalled()
  expect(end).toHaveBeenCalledExactlyOnceWith(true)
})

it('keeps what was said when a second recorder is not possible', () => {
  recorders(1)
  const part = vi.fn(), end = vi.fn()
  const recorder = new PartRecorder({} as MediaStream, part, end)
  later(111_000)
  recorder.tick(0.2)
  later(10)
  expect(part).toHaveBeenCalledTimes(1)
  expect(end).toHaveBeenCalledWith(false)
})

it('counts words, and sends from three on when the person wants that', () => {
  expect(wordCount('Wie geht’s dir?')).toBe(3)
  expect(wordCount('Ja, ja.')).toBe(2)
  expect(sendsDictation('one two three')).toBe(false)
  setVoicePrefs({ send: true })
  expect([sendsDictation('one two three'), sendsDictation('one two')]).toEqual([true, false])
})

it('reads broken or foreign voice settings as not set', () => {
  for (const raw of [null, '', '[', '"x"', 'null', '{"speed":9,"voice":7,"send":"yes"}'])
    expect(parseVoice(raw)).toEqual({ send: false, voice: '', speed: 1, interrupt: true })
  expect(parseVoice('{"speed":1.2,"voice":"piper","send":true,"interrupt":false}')).toEqual({ send: true, voice: 'piper', speed: 1.2, interrupt: false })
})
