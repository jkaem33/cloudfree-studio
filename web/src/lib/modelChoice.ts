import type { Model } from '../api/models'

/** 'kept': the model a schedule has already; only the form that changes it knows which one. */
export type Choice = 'manual' | 'auto' | 'speed' | 'quality' | 'kept'

const key = 'studio.chatTimings.v1'
type Timing = { id: string; seconds: number; at: number }
export function timings(): Timing[] {
  try {
    const data = JSON.parse(localStorage.getItem(key) || '[]')
    return data.filter((m: Timing) => typeof m.id === 'string' && Number.isFinite(m.seconds) &&
      m.seconds > 0 && m.at > Date.now() - 30 * 86400000).slice(0,100)
  } catch { return [] }
}

export function recordTiming(id: string, rate?: number, first?: number) {
  if (!rate || rate <= 0 || first == null || first < 0 || !Number.isFinite(rate + first)) return
  const row = { id, seconds: first + 128 / rate, at: Date.now() }
  try { localStorage.setItem(key, JSON.stringify([row,...timings()].slice(0,100))) }
  catch { /* Storage is optional. */ }
}

export function estimate(id: string, rows: Timing[]) {
  const values = rows.filter(r => r.id === id).slice(0,7).map(r => r.seconds).sort((a,b) => a-b)
  return values.length ? values[Math.floor(values.length/2)] : undefined
}

export function clearTimings() { localStorage.removeItem(key) }

/** Compare measured candidates only when at least two models have run on this device. */
export function chooseChat(models: Model[], choice: Choice, complex: boolean, rows = timings()) {
  if (choice === 'manual' || choice === 'kept') return
  const suitable = models.filter(m => m.state === 'installed' && m.verified && m.supported &&
    !m.retired && m.compatibility?.level !== 'incompatible' && m.compatibility?.check !== 'failed' && m.roles.includes('chat') && m.requires.every(r => r.installed) &&
    (!m.license.requires_acceptance || m.license.accepted) &&
    (m.fit?.fit === 'good' || m.fit?.fit === 'cpu'))
  const speed = choice === 'speed' || (choice === 'auto' && !complex)
  if (speed) {
    const measured = suitable.map(m => ({m, cost: estimate(m.id,rows) ?? Infinity})).filter(row => Number.isFinite(row.cost))
    if (measured.length >= 2) return measured.sort((a,b) => a.cost - b.cost)[0].m
  }
  return suitable.sort((a, b) => speed
    ? a.size_bytes - b.size_bytes || Number(b.active) - Number(a.active)
    : Number(b.recommended) - Number(a.recommended) || b.size_bytes - a.size_bytes)[0]
}
