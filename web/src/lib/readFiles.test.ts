import { expect, it, vi } from 'vitest'
import { DIKTAT_RATE as rate } from './dictation'
import { inPlace, joined, writeDown, type Speakers } from './readFiles'

vi.mock('./mediaLength', () => ({ refuseLong: async () => {} }))
const turn = (start: number, end: number, speaker: number) => ({ start: start * rate, end: end * rate, speaker })

it('writes no sound twice and one person in one line', () => {
  const silence = new Float32Array(120 * rate)
  // two people at once: the second turn begins before the first one ends
  expect(joined([turn(0, 20, 1), turn(18, 30, 2), turn(29, 29.8, 1), turn(30.1, 37, 1)], silence))
    .toEqual([turn(0, 18, 1), turn(18, 30, 2), turn(30.1, 37, 1)])
  // one person with pauses, up to the 90 seconds Whisper gets at once
  const talk = Array.from({ length: 60 }, (_, i) => turn(i * 2, i * 2 + 1.4, 1))
  expect(joined(talk, silence)).toEqual([turn(0, 89.4, 1), turn(90, 119.4, 1)])
  expect(talk[0].end).toBe(1.4 * rate)
  expect(joined([], silence)).toEqual([])
})

it('leaves the first word of a person with that person', () => {
  // the first one speaks until 2.0 s, the second from 2.15 s; the model lets the first turn reach into the second
  const talk = new Float32Array(5 * rate).map((_, i) => (i < 2 * rate || i > 2.15 * rate ? 0.2 * Math.sin(i / 10) : 0))
  const [first, second] = joined([turn(0, 2.35, 1), turn(2.2, 5, 2)], talk)
  expect(first.end).toBe(second.start)
  expect(second.start / rate).toBeGreaterThan(2)
  expect(second.start / rate).toBeLessThan(2.15)
  expect([first.start, second.end]).toEqual([0, 5 * rate])
})

it('leaves something of every turn, however early the next person begins', () => {
  const quietAt = (from: number, to: number) => new Float32Array(20 * rate).map((_, i) => (i < from * rate || i > to * rate ? 0.2 * Math.sin(i / 10) : 0))
  // a short "Yes" until 1.33 s, and the other person from 1.38 s: the border is the pause between them
  const [yes, other] = joined([turn(1, 1.5, 1), turn(1.2, 6, 2)], quietAt(1.33, 1.38))
  expect([yes.end === other.start, yes.end / rate > 1.32, yes.end / rate < 1.39]).toEqual([true, true, true])
  for (const turns of [[turn(1, 3, 1), turn(1, 8, 2)], [turn(0, 10, 1), turn(8, 12, 2), turn(9, 20, 3)], [turn(1, 1.2, 1), turn(1.1, 9, 2)]]) {
    const all = joined(turns.map(each => ({ ...each })), quietAt(9.5, 9.7))
    expect(all.map(each => each.speaker)).toEqual(turns.map(each => each.speaker))
    for (const [i, each] of all.entries()) expect(each.end - each.start).toBeGreaterThanOrEqual(Math.min(0.3 * rate, turns[i].end - turns[i].start) - 1)
  }
})

it('puts a recording in the place of its words from before only if they stand there as they were', () => {
  const again = (now: string, fresh: string, ...earlier: string[]) => inPlace([now, fresh].join('\n\n'), fresh, earlier)
  expect(again('Mine.\n\nYes.\n\nYours.', 'Yes!\n\nNo.', 'Yes.')).toBe('Mine.\n\nYes!\n\nNo.\n\nYours.')
  expect(again('Yes.', 'Yes.', 'Yes.')).toBe('Yes.')
  // what a stopped run left goes as well, also if it is the beginning of the complete one
  expect(again('Hello.\n\nBye.\n\nMine.\n\nHello.', 'Hi.', 'Hello.\n\nBye.', 'Hello.')).toBe('Hi.\n\nMine.')
  // also after two runs that were stopped at the same place
  expect(again('Hello.\n\nMine.\n\nHello.\n\nYours.', 'Hello.\n\nBye.', 'Hello.', 'Hello.')).toBe('Hello.\n\nBye.\n\nMine.\n\nYours.')
  expect(again('Hello.\n\nBye.\n\nMine.\n\nHello.\n\nHello.', 'Hi.', 'Hello.\n\nBye.', 'Hello.', 'Hello.')).toBe('Hi.\n\nMine.')
  // part of a sentence, twice there, or changed: nobody knows what belongs to whom
  for (const now of ['My notes: Yes. But only on Monday.', 'Yes.\n\nYes.', 'Yes, he said.']) expect(again(now, 'Yes!', 'Yes.')).toBe(`${now}\n\nYes!`)
  // two recordings that begin alike
  expect(again('Hello.\n\nI am Ann.\n\nHello.\n\nI am Bob.', 'Hello.\n\nI am Anna.\n\nBye.', 'Hello.\n\nI am Ann.')).toBe('Hello.\n\nI am Anna.\n\nBye.\n\nHello.\n\nI am Bob.')
  // a heading right above it stays, and a line somebody went on writing is theirs
  expect(again('With Ann:\nYes.\n', 'Yes!', 'Yes.')).toBe('With Ann:\nYes!')
  expect(again('Yes. And no.', 'Yes!', 'Yes.')).toBe('Yes. And no.\n\nYes!')
  expect(inPlace('The person deleted it.', 'Yes!', ['Yes.'])).toBe('The person deleted it.')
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
