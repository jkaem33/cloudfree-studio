/** Requests of chat_flow.py and condense.py. */
import type { ChatContextInfo } from './types'
import { json } from './client'

/** A part of a chat the model reads as a short version. The messages themselves stay. */
export interface CondensedPart {
  id: string
  /** Ids of its first and last message. */
  first: string
  last: string
  text: string
  auto: boolean
  messages: number
  saved: number
  created_at?: string | null
}

export type FillKey =
  | 'instruction' | 'persona' | 'manner' | 'project' | 'notes' | 'summary' | 'skills' | 'tools' | 'connections'
  | 'condensed' | 'questions' | 'answers' | 'documents' | 'passages' | 'chats' | 'images'
export interface ChatFill extends ChatContextInfo {
  parts: { key: FillKey; tokens: number; count?: number; items?: { name: string; tokens: number }[] }[]
  free: number
  can_condense: boolean
}

const chat = (id: string) => `/api/chats/${encodeURIComponent(id)}`
type Condensed = { condensed: CondensedPart[]; context: ChatContextInfo }

export const flowApi = {
  fill: (id: string) => json<ChatFill>(`${chat(id)}/context`),
  correct: (id: string, part: string, text: string) =>
    json<Condensed>(`${chat(id)}/condensed/${encodeURIComponent(part)}`, { method: 'PUT', body: JSON.stringify({ text }) }),
  undo: (id: string, part: string) => json<Condensed>(`${chat(id)}/condensed/${encodeURIComponent(part)}`, { method: 'DELETE' }),
}
