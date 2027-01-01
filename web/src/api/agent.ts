import { ApiError, json, request } from './client'
import { getStream, parseEventId, type SseEvent } from './sse'
import type { Place } from '../lib/editBlocks'

/** What the agent may do in the folder: only read, ask before every write, or write at once. The server enforces it. */
export type Rights = 'read' | 'ask' | 'allow'
export type RunStatus = 'planning' | 'plan' | 'working' | 'checking' | 'done' | 'stopped' | 'failed'

/** `unsure`: the goal is reached, and nothing says whether this task was done too. */
export interface AgentTask { title: string; state: 'open' | 'doing' | 'done'; unsure?: true }
export interface AgentStep {
  n: number; phase: 'plan' | 'work' | 'check'; tool: string; target: string; ok: boolean
  /** What came out, in one short sentence. */
  note: string | null
  /** The beginning of what the agent got to read. */
  result: string
  seconds: number; tokens: number; at: string
}
export interface AgentChange {
  id: number
  /** Counts up with every new version of the proposal: a decision names the version it is about. */
  rev: number
  kind: 'create' | 'edit' | 'delete' | 'rename'
  source: string | null; target: string | null
  state: 'proposed' | 'accepted' | 'written' | 'rejected' | 'stale'
  added: number; removed: number; binary: boolean
  error: string | null
  partial?: boolean
}
export interface AgentSkipped {
  path: string
  why: 'hidden' | 'secret' | 'binary' | 'too_big' | 'cloud' | 'link' | 'studio' | 'foreign' | 'skipped_dir' | 'denied' | 'name' | 'scan' | 'locked' | 'no_words' | 'broken'
}
/** How many files of a folder the agent can change, only read, or not read. `more`: not every file was looked at. */
export interface AgentFiles { change: number; read: number; none: number; more: boolean }

interface Head {
  id: string; created: string; ended: string | null; goal: string; status: RunStatus; rights: Rights
  folder: string; folder_shown: string; folder_name: string
  /** At work right now. */
  active: boolean
  steps_n: number
}
/** A run in the list. `open`: proposals that wait for a decision. */
export interface AgentRunHead extends Head { open: number; reached: boolean | null }
export interface AgentRun extends Head {
  plan_first: boolean; rounds_max: number; round: number
  plan: string; tasks: AgentTask[]
  tokens: number; read_tokens: number
  changes: AgentChange[]
  report: string
  check: { reached: boolean | null; reason: string; round: number } | null
  /** Why it ended before the goal was reached. */
  reason: string | null
  skipped: AgentSkipped[]
  /** That many more, whose names are not in `skipped`. */
  skipped_more: number
  /** What was in the folder at the start; null: a run of an earlier version. */
  files: AgentFiles | null
  /** How many of them the agent opened, and how many it can read. */
  opened: number
  readable: number
  waiting_wishes: number
  steps: AgentStep[]
  /** The events of this run go on here, from `seq`. null: it is not at work. */
  stream: string | null
  seq: number
}
/** What happens right now, at most once a second. */
export interface AgentLive { phase: 'writing' | 'waiting' | 'loading' | 'reading'; tokens?: number; tool?: string | null; target?: string; reason?: string | null; model?: string | null }
export interface AgentComment { change: number; line: number; side: 'new' | 'old'; text: string }
export interface AgentState {
  id: string; at: string; folder: string; folder_shown: string
  reason: { kind: 'accept' | 'allow' | 'back'; run?: string; goal?: string; to?: string | null }
  files: { path: string; kind: string; from?: string }[]
}
export interface AgentStateFile {
  path: string; before: string | null; after: string | null; changed: boolean; lost: boolean
  kind: 'create' | 'edit' | 'remove' | 'rename'; from?: string
}

/** From the server's event bus (state/studio.tsx): a run began, waits or ended; `status` "deleted": it is gone. */
export const AGENT_EVENT = 'studio:agent-run'
/** Opens the folder agent in the workspace, from the command palette or a notice. detail: a run to show. */
export const OPEN_AGENT_EVENT = 'studio:agent'
export const openAgent = (run?: string) => window.dispatchEvent(new CustomEvent(OPEN_AGENT_EVENT, { detail: run }))

const runs = '/api/agent/runs'
const of = (id: string) => `${runs}/${encodeURIComponent(id)}`
const post = (data: unknown): RequestInit => ({ method: 'POST', body: JSON.stringify(data) })

export const agentApi = {
  list: () => json<{ runs: AgentRunHead[]; rounds_max: number; steps_max: number; kept: number }>('/api/agent'),
  /** What the agent could do with the files in a folder. `names`: the first ones it cannot read. `run`: the folder is the one of this run, on its drive. */
  look: (path: string, run?: string, signal?: AbortSignal) => json<AgentFiles & { names: string[] }>(`/api/agent/folder?path=${encodeURIComponent(path)}${run ? `&run=${encodeURIComponent(run)}` : ''}`, { signal }),
  start: (body: { folder: string; run?: string; goal: string; rights: Rights; plan_first: boolean; rounds: number }) => json<AgentRun>(runs, post(body)),
  run: (id: string, signal?: AbortSignal) => json<AgentRun>(of(id), { signal }),
  remove: (id: string) => request(of(id), { method: 'DELETE' }),
  plan: (id: string, action: 'start' | 'discard', text: string) => json<AgentRun>(of(id) + '/plan', post({ action, text })),
  stop: (id: string) => json<AgentRun>(of(id) + '/stop', { method: 'POST' }),
  goOn: (id: string, text: string, comments: AgentComment[] = []) => json<AgentRun>(of(id) + '/continue', post({ text, comments })),
  change: (id: string, change: number) => json<{ id: number; rev: number; before: string | null; after: string | null }>(`${of(id)}/changes/${change}`),
  decide: (id: string, accept: boolean, changes: { id: number; rev: number; leave_out?: Place[] }[]) =>
    json<AgentRun>(of(id) + '/decide', post({ accept, changes })),
  states: async () => (await json<{ states: AgentState[] }>('/api/agent/states')).states,
  state: (id: string) => json<{ id: string; mark: string; files: AgentStateFile[] }>(`/api/agent/states/${encodeURIComponent(id)}`),
  restore: (id: string, mark: string, also: string[]) =>
    json<{ id: string | null; problems: Record<string, string> }>(`/api/agent/states/${encodeURIComponent(id)}/restore`, post({ mark, also })),
  dropStates: () => request('/api/agent/states', { method: 'DELETE' }),
}

/** A run after one more event of its stream. */
export function applyEvent(run: AgentRun, event: SseEvent): AgentRun {
  const seq = parseEventId(event.id)?.seq ?? run.seq
  if (event.event === 'step') {
    const step = event.data as AgentStep
    return run.steps.some(s => s.n === step.n) ? { ...run, seq } : { ...run, seq, steps: [...run.steps, step], steps_n: Math.max(run.steps_n, step.n) }
  }
  // the state comes without the steps, and never says where the stream goes on
  if (event.event === 'state') return { ...run, ...(event.data as Partial<AgentRun>), steps: run.steps, stream: run.stream, seq }
  return { ...run, seq }
}

const pause = (ms: number, signal: AbortSignal) => new Promise<void>(done => {
  const timer = window.setTimeout(done, ms)
  signal.addEventListener('abort', () => { window.clearTimeout(timer); done() }, { once: true })
})

/**
 * Shows a run and keeps it up to date until it rests: after a reload, a lost connection or a new wish it reads
 * the run again and follows the events from there. Resolves when the run is not at work, throws when it is gone.
 */
export async function followRun(id: string, signal: AbortSignal, show: (run: AgentRun) => void, live: (now: AgentLive | null) => void): Promise<void> {
  for (let tries = 0; !signal.aborted;) {
    let run: AgentRun
    try {
      run = await agentApi.run(id, signal)
    } catch (error) {
      if (signal.aborted) return
      if (error instanceof ApiError) throw error
      await pause(Math.min(1000 * 2 ** tries++, 15_000), signal) // Studio restarts, or the computer slept
      continue
    }
    if (signal.aborted) return
    show(run)
    if (!run.stream) return live(null)
    try {
      await getStream(`${of(id)}/events?stream=${encodeURIComponent(run.stream)}&after=${run.seq}`, event => {
        if (signal.aborted) return
        tries = 0
        if (event.event === 'live') live(event.data as AgentLive)
        else show(run = applyEvent(run, event))
      }, signal)
    } catch (error) {
      if (signal.aborted) return
      await pause(error instanceof ApiError ? 300 : Math.min(500 * 2 ** tries++, 15_000), signal)
    }
  }
}
