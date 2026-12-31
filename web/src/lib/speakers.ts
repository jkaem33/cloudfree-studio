import { DIKTAT_RATE as rate } from './dictation'

/** A stretch of a recording in which one person speaks, in samples. 0: nobody knows who. */
export type Turn = { start: number; end: number; speaker: number }
const frame = rate / 50

// A conservative two-voice estimate for interviews with pauses and distinct pitch ranges.
function pitch(data: Float32Array, start: number) {
  let best = 0.56
  let lag = 0
  for (let delay = 46; delay <= 228; delay += 2) {
    let cross = 0, left = 0, right = 0
    for (let i = start; i < start + frame; i += 4) {
      const a = data[i], b = data[i + delay]
      cross += a * b
      left += a * a
      right += b * b
    }
    const score = cross / Math.sqrt(left * right || 1) - delay / 3000
    if (score > best) { lag = delay; best = score }
  }
  return lag ? rate / lag : 0
}

export function estimateTurns(data: Float32Array): Turn[] {
  const ranges: Turn[] = []
  let start = -1, last = 0
  function finish() {
    if (start >= 0 && last - start >= 10 * frame) {
      ranges.push({ start: Math.max(0, start - 5 * frame), end: Math.min(last + 6 * frame, data.length), speaker: 0 })
    }
    start = -1
  }
  const levels: number[] = []
  for (let i = 0; i + frame <= data.length; i += frame) {
    let power = 0
    for (let j = i; j < i + frame; j++) power += data[j] ** 2
    levels.push(power / frame)
  }
  // Well above the room between the words, so that a quiet person counts as well. Never stricter than a normal voice allows.
  // A second and more of digital silence (a muted line, a late beginning) says nothing about the room; a short one between
  // two words does: there is no noise.
  const heard: number[] = []
  let silent = 0
  for (const level of levels) {
    if (level < 1e-9) { silent++; continue }
    if (silent < 50) for (; silent > 0; silent--) heard.push(0)
    silent = 0
    heard.push(level)
  }
  heard.sort((a, b) => a - b)
  const room = heard[Math.floor(heard.length / 10)] ?? 0
  const limit = Math.min(0.00008, Math.max(0.00001, 6 * room))
  for (let i = 0; i + frame <= data.length; i += frame) {
    if (levels[i / frame] > limit) {
      if (start < 0) start = i
      last = i
    } else if (start >= 0 && i - last > 16 * frame) finish()
  }
  finish()
  const voices = ranges.map(turn => {
    const values: number[] = []
    for (let i = turn.start; i + frame * 2 < turn.end; i += frame * 5) {
      const value = pitch(data, i)
      if (value) values.push(value)
    }
    values.sort((a,b) => a - b)
    return values.length >= 3 ? values[Math.floor(values.length / 2)] : 0
  })
  const valid = voices.filter(Boolean)
  if (valid.length >= 2) {
    let low = Math.min(...valid), high = Math.max(...valid)
    for (let i = 0; i < 6 && low < high; i++) {
      const mid = (low + high) / 2
      const mean = (v: number[]) => v.reduce((a,b) => a + b, 0) / v.length
      low = mean(valid.filter(v => v < mid))
      high = mean(valid.filter(v => v >= mid))
    }
    if (high / low >= 1.28) ranges.forEach((turn, i) => {
      if (voices[i]) turn.speaker = voices[i] < (low + high) / 2 ? 1 : 2
    })
    // who speaks first is number 1, as with the model
    if (ranges.find(turn => turn.speaker)?.speaker === 2) ranges.forEach(turn => { turn.speaker &&= 3 - turn.speaker })
  }
  const merged: Turn[] = []
  for (const turn of ranges) {
    const previous = merged.at(-1)
    if (previous && previous.speaker === turn.speaker && turn.end - previous.start <= 90 * rate) previous.end = turn.end
    else merged.push(turn)
  }
  return merged.length ? merged : [{start: 0, end: data.length, speaker: 0}]
}
