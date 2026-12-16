import type { Chat, ChatDocument, ChatDocumentFull, ChatSummary, SearchResponse, Diagnose, ImagePage, Job, LaterMode, LlmStatus, NewJob, Note, Persona, SecurityStatus, Status, StudioImage, SystemPrompt } from './types'

/** Server answered with an error status. `detail` is the German text from the server. */
export class ApiError extends Error {
  status: number
  constructor(status: number, detail: string) {
    super(detail)
    this.status = status
  }
}

/** The server could not be reached at all. */
export class OfflineError extends Error {
  constructor() {
    super('Studio-Server nicht erreichbar. Läuft ./start.sh auf dem Mac?')
  }
}

function fallbackDetail(status: number): string {
  if (status === 403 || status === 421) return 'Studio ist nur auf diesem Mac unter localhost erreichbar.'
  if (status === 404) return 'Nicht gefunden.'
  if (status >= 500) return 'Der Server hat einen Fehler gemeldet.'
  return `Anfrage fehlgeschlagen (${status}).`
}

async function readDetail(res: Response): Promise<string> {
  try {
    const body = await res.json()
    if (body && typeof body.detail === 'string') return body.detail
    if (body && Array.isArray(body.detail) && body.detail[0]?.msg) return String(body.detail[0].msg)
  } catch {
    /* body was not JSON */
  }
  return fallbackDetail(res.status)
}

export async function request(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers)
  if (init.body && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json')
  let res: Response
  try {
    res = await fetch(path, { credentials: 'same-origin', ...init, headers })
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') throw err
    throw new OfflineError()
  }
  // Vite's dev proxy answers 502/503/504 when the backend is down.
  if ((res.status === 502 || res.status === 503 || res.status === 504) && !res.headers.get('content-type')?.includes('json')) {
    throw new OfflineError()
  }
  if (!res.ok) throw new ApiError(res.status, await readDetail(res))
  return res
}

async function json<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await request(path, init)
  if (res.status === 204) return undefined as T
  const text = await res.text()
  return (text ? JSON.parse(text) : undefined) as T
}

function body(data: unknown): RequestInit {
  return { method: 'POST', body: JSON.stringify(data) }
}

function unwrapList<T>(data: unknown, key: string): T[] {
  if (Array.isArray(data)) return data as T[]
  if (data && typeof data === 'object' && Array.isArray((data as Record<string, unknown>)[key])) {
    return (data as Record<string, T[]>)[key]
  }
  if (data && typeof data === 'object' && Array.isArray((data as Record<string, unknown>).items)) {
    return (data as Record<string, T[]>).items
  }
  return []
}

export const api = {
  status: () => json<Status>('/api/status'),
  /** Frees Qwen's memory now. Answers status.llm; 409 while Qwen is busy (German detail). */
  unloadLlm: () => json<LlmStatus>('/api/llm/unload', { method: 'POST' }),
  /** Local-only checks: loopback bind, network self-test, engine and model checksums. */
  security: () => json<SecurityStatus>('/api/sicherheit'),
  /** Recompute every model checksum in the background (202; 409 while one runs). */
  verifyModels: () => json<SecurityStatus>('/api/sicherheit/modelle/pruefen', { method: 'POST' }),
  /** Accept the current model files as the new reference (after an intended replacement). */
  acceptModels: () => json<SecurityStatus>('/api/sicherheit/modelle/uebernehmen', { method: 'POST' }),

  /** Versions, measurements, recent errors, disk usage (no prompts, no chat text). */
  diagnose: () => json<Diagnose>('/api/diagnose'),

  chats: async () => unwrapList<ChatSummary>(await json('/api/chats'), 'chats'),
  createChat: (personaId?: string | null) => json<Chat>('/api/chats', body(personaId ? { persona_id: personaId } : {})),
  /** Persona for this chat; null = Standard. */
  setChatPersona: (id: string, personaId: string | null) =>
    json<Chat>(`/api/chats/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify({ persona_id: personaId }) }),

  systemPrompt: () => json<SystemPrompt>('/api/grundanweisung'),
  /** Empty text = back to the default. */
  saveSystemPrompt: (text: string) => json<SystemPrompt>('/api/grundanweisung', { method: 'PUT', body: JSON.stringify({ text }) }),
  personas: async () => (await json<{ personas: Persona[] }>('/api/personas')).personas,
  createPersona: (p: Omit<Persona, 'id'>) => json<Persona>('/api/personas', body(p)),
  updatePersona: (id: string, p: Partial<Omit<Persona, 'id'>>) =>
    json<Persona>(`/api/personas/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify(p) }),
  deletePersona: (id: string) => json<unknown>(`/api/personas/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  notes: async () => (await json<{ notizen: Note[] }>('/api/notizen')).notizen,
  addNote: (text: string) => json<Note>('/api/notizen', body({ text })),
  updateNote: (id: string, text: string) =>
    json<Note>(`/api/notizen/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify({ text }) }),
  deleteNote: (id: string) => json<unknown>(`/api/notizen/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  chat: (id: string) => json<Chat>(`/api/chats/${encodeURIComponent(id)}`),
  renameChat: (id: string, title: string) =>
    json<Chat>(`/api/chats/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify({ title }) }),
  deleteChat: (id: string) => json<unknown>(`/api/chats/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  /** Pin to "Angeheftet" or unpin; does not change the chat's date. */
  pinChat: (id: string, pinned: boolean) =>
    json<Chat>(`/api/chats/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify({ pinned }) }),
  /** Full text over titles, messages and attached documents of all chats. */
  searchChats: (q: string, signal?: AbortSignal) =>
    json<SearchResponse>(`/api/chats/suche?${new URLSearchParams({ q })}`, { signal }),
  /** Upload a PDF, TXT or MD; the server extracts the text and keeps only that until it is sent. */
  uploadDocument: (file: File, signal?: AbortSignal) =>
    json<ChatDocument>(`/api/dokumente?${new URLSearchParams({ name: file.name })}`, {
      method: 'POST',
      body: file,
      signal,
      headers: { 'Content-Type': file.type || 'application/octet-stream' },
    }),
  /** Attached but not sent: drop it again. */
  discardDocument: (id: string) => json<unknown>(`/api/dokumente/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  /** A sent document with the text of its pages (for the page view). */
  chatDocument: (chatId: string, docId: string) =>
    json<ChatDocumentFull>(`/api/chats/${encodeURIComponent(chatId)}/dokumente/${encodeURIComponent(docId)}`),
  stopChat: (id: string) => json<unknown>(`/api/chats/${encodeURIComponent(id)}/stop`, { method: 'POST' }),

  jobs: async () => unwrapList<Job>(await json('/api/jobs'), 'jobs'),
  createJob: (job: NewJob) => json<Job>('/api/jobs', body(job)),
  /** Returns the job as the server left it: normally 'abgebrochen'; 409 if it had already finished. */
  cancelJob: (id: string) => json<Job>(`/api/jobs/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  finalFromJob: (id: string, spaeter?: LaterMode | null) =>
    json<Job>(`/api/jobs/${encodeURIComponent(id)}/final`, spaeter ? body({ spaeter }) : { method: 'POST' }),
  /** Später rechnen on or off for a waiting job (409 once it started). */
  setJobLater: (id: string, spaeter: LaterMode | null) =>
    json<Job>(`/api/jobs/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify({ spaeter }) }),

  images: async (cursor: string | null, limit = 40): Promise<ImagePage> => {
    const q = new URLSearchParams({ limit: String(limit) })
    if (cursor) q.set('cursor', cursor)
    const data = await json<unknown>(`/api/images?${q}`)
    const images = unwrapList<StudioImage>(data, 'images')
    const obj = (data && !Array.isArray(data) ? data : {}) as Record<string, unknown>
    const next = (obj.next_cursor ?? obj.cursor ?? null) as string | null
    const total = typeof obj.total === 'number' ? obj.total : undefined
    return { images, next_cursor: next, total }
  },
  image: (id: string) => json<StudioImage>(`/api/images/${encodeURIComponent(id)}`),
  deleteImage: (id: string) => json<unknown>(`/api/images/${encodeURIComponent(id)}`, { method: 'DELETE' }),
}

/** Download link for the export archive (streamed ZIP, never secrets). */
export function exportUrl(opts: { chats: boolean; bilder: boolean }): string {
  const q = new URLSearchParams()
  if (!opts.chats) q.set('chats', 'false')
  if (!opts.bilder) q.set('bilder', 'false')
  const s = q.toString()
  return s ? `/api/export?${s}` : '/api/export'
}

export function imageUrl(img: Pick<StudioImage, 'url' | 'file' | 'filename' | 'id'>): string {
  if (img.url) return img.url
  if (img.file) return `/media/${encodeURIComponent(img.file)}`
  if (img.filename) return `/media/${encodeURIComponent(img.filename)}`
  return `/media/${encodeURIComponent(img.id)}.png`
}

/** Small WebP preview (max. 512 px) for grids and lists. The viewer and downloads use imageUrl. */
export function imageThumbUrl(img: Pick<StudioImage, 'url' | 'file' | 'filename' | 'id' | 'thumb_url'>): string {
  if (img.thumb_url) return img.thumb_url
  const file = img.file ?? img.filename
  if (file) return `/media/vorschau/${encodeURIComponent(file)}`
  return imageUrl(img)
}

export function imageSeconds(img: StudioImage): number | null {
  return img.seconds ?? img.duration_seconds ?? null
}
