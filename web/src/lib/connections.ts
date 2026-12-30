import { request } from '../api/client'

/** One call of a connected program in an answer (connections.py). */
export interface ConnectionCall {
  id: string
  server_name: string
  tool: string
  title?: string
  arguments: Record<string, unknown>
  state: 'waiting' | 'running' | 'done' | 'failed' | 'denied' | 'expired' | 'stopped'
  /** What came back, as the model got it, or why it did not run. */
  result?: string | null
  seconds?: number
  /** Ran without a click, as the person set it for this tool. */
  unasked?: boolean
  /** Only while the answer is written: where the click goes. */
  chat_id?: string
}

export interface ConnectionTool {
  name: string
  title: string
  description: string
  enabled: boolean
  allow: boolean
  /** New or different since the person last touched its switches. */
  changed: boolean
  tokens: number
  arguments: string[]
}

export interface Connection {
  id: string
  name: string
  kind: 'stdio' | 'http'
  command: string
  args: string[]
  url: string
  /** Only the names: the values never leave the server. */
  env: string[]
  headers: string[]
  state: 'stopped' | 'starting' | 'running' | 'failed'
  error: string | null
  output: string[]
  tools: ConnectionTool[]
  tokens: number
  seen_at: string | null
}

export interface ConnectionsView {
  available: boolean
  enabled: boolean
  servers: Connection[]
  limits: { servers: number; calls: number; ask_seconds: number; call_seconds: number; idle_seconds: number }
  tested?: { seconds: number; tools: number } | null
}

export interface ConnectionInput {
  name: string
  kind: Connection['kind']
  command: string
  args: string[]
  url: string
  /** null keeps the stored value. */
  env: Record<string, string | null>
  headers: Record<string, string | null>
}

/** What a chat may choose from. `seen`: its tools are known, it was started once. */
export interface ChatConnection { id: string; name: string; on: boolean; tools: number; seen: boolean }

const BASE = '/api/connections'
const chatPath = (chat: string, rest: string) => `/api/chats/${encodeURIComponent(chat)}/${rest}`
const server = (id: string, rest = '') => `${BASE}/servers/${encodeURIComponent(id)}${rest}`

async function json<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  return (await request(path, { method, ...(body !== undefined && { body: JSON.stringify(body) }) })).json() as Promise<T>
}

export const connectionsApi = {
  view: () => json<ConnectionsView>(BASE),
  enable: (enabled: boolean) => json<ConnectionsView>(BASE, 'PATCH', { enabled }),
  add: (body: ConnectionInput) => json<ConnectionsView>(`${BASE}/servers`, 'POST', body),
  paste: (text: string) => json<{ added: string[]; refused: { name: string; why: string }[]; view: ConnectionsView }>(`${BASE}/import`, 'POST', { text }),
  change: (id: string, body: ConnectionInput) => json<ConnectionsView>(server(id), 'PUT', body),
  remove: (id: string) => json<ConnectionsView>(server(id), 'DELETE'),
  run: (id: string, action: 'start' | 'stop' | 'test') => json<ConnectionsView>(server(id, `/${action}`), 'POST'),
  tool: (id: string, name: string, change: { enabled?: boolean; allow?: boolean }) => json<ConnectionsView>(server(id, '/tool'), 'PATCH', { name, ...change }),
  chat: (chat: string) => json<{ servers: ChatConnection[] }>(chatPath(chat, 'connections')),
  choose: (chat: string, servers: string[]) => json<{ servers: ChatConnection[] }>(chatPath(chat, 'connections'), 'PUT', { servers }),
  answer: (chat: string, call: string, allow: boolean) => json<{ ok: boolean }>(chatPath(chat, `calls/${encodeURIComponent(call)}`), 'POST', { allow }),
}

// ---- a new chat has no place on the server yet ----
let draft: string[] = []
export const draftConnections = () => draft
export const setDraftConnections = (ids: string[]) => { draft = ids }

/** The new chat takes over what was chosen before its first message. Without it, the chat has no programs. */
export async function handOverConnections(chat: string) {
  const ids = draft
  draft = []
  if (ids.length) await connectionsApi.choose(chat, ids).catch(() => undefined)
}

// ---- in an answer ----
/** An answer with a new or changed call (`call` event). */
export function withCall<M extends { calls?: ConnectionCall[] }>(message: M, data: unknown): M {
  const call = data as ConnectionCall | null
  if (!call || typeof call.id !== 'string') return message
  const calls = message.calls ?? []
  return { ...message, calls: calls.some((c) => c.id === call.id) ? calls.map((c) => (c.id === call.id ? call : c)) : [...calls, call] }
}

export const callOpen = (call: ConnectionCall) => call.state === 'waiting' || call.state === 'running'

/** Signs that turn or hide text become readable: what stands on a card is what runs. */
export const plain = (text: string) =>
  // eslint-disable-next-line no-control-regex
  text.replace(/[\u0000-\u0008\u000b-\u001f\u007f\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]/g, (c) => `\\u${c.charCodeAt(0).toString(16).padStart(4, '0')}`)
