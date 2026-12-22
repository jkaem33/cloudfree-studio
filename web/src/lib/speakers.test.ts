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
