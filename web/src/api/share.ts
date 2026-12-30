/** Skills as files and from a chat (server: skills_api.py), chats from other apps (chat_import_api.py), slides (pptx_text.py). */
import { json } from './client'

export interface SkillText {
  name: string
  when: string
  text: string
}

/** What has to be changed before a skill of a file can be saved. */
export type SkillProblem = 'name' | 'when' | 'text' | 'name_long' | 'when_long' | 'text_long'
export interface SkillDraft extends SkillText {
  problems: SkillProblem[]
}
export interface SkillFile {
  skills: (SkillDraft & { source: string })[]
  /** Other files of the archive, not used: the first names, and how many. */
  left_out: string[]
  left_out_count: number
}

export interface SkillUse {
  /** Fetched by the chat model, chosen by hand. */
  model: number
  hand: number
  last: string | null
  /** Counted since then. */
  since: string | null
}
export interface SkillUsage {
  skills: Record<string, SkillUse>
  /** What the names cost in every chat. */
  tokens: number
}

export interface SlideParagraph {
  text: string
  level: number
  bullet: boolean
}
export interface Slide {
  n: number
  title: string
  blocks: (SlideParagraph | { rows: string[][] })[]
  pictures: number
  notes: string
  /** Skipped when the presentation is shown. */
  hidden?: boolean
}
export interface Slides {
  slides: Slide[]
  /** Of the file; more than are listed when it is very long. */
  total: number
}

export type ImportSource = 'chatgpt' | 'claude' | 'studio' | 'file'
export type ImportStatus = 'new' | 'here' | 'newer' | 'changed' | 'deleted'
export type SkipReason = 'empty' | 'big' | 'broken' | 'unknown' | 'double' | 'many'
export interface ImportChat {
  key: string
  source: ImportSource
  title: string
  created_at: string | null
  updated_at: string | null
  messages: number
  /** Pictures and files that are only named. */
  attachments: number
  status: ImportStatus
}
export interface ChatImportJob {
  id: string
  name: string
  state: 'reading' | 'ready' | 'importing' | 'done' | 'failed'
  progress: number
  error: string | null
  /** `replaced`: how many of `updated` have their earlier state in the trash of the chats. */
  result: { imported: number; updated: number; replaced?: number; left: number; failed: number; first: string | null } | null
  chats?: ImportChat[]
  skipped?: { reason: SkipReason; count: number; titles: string[] }[]
  others?: number
  other_names?: string[]
}

const RAW = { 'Content-Type': 'application/octet-stream' }

export const shareApi = {
  readSkillFile: (file: File) => json<SkillFile>(`/api/skills/import?name=${encodeURIComponent(file.name)}`, { method: 'POST', body: file, headers: RAW }),
  skillUsage: () => json<SkillUsage>('/api/skills/usage'),
  resetSkillUsage: (id?: string) => json<SkillUsage>('/api/skills/usage/reset', { method: 'POST', body: JSON.stringify(id ? { id } : {}) }),

  slides: (url: string) => json<Slides>(url),

  /** Copies the export to the server, which starts to read it. */
  sendExport: (file: File, signal: AbortSignal) => json<ChatImportJob>(`/api/chat-import?name=${encodeURIComponent(file.name)}`, { method: 'POST', body: file, headers: RAW, signal }),
  chatImport: (id: string) => json<ChatImportJob>(`/api/chat-import/${id}`),
  takeChats: (id: string, keys: string[]) => json<ChatImportJob>(`/api/chat-import/${id}`, { method: 'POST', body: JSON.stringify({ keys }) }),
  discardImport: (id: string) => json<void>(`/api/chat-import/${id}`, { method: 'DELETE' }),
}

/** One skill as SKILL.md, without an id all as .zip. */
export const skillExportUrl = (id?: string) => `/api/skills/${id ? `${encodeURIComponent(id)}/` : ''}export`
