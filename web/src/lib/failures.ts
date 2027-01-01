import type { Job } from '../api/types'

/** Pictures that failed one after another for the same reason: one message counts them. */
export interface Failures {
  error: string
  /** The message that is replaced by the next one. */
  key: string
  ids: string[]
  at: number
}

const TOGETHER_MS = 60_000

/** A picture that was tried again counts once: with its new try, not with the one it replaces. */
export function addFailure(last: Failures | null, job: Job, jobs: Job[], now: number): Failures {
  const error = job.error ?? ''
  if (!last || last.error !== error || now - last.at >= TOGETHER_MS) return { error, key: job.id, ids: [job.id], at: now }
  const replaced = new Set([job, ...jobs].map((j) => j.retry_of))
  return { error, key: last.key, ids: [...last.ids.filter((id) => id !== job.id && !replaced.has(id)), job.id], at: now }
}
