/** Files and earlier chats for a question (@), research in the folders, and notes the model suggests (server: sources.py, chat_sources.py, research.py, note_tool.py). */
import { ApiError, json } from './client'
import type { ChatDocument, KnowledgePassage, Note } from './types'

/** A file of a shared folder, as the @ list shows it. */
export interface SourceFile {
  /** Id of the shared folder. */
  folder: string
  /** Path inside it. */
  path: string
  name: string
  /** With the name of the folder in front ("Documents/Contracts/lease.pdf"). */
  rel: string
  size: number
  /** Only in iCloud: not on this computer, so it cannot be read. */
  cloud: boolean
}

export interface SourceChat {
  id: string
  title: string
  updated_at: string
}

export interface SourceHits {
  files: SourceFile[]
  chats: SourceChat[]
  /** Is any folder shared? */
  folders: boolean
  /** Hits that are not shown. */
  more: { files: number; chats: number }
  /** Studio is still looking through the folders. */
  reading: boolean
  /** false: in Enterprise nothing outside its volume is read. */
  available: boolean
}

/** An earlier chat that went along with a question. */
export interface ChatSource {
  id: string
  title: string
  date?: string | null
  /** Only its best and latest parts fit. */
  truncated?: boolean
}

export interface NoteSuggestion {
  id: string
  text: string
  state: 'open' | 'saved' | 'refused'
}

/** What happens to notes that say something else: `ask` first (`knownNotes`), or take the place of these. Neither: stand beside them. */
export interface NoteChoice {
  ask?: boolean
  replaces?: string[]
}

/** The notes the person has to decide about before this one is saved, or null for any other error. */
export const knownNotes = (err: unknown): Note[] | null =>
  err instanceof ApiError && err.code === 'note_known' && Array.isArray(err.data?.notes) ? (err.data.notes as Note[]) : null

export interface ResearchQuestion {
  text: string
  round: number
  /** Passages found for it; null: not searched yet. */
  found: number | null
}

/** The whole state of a research, in every event and on the question afterwards. */
export interface ResearchState {
  state: 'running' | 'done' | 'stopped'
  /** Only while it runs. */
  step?: 'plan' | 'search' | 'read' | 'write'
  round?: number
  rounds: number
  questions: ResearchQuestion[]
  /** Different passages, and the files they come from. */
  found: number
  files: number
  /** What the model wrote down, with its sources [W1] … */
  notes: string
  /** What the folders did not answer. */
  open: string[]
  seconds?: number
}

const send = (method: string, data?: unknown): RequestInit => ({ method, ...(data === undefined ? {} : { body: JSON.stringify(data) }) })

/** The file a passage comes from, like a `documentUrl`: `part` is `/original`, `/text`, `/tabellen` or `/slides`. */
export const passageUrl = (p: Pick<KnowledgePassage, 'folder' | 'path' | 'pfad'>, part = '') =>
  `/api/sources/view${part}?${new URLSearchParams({ folder: p.folder ?? '', path: p.path ?? '', pfad: p.pfad })}`

export const sourcesApi = {
  /** Is the file of a passage still there, and can the page draw it (`original`)? */
  passageFile: (p: KnowledgePassage) => json<Pick<ChatDocument, 'name' | 'kind' | 'size' | 'original' | 'text_only'>>(passageUrl(p)),
  search: (q: string, chatId: string | null, signal?: AbortSignal) =>
    json<SourceHits>(`/api/sources/search?${new URLSearchParams({ q, ...(chatId ? { chat_id: chatId } : {}) })}`, { signal }),
  /** The server reads the file from its folder and keeps the text like that of an uploaded document. */
  readFile: (file: Pick<SourceFile, 'folder' | 'path'>, signal?: AbortSignal) =>
    json<ChatDocument>('/api/sources/files', { ...send('POST', { folder: file.folder, path: file.path }), signal }),
  /** The same for a scanned PDF: its text is recognized first. `id`: the progress events carry it. */
  readScan: (file: Pick<SourceFile, 'folder' | 'path'>, id: string, signal?: AbortSignal) =>
    json<ChatDocument>('/api/sources/files', { ...send('POST', { folder: file.folder, path: file.path, scan: true, id }), signal }),

  addNote: (text: string, projektId: string | null, choice: NoteChoice) =>
    json<Note>('/api/notizen', send('POST', { text, projekt_id: projektId, ...choice })),
  /** Back to what the note replaced; its text of now is then the earlier one. */
  restoreNote: (id: string) => json<Note>(`/api/notizen/${encodeURIComponent(id)}/restore`, { method: 'POST' }),
  updateNote: (id: string, text: string, projektId: string | null) =>
    json<Note>(`/api/notizen/${encodeURIComponent(id)}`, send('PATCH', { text, projekt_id: projektId })),
  /** `withNotes`: its notes go too; otherwise they count in every chat from then on. */
  deleteProjekt: (id: string, withNotes: boolean) =>
    json<unknown>(`/api/projekte/${encodeURIComponent(id)}${withNotes ? '?notes=delete' : ''}`, { method: 'DELETE' }),
  /** "Remember" or "No" for a note the model suggested. */
  decideNote: (chatId: string, id: string, decision: ({ action: 'save'; text: string; projekt_id: string | null } & NoteChoice) | { action: 'refuse' }) =>
    json<{ note: Note | null; note_suggestions: NoteSuggestion[] }>(
      `/api/chats/${encodeURIComponent(chatId)}/note-suggestions/${encodeURIComponent(id)}`, send('POST', decision)),
}
