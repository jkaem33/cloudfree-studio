import { describe, expect, it } from 'vitest'
import {
  SeqGate,
  autoTitle,
  createTextBatcher,
  parseDone,
  parseStats,
  sleep,
  waitSecondsOf,
  type FrameScheduler,
  type TextDelta,
} from './chatStream'

/** A frame scheduler we step by hand. */
function manualFrames() {
  let next = 1
  const queue = new Map<number, () => void>()
  const scheduler: FrameScheduler = {
    request: (cb) => {
      const h = next++
      queue.set(h, cb)
      return h
    },
    cancel: (h) => {
      queue.delete(h)
    },
  }
  const frame = () => {
    const cbs = [...queue.values()]
    queue.clear()
    for (const cb of cbs) cb()
  }
  return { scheduler, frame, get scheduled() {
    return queue.size
  } }
}

describe('SeqGate', () => {
  it('lets every numbered event through once, in order', () => {
    const g = new SeqGate()
    expect(g.accept('r-1')).toBe(true)
    expect(g.accept('r-2')).toBe(true)
    expect(g.accept('r-2')).toBe(false) // repeated by a resumed stream
    expect(g.accept('r-1')).toBe(false)
    expect(g.accept('r-3')).toBe(true)
    expect(g.run).toBe('r')
    expect(g.last).toBe(3)
  })

  it('refuses events of another answer and passes unnumbered ones', () => {
    const g = new SeqGate()
    g.accept('a-1')
    expect(g.accept('b-2')).toBe(false)
    expect(g.last).toBe(1)
    expect(g.accept(undefined)).toBe(true)
    expect(g.accept('kaputt')).toBe(true)
  })

  it('builds the resume query', () => {
    const g = new SeqGate()
    expect(g.resumeQuery()).toBe('after=0')
    g.accept('3f2a-7')
    expect(g.resumeQuery()).toBe('after=7&run=3f2a')
  })
})

describe('createTextBatcher', () => {
  it('writes at most once per frame, with all text of that frame', () => {
    const f = manualFrames()
    const writes: TextDelta[] = []
    const b = createTextBatcher((d) => writes.push(d), f.scheduler)
    for (const t of ['Hal', 'lo', ' ', 'Welt']) b.push('content', t)
    b.push('thinking', 'hm')
    expect(writes).toEqual([])
    expect(f.scheduled).toBe(1)
    f.frame()
    expect(writes).toEqual([{ content: 'Hallo Welt', thinking: 'hm' }])
    f.frame()
    expect(writes).toHaveLength(1) // nothing new, no empty write
    b.push('content', '!')
    f.frame()
    expect(writes[1]).toEqual({ content: '!', thinking: '' })
  })

  it('flush writes now and cancels the pending frame', () => {
    const f = manualFrames()
    const writes: TextDelta[] = []
    const b = createTextBatcher((d) => writes.push(d), f.scheduler)
    b.push('content', 'Ende')
    expect(b.pending).toBe(true)
    b.flush()
    expect(writes).toEqual([{ content: 'Ende', thinking: '' }])
    expect(b.pending).toBe(false)
    expect(f.scheduled).toBe(0)
    b.flush()
    expect(writes).toHaveLength(1)
  })

  it('cancel drops buffered text; empty pushes schedule nothing', () => {
    const f = manualFrames()
    const writes: TextDelta[] = []
    const b = createTextBatcher((d) => writes.push(d), f.scheduler)
    b.push('content', '')
    expect(f.scheduled).toBe(0)
    b.push('content', 'weg')
    b.cancel()
    f.frame()
    b.flush()
    expect(writes).toEqual([])
  })

  it('1000 tokens in one frame are one write', () => {
    const f = manualFrames()
    let writes = 0
    let text = ''
    const b = createTextBatcher((d) => {
      writes++
      text += d.content
    }, f.scheduler)
    for (let i = 0; i < 1000; i++) b.push('content', `t${i} `)
    f.frame()
    expect(writes).toBe(1)
    expect(text.split(' ').filter(Boolean)).toHaveLength(1000)
  })
})

describe('parseDone / parseStats', () => {
  it('reads the saved message and the stats of a done event', () => {
    const info = parseDone({
      stats: { tokens: 12, tokens_per_second: 48.5, seconds: 0.4, finish_reason: 'stop' },
      message: { id: 'm1', stopped: false, skills: [{ id: 's1', name: 'Minutes' }] },
    })
    expect(info).toEqual({
      skills: [{ id: 's1', name: 'Minutes' }],
      stats: { tokens: 12, tokens_per_second: 48.5, seconds: 0.4, thinking_seconds: undefined, finish_reason: 'stop' },
      stopped: false,
      id: 'm1',
      auftraege: null,
      notes: null,
      calls: null,
      zuViele: null,
      context: null,
      meter: null,
    })
    const note = { id: 'n1', text: 'I am a vegetarian.', state: 'open' }
    expect(parseDone({ message: { id: 'm1', note_suggestions: [note] } }).notes).toEqual([note])
  })

  it('reads the context and meter a 2.1 server sends with done', () => {
    const info = parseDone({
      stats: { tokens: 40, tokens_per_second: 31.2, seconds: 1.5, first_token_seconds: 0.3, context_tokens: 900 },
      message: { id: 'm9' },
      context: { tokens: 900, limit: 65536, warn_at: 49152, estimated: false },
      meter: {
        last: { tokens_per_second: 31.2, seconds: 1.5, first_token_seconds: 0.3, tokens: 40, thinking_seconds: null, at: '2026-12-18T10:00:00Z' },
        total_seconds: 4.5,
        answers: 3,
      },
    })
    expect(info.stats?.first_token_seconds).toBe(0.3)
    expect(info.context).toEqual({ tokens: 900, limit: 65536, warn_at: 49152, estimated: false })
    expect(info.meter?.answers).toBe(3)
    expect(info.meter?.last?.first_token_seconds).toBe(0.3)
    // malformed: ignored rather than shown wrong
    expect(parseDone({ context: { tokens: 'x', limit: 1, warn_at: 1 }, meter: { answers: 'many' } })).toMatchObject({ context: null, meter: null })
  })

  it('carries the drafts Qwen ordered with the tool "bild_erzeugen"', () => {
    const a = { job_id: 'j1', sheet: 'B-0007', prompt: 'a fox', format: 'hoch', state: 'wartet' as const }
    expect(parseDone({ message: { id: 'm2', auftraege: [a] } }).auftraege).toEqual([a])
    expect(parseDone({ message: { id: 'm3', auftraege: 'kaputt' } }).auftraege).toBeNull()
    // more than 4 calls: the message says how many were dropped
    expect(parseDone({ message: { id: 'm4', auftraege: [a], auftraege_zu_viele: 2 } }).zuViele).toBe(2)
    expect(parseDone({ message: { id: 'm5', auftraege: [a], auftraege_zu_viele: 0 } }).zuViele).toBeNull()
  })

  it('keeps the length finish, context size and answer style ("Answer cut short", "12k / 64k")', () => {
    const s = parseStats({ stats: { tokens: 8192, seconds: 120, finish_reason: 'length', context_tokens: 12345, profile: 'kreativ', continued: 1 } })
    expect(s?.finish_reason).toBe('length')
    expect(s?.context_tokens).toBe(12345)
    expect(s?.profile).toBe('kreativ')
    expect(s?.continued).toBe(1)
    expect(parseStats({ stats: { tokens: 1, profile: 'wild' } })?.profile).toBeUndefined()
    // the heading above the answer names the model that wrote it
    expect(parseStats({ stats: { tokens: 1, model: 'Gemma 3 12B' } })?.model).toBe('Gemma 3 12B')
  })

  it('marks stopped answers from any source', () => {
    expect(parseDone({ stats: { finish_reason: 'stopped', tokens: 0 }, message: null }).stopped).toBe(true)
    expect(parseDone({ message: { id: 'x', stopped: true } }).stopped).toBe(true)
    expect(parseDone({}, true).stopped).toBe(true)
    expect(parseDone(null).stopped).toBe(false)
    expect(parseDone({ message_id: 'old' }).id).toBe('old')
  })

  it('takes over how the thinking ended, only when the server says so', () => {
    expect(parseStats({ tokens: 3, thinking_cut: true, thinking_unlimited: true })).toMatchObject({ thinking_cut: true, thinking_unlimited: true })
    expect(parseStats({ tokens: 3, thinking_cut: 'no' })).not.toHaveProperty('thinking_cut')
  })

  it('returns null stats when nothing was measured', () => {
    expect(parseStats({ stats: { finish_reason: 'stop' } })).toBeNull()
    expect(parseStats({ tps: 3 })).toEqual({ tokens: undefined, tokens_per_second: 3, seconds: undefined, thinking_seconds: undefined })
  })
})

describe('autoTitle', () => {
  it('follows the server rule: one line, at most 48 characters', () => {
    expect(autoTitle('  Hallo\n  Welt  ')).toBe('Hallo Welt')
    expect(autoTitle('')).toBe('New chat')
    const long = 'Schreib mir einen Bild-Prompt für ein ruhiges Porträt bei Kerzenlicht im Winter'
    const t = autoTitle(long)
    expect(t.length).toBeLessThanOrEqual(48)
    expect(t.endsWith('…')).toBe(true)
    expect(t).toBe('Schreib mir einen Bild-Prompt für ein ruhiges…')
  })
})

describe('waitSecondsOf / sleep', () => {
  it('reads the expected wait from any known key', () => {
    expect(waitSecondsOf({ seconds: 42 })).toBe(42)
    expect(waitSecondsOf({ eta_seconds: 3 })).toBe(3)
    expect(waitSecondsOf({ seconds: null })).toBeNull()
    expect(waitSecondsOf('x')).toBeNull()
  })

  it('sleep can be aborted', async () => {
    const ctrl = new AbortController()
    const p = sleep(10_000, ctrl.signal)
    ctrl.abort()
    await expect(p).rejects.toMatchObject({ name: 'AbortError' })
    await expect(sleep(0)).resolves.toBeUndefined()
  })
})
