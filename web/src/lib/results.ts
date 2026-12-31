import { request } from '../api/client'
import type { Card } from '../components/WorkResults'
import type { Plan } from './agent'
import { downloadText } from './chatExport'
import { draftOf, setDraft } from './drafts'
import type { Tool } from './workspaceTools'

/**
 * How a text is written; without one it is an answer of the model (Markdown). `lines`: the person's own lines, every sign in
 * them means itself. `mixed`: both, for example a template around an answer.
 */
export type Form = 'lines' | 'mixed'
const CODE = /(^[ \t]*```[^]*?(?:^[ \t]*```|$(?![^]))|`[^`\n]+`)/m
/** Markdown that keeps every line and what is in it: "14. Mai" below "3. Mai" would become the 4th, and "5*3*2" 532 (server: schedules.py). */
export const lineByLine = (text: string) => text.split(CODE).map((part, i) => i % 2 ? part : part
  .replace(/^([ \t]*[0-9]+)([.)])(?=[ \t])/gm, '$1\\$2').replace(/(?<=[\p{L}\p{N}])\*(?=[\p{L}\p{N}])/gu, '\\*').replace(/\r?\n/g, '  \n')).join('')

/** What a result is called as a file: "Result 2026-12-31 14-30.docx", like the ones a schedule saves. */
function fileName(title: string, format: string, now = new Date()) {
  const two = (n: number) => String(n).padStart(2, '0')
  const base = title.replace(/[\\/:*?"<>|\p{Cc}]+/gu, ' ').replace(/\s+/g, ' ').trim().slice(0, 80) || 'Cloudfree'
  return `${base} ${now.getFullYear()}-${two(now.getMonth() + 1)}-${two(now.getDate())} ${two(now.getHours())}-${two(now.getMinutes())}.${format}`
}

/** A result as a Word document, or as text without the signs of Markdown. The server writes it, nothing is kept there.
 * `bare`: without the title above it. */
export async function resultFile(text: string, title: string, format: 'docx' | 'txt', form?: Form, bare = false): Promise<Blob> {
  const res = await request('/api/workspace/document', { method: 'POST', body: JSON.stringify({
    text: form === 'mixed' ? lineByLine(text) : text, title: title.slice(0, 200), format, ...(form === 'lines' && { lines: true }), ...(bare && { heading: false }) }) })
  return res.blob()
}
export async function saveResult(text: string, title: string, format: 'docx' | 'txt', form?: Form) {
  const file = await resultFile(text, title, format, form)
  downloadText(fileName(title, format), file, file.type)
}

/* ---------- the last results of a tool: they survive a reload like the steps ---------- */

export interface Made { cards: Card[]; proposal?: Plan }
/** What was said in a conversation is not kept, and a file of its own (a recording, a clip) has a place of its own. */
export const KEPT_TOOLS = ['steps', 'goal', 'diff', 'graph'] as const satisfies Tool[]
type Kept = (typeof KEPT_TOOLS)[number]
const ROOM = 200_000 // of the 250,000 a draft may have

function read(tool: Kept): Made | undefined {
  try {
    const found = JSON.parse(draftOf('work.results.' + tool) || 'null') as Made | null
    if (!found || !Array.isArray(found.cards) || !found.cards.every(card => typeof card?.text === 'string' && typeof card.label === 'string' &&
      (card.rest === undefined || Array.isArray(card.rest)))) return
    const { cards, proposal } = found
    return { cards, ...(typeof proposal?.value === 'string' && typeof proposal.action === 'string' && { proposal }) }
  } catch { return }
}
export const lastResults = () => Object.fromEntries(KEPT_TOOLS.flatMap(tool => { const made = read(tool); return made ? [[tool, made]] : [] })) as Partial<Record<Tool, Made>>

export function keepResults(tool: Kept, made?: Made) {
  if (!made?.cards.length && !made?.proposal) return setDraft('work.results.' + tool, '')
  const text = JSON.stringify(made)
  // without what "Continue the answer" needs; results that are too large even so stay on this page only
  const small = text.length <= ROOM ? text : JSON.stringify({ ...made, cards: made.cards.map(({ step: _, rest: __, ...card }) => card) })
  setDraft('work.results.' + tool, small.length <= ROOM ? small : '')
}
