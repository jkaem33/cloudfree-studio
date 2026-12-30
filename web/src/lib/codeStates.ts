/** Restore points of the code area: the texts before every accepted change. They live as long as the open files. */
import type { CodeFile } from './codeFiles'

export interface CodeState {
  id: number
  at: string
  /** What the person had asked for, or a going back to the state of `back`. */
  task: string
  back?: string
  /** Texts before the change. */
  files: { name: string; text: string }[]
}

const KEPT = 50
const KEPT_CHARS = 20_000_000

export function addState(states: CodeState[], state: Omit<CodeState, 'id'>): CodeState[] {
  const next = [...states, { ...state, id: (states.at(-1)?.id ?? 0) + 1 }].slice(-KEPT)
  const size = (rows: CodeState[]) => rows.reduce((sum, row) => sum + row.files.reduce((n, f) => n + f.text.length, 0), 0)
  while (next.length > 1 && size(next) > KEPT_CHARS) next.shift()
  return next
}

/** What going back to the state before `id` changes in the open files. */
export function before(states: CodeState[], id: number, files: CodeFile[]): { name: string; before: string; after: string }[] {
  const first = new Map<string, string>()
  for (const state of states) if (state.id >= id) for (const f of state.files) if (!first.has(f.name)) first.set(f.name, f.text)
  return files.flatMap(f => {
    const text = first.get(f.name)
    return text === undefined || text === f.text ? [] : [{ name: f.name, before: f.text, after: text }]
  })
}
