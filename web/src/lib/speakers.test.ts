import { it, expect } from 'vitest'
import { estimateTurns } from './speakers'

it('separates pitch ranges around pauses, reserving zero for ambiguous audio', () => {
  const samples = new Float32Array(16000 * 5)
  for (const [i, hz] of [120, 225, 125].entries()) {
    for (let n = 0; n < 16000; n++) samples[i * 32000 + n] = Math.sin(n * 2 * Math.PI * hz / 16000) * 0.2
  }
  expect(estimateTurns(samples).map(t => t.speaker)).toEqual([1, 2, 1])
  expect(estimateTurns(samples.slice(0, 16000))[0].speaker).toBe(0)
  expect(estimateTurns(new Float32Array(32000))).toEqual([{start: 0, end: 32000, speaker: 0}])
})

it('hears a quiet person as well as a loud one', () => {
  // 8 s loud, 10 s at a tenth of it, with a short pause after each word, in a room with a little noise
  const samples = Float32Array.from({ length: 16000 * 20 }, (_, i) => ((i * 7919) % 1000 / 1000 - 0.5) * 0.002)
  const word = (i: number) => (i % 16000 < 14000 ? 1 : 0)
  for (let i = 0; i < 16000 * 8; i++) samples[i] += word(i) * Math.sin(i * 2 * Math.PI * 120 / 16000) * 0.1
  for (let i = 16000 * 9; i < 16000 * 19; i++) samples[i] += word(i) * Math.sin(i * 2 * Math.PI * 225 / 16000) * 0.01
  const turns = estimateTurns(samples)
  expect(turns.map(t => t.speaker)).toEqual([1, 2])
  expect(turns[1].start / 16000).toBeCloseTo(8.9, 0)
  expect(turns[1].end / 16000).toBeCloseTo(19, 0)
})
