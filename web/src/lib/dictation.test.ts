// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import { DIKTAT_RATE, encodeWav, insertDictation, longEnough, micErrorText, recordClock, recordingToWavs } from './dictation'
import { setLang } from '../i18n'

async function bytesOf(blob: Blob): Promise<DataView> {
  return new DataView(await blob.arrayBuffer())
}

describe('encodeWav', () => {
  it('writes a 16 kHz mono 16-bit PCM header the server accepts', async () => {
    const samples = new Float32Array([0, 1, -1, 0.5, 2, -2])
    const blob = encodeWav(samples)
    expect(blob.type).toBe('audio/wav')
    const v = await bytesOf(blob)
    const tag = (at: number) => String.fromCharCode(...[0, 1, 2, 3].map((i) => v.getUint8(at + i)))
    expect(tag(0)).toBe('RIFF')
    expect(tag(8)).toBe('WAVE')
    expect(tag(36)).toBe('data')
    expect(v.getUint16(20, true)).toBe(1) // PCM
    expect(v.getUint16(22, true)).toBe(1) // mono
    expect(v.getUint32(24, true)).toBe(DIKTAT_RATE)
    expect(v.getUint16(34, true)).toBe(16)
    expect(v.getUint32(40, true)).toBe(samples.length * 2)
    expect(v.byteLength).toBe(44 + samples.length * 2)
    // clipped to the 16-bit range
    expect([0, 1, 2, 3, 4, 5].map((i) => v.getInt16(44 + i * 2, true))).toEqual([0, 32767, -32768, 16384, 32767, -32768])
  })
})

describe('insertDictation', () => {
  it('inserts at the caret with spaces where the neighbours need them', () => {
    expect(insertDictation('', 0, 0, ' Ein Leuchtturm. ')).toEqual({ value: 'Ein Leuchtturm.', caret: 15 })
    expect(insertDictation('Mal mir', 7, 7, 'einen Fuchs')).toEqual({ value: 'Mal mir einen Fuchs', caret: 19 })
    expect(insertDictation('Hallo Welt', 6, 6, 'liebe')).toEqual({ value: 'Hallo liebe Welt', caret: 11 })
    expect(insertDictation('Ein Hund.', 4, 8, 'Fuchs')).toEqual({ value: 'Ein Fuchs.', caret: 9 })
  })

  it('keeps the field as it was when nothing was understood', () => {
    expect(insertDictation('Text', 2, 2, '   ')).toEqual({ value: 'Text', caret: 2 })
  })
})

describe('small helpers', () => {
  it('formats the recording clock', () => {
    expect(recordClock(0)).toBe('0:00')
    expect(recordClock(7.9)).toBe('0:07')
    expect(recordClock(120)).toBe('2:00')
  })

  it('names microphone problems in English', () => {
    expect(micErrorText(new DOMException('x', 'NotAllowedError'))).toMatch(/blocked/)
    expect(micErrorText(new DOMException('x', 'NotFoundError'))).toBe('No microphone found.')
    expect(micErrorText(new DOMException('x', 'NotReadableError'))).toMatch(/Another app/)
    expect(micErrorText(new Error('?'))).toMatch(/did not work/)
  })

  it('names microphone problems in German', () => {
    setLang('de', { persist: false })
    try {
      expect(micErrorText(new DOMException('x', 'NotAllowedError'))).toMatch(/gesperrt/)
      expect(micErrorText(new DOMException('x', 'NotFoundError'))).toBe('Kein Mikrofon gefunden.')
      expect(micErrorText(new Error('?'))).toMatch(/nicht geklappt/)
    } finally {
      setLang('en', { persist: false })
    }
  })
})

it('sends a part that got too long in a hidden tab in pieces, and loses nothing', async () => {
  let seconds = 100
  const speech = (_: unknown, i: number) => (i % DIKTAT_RATE < DIKTAT_RATE * 0.8 ? 0.2 : 0)
  vi.stubGlobal('AudioContext', class { decodeAudioData = async () => ({ duration: seconds }); close = async () => {} })
  vi.stubGlobal('OfflineAudioContext', class {
    length: number
    constructor(_: number, length: number) { this.length = length }
    createBufferSource = () => ({ connect() {}, start() {} })
    startRendering = async () => ({ getChannelData: () => new Float32Array(this.length).map(speech) })
  })
  const lengths = async () => (await recordingToWavs(new Blob(['x']), 600)).map((wav) => (wav.size - 44) / 2 / DIKTAT_RATE)
  expect(await lengths()).toEqual([100])
  seconds = 170
  const parts = await lengths()
  expect(parts).toHaveLength(2)
  expect(Math.max(...parts)).toBeLessThanOrEqual(120)
  expect(parts[0] + parts[1]).toBeGreaterThan(169)
  expect([...longEnough(new Float32Array([.5, .25]))].filter(Boolean)).toEqual([.5, .25])
  expect(longEnough(new Float32Array(2))).toHaveLength(0.3 * DIKTAT_RATE)
  vi.unstubAllGlobals()
})
