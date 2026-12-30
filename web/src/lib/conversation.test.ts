// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { playSpeech } from './audioTools'
import { converse } from './conversation'

vi.mock('./audioTools', () => ({ playSpeech: vi.fn(), transcribe: async () => ({ text: 'What does it cost?' }) }))
vi.mock('./dictation', () => ({ micErrorText: String, pickRecorderType: () => 'audio/webm', recordingToWav: async () => ({ wav: new Blob() }) }))
vi.mock('./step', () => ({ runStep: async () => ({ text: '**840 euros** [W1].' }) }))

afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals() })

it('reads the answer without source marks and markdown, and shows it as it is', async () => {
  vi.useFakeTimers()
  const start = performance.now()
  vi.stubGlobal('navigator', { mediaDevices: { getUserMedia: async () => ({ getTracks: () => [] }) } })
  vi.stubGlobal('AudioContext', class {
    createAnalyser = () => ({ fftSize: 4, getFloatTimeDomainData: (x: Float32Array) => x.fill(performance.now() - start < 500 ? 0.1 : 0) })
    createMediaStreamSource = () => ({ connect: () => {} })
    close = async () => {}
  })
  vi.stubGlobal('MediaRecorder', class {
    state = 'inactive'
    onstop = () => {}
    start() { this.state = 'recording' }
    stop() { this.state = 'inactive'; this.onstop() }
  })
  const stop = new AbortController(), shown: (string | undefined)[] = []
  vi.mocked(playSpeech).mockImplementation(async () => stop.abort())
  const talk = converse(stop.signal, 'piper-thorsten', '', (_, text) => shown.push(text))
  await vi.advanceTimersByTimeAsync(3000)
  expect(await talk).toBeNull()
  expect(vi.mocked(playSpeech).mock.calls.map(([text]) => text)).toEqual(['840 euros.'])
  expect(shown.at(-1)).toBe('**840 euros** [W1].')
})
