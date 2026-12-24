import { request } from '../api/client'

/** One text step of the local model: the request behind steps, graph, files, agent and conversation. */
export interface StepRequest {
  instruction: string
  text: string
  profile?: string
  /** Another chat model for this step only. The chosen model stays the chosen one. */
  model?: string
}

export interface StepResult {
  text: string
  model: string
  skipped?: boolean
  /** The answer reached the length limit and stops in the middle. */
  truncated?: boolean
  stats?: { tokens_per_second?: number; first_token_seconds?: number; available_before?: number; available_after?: number }
}

/** Longest text the server takes for one step. */
export const STEP_CHARS = 100000

/** `soFar`: the text of an answer that was cut off; the model goes on from there. */
export async function runStep(step: StepRequest, signal: AbortSignal, soFar = ''): Promise<StepResult> {
  signal.throwIfAborted()
  const response = await request('/api/workspace/step', {
    method: 'POST', signal, body: JSON.stringify(soFar ? { ...step, so_far: soFar } : step),
  })
  const result: StepResult = await response.json()
  signal.throwIfAborted()
  return result
}

/** A cut-off answer inside a longer run: nothing after it may work with half a text. */
export class CutOff extends Error {
  /** The graph node that was working. */
  node?: number
  constructor(readonly text: string) { super('cut off') }
}

/** Text plus the found passages, each whole and with its source, as long as the step has room. `used`: their files. */
export function withPassages(text: string, hits: { rel: string; text: string; seite?: number | null; zeile?: number | null }[]): { text: string; used: string[] } {
  let room = Math.min(15000, STEP_CHARS - text.length)
  const parts = [text], used: string[] = []
  for (const hit of hits) {
    const place = hit.seite ?? hit.zeile
    const passage = hit.rel + (place == null ? '' : ' · ' + place) + '\n' + hit.text
    if (passage.length + 1 > room) break
    room -= passage.length + 1
    parts.push(passage)
    used.push(hit.rel)
  }
  return { text: parts.join('\n'), used }
}
