// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { decodeAudio, separateMusic } from './audioTools'
import { writeDown } from './readFiles'

/** What the browser says about the length of a file. null: it cannot read it. `atEnd`: after going to its end. */
let stated: number | null, atEnd: number, decoded: number
const decode = vi.fn(async () => ({ duration: decoded, length: 1, numberOfChannels: 1, getChannelData: () => new Float32Array(1) }))
beforeEach(() => {
  stated = 60
  decoded = 60
  decode.mockClear()
  Object.assign(URL, { createObjectURL: () => 'blob:x', revokeObjectURL: () => {} })
  vi.stubGlobal('Audio', class {
    duration = NaN
    onloadedmetadata?: () => void
    onerror?: () => void
    ondurationchange?: () => void
    set src(_: string) {
      queueMicrotask(() => {
        if (stated === null) return this.onerror?.()
        this.duration = stated
        this.onloadedmetadata?.()
      })
    }
    set currentTime(_: number) {
      queueMicrotask(() => { this.duration = atEnd; this.ondurationchange?.() })
    }
    removeAttribute() {}
    load() {}
  })
  const context = class { decodeAudioData = decode; close = async () => {} }
  vi.stubGlobal('AudioContext', context)
  vi.stubGlobal('OfflineAudioContext', context)
})
afterEach(() => vi.unstubAllGlobals())

const sound = (bytes = 9) => Object.defineProperty(new File(['x'], 'a.flac', { type: 'audio/flac' }), 'size', { value: bytes }) as File
const read = (file: File, seconds = 300) => decodeAudio(new OfflineAudioContext(1, 1, 8000), file, seconds, 'too long')
const signal = new AbortController().signal

it('refuses many hours of sound in a small file before anything is decoded', async () => {
  stated = 3 * 3600
  await expect(read(sound())).rejects.toThrow('too long')
  await expect(separateMusic(sound(), signal)).rejects.toThrow('5 minutes')
  await expect(writeDown(sound(), { recognizer: '', speakers: false, signal, progress: () => {}, add: () => {} })).rejects.toThrow('30 minutes')
  // a recording of the browser tells its length only at its end
  stated = Infinity
  atEnd = 3 * 3600
  await expect(read(sound())).rejects.toThrow('too long')
  expect(decode).not.toHaveBeenCalled()
})

it('goes by the decoded length when the file states a wrong one', async () => {
  stated = 500 // the estimate of a browser for four minutes with a changing bit rate
  decoded = 240
  expect((await read(sound())).duration).toBe(240)
  stated = 10
  decoded = 301
  await expect(read(sound())).rejects.toThrow('too long')
})

it('still takes a small file whose length the browser cannot tell', async () => {
  stated = null
  expect((await read(sound(20_000_000))).duration).toBe(60)
  decode.mockClear()
  await expect(read(sound(20_000_001))).rejects.toThrow('cannot read this audio file')
  expect(decode).not.toHaveBeenCalled()
})
