/** Research in the folders before an answer (server: research.py): its events, as the question shows them. */
import type { ChatMessage } from '../api/types'
import type { ResearchState } from '../api/sources'

/** Stream note while it runs: the card under the question says how far it is (ResearchCard.tsx). */
export const RESEARCH_NOTE = 'research'

/** What a question shows until the first event. */
export const researchStart = (): ResearchState =>
  ({ state: 'running', step: 'plan', round: 1, rounds: 0, questions: [], found: 0, files: 0, notes: '', open: [] })

/** A `research` event, or null for something else. */
export function parseResearch(data: unknown): ResearchState | null {
  const d = data as ResearchState | null
  return d && typeof d === 'object' && typeof d.state === 'string' && Array.isArray(d.questions) ? { ...researchStart(), ...d } : null
}

/** The state on its question: the message `is` names, or the last own one. */
export function withResearch<M extends ChatMessage>(messages: M[], found: ResearchState | null, is?: (m: M) => boolean): M[] {
  const at = found ? messages.findLastIndex((m) => m.role === 'user' && (!is || is(m))) : -1
  return at < 0 ? messages : messages.map((m, i) => (i === at ? { ...m, research: found } : m))
}
