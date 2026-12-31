import { expect, it, vi } from 'vitest'
import { DIKTAT_RATE as rate } from './dictation'
import { joined, writeDown, type Speakers } from './readFiles'

vi.mock('./mediaLength', () => ({ refuseLong: async () => {} }))
const turn = (start: number, end: number, speaker: number) => ({ start: start * rate, end: end * rate, speaker })

it('writes no sound twice and one person in one line', () => {
  // two people at once: the second turn begins before the first one ends
  expect(joined([turn(0, 20, 1), turn(18, 30, 2), turn(29, 29.8, 1), turn(30.1, 37, 1)]))
    .toEqual([turn(0, 20, 1), { ...turn(20, 30, 2) }, turn(30.1, 37, 1)])
  // one person with pauses, up to the 90 seconds Whisper gets at once
  const talk = Array.from({ length: 60 }, (_, i) => turn(i * 2, i * 2 + 1.4, 1))
  expect(joined(talk)).toEqual([turn(0, 89.4, 1), turn(90, 119.4, 1)])
  expect(talk[0].end).toBe(1.4 * rate)
  expect(joined([])).toEqual([])
})

it('asks nobody who speaks when it is one person', async () => {
  const sound = new Float32Array(5 * rate).map((_, i) => 0.2 * Math.sin(i / 10))
  vi.stubGlobal('AudioContext', class { decodeAudioData = async () => ({ duration: 5, length: sound.length }); close = async () => {} })
  vi.stubGlobal('OfflineAudioContext', class { createBufferSource = () => ({ connect() {}, start() {} }); startRendering = async () => ({ getChannelData: () => sound }) })
  const asked: string[] = []
  vi.stubGlobal('fetch', async (path: string) => {
    asked.push(path)
    return Response.json(path.includes('/speakers') ? { turns: [turn(0, 5, 3)] } : { text: 'Hello.' })
  })
  const write = async (speakers: Speakers) => {
    const out: string[] = []
    await writeDown(new File(['x'], 'a.wav'), { recognizer: 'tiny', speakers, signal: new AbortController().signal, progress: () => {}, add: (text) => out.push(text) })
    return out
  }
  expect(await write({ model: true, count: 1 })).toEqual(['[0 s · Voice 1] Hello.'])
  expect(asked).toHaveLength(1)
  expect(await write({ model: true, count: 0 })).toEqual(['[0 s · Voice 3] Hello.'])
  expect(await write(false)).toEqual(['Hello.'])
  vi.unstubAllGlobals()
})
