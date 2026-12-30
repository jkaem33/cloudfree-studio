/** The chat surface on the server: bookmarks, archive, unseen answers, hints beside a chat, manners of answering. */
import { json } from './client'

export interface Bookmark {
  chat_id: string
  title: string
  archived: boolean
  temporary: boolean
  message_id: string
  /** The question before the answer, shortened. */
  question: string
  preview: string
  bookmarked_at: string
}

/** An own manner of answering: a name and an instruction. */
export interface Manner {
  id: string
  name: string
  text: string
}

/** "What am I missing?" for one answer. An empty text: nothing stands out. */
export interface AnswerCheck {
  state: 'running' | 'done' | 'failed'
  text?: string
  /** Asked for by the setting, not by a click. */
  auto?: boolean
  detail?: string
}

/** What the server says beside a chat. Never part of its history. */
export interface ChatHints {
  /** Next questions for the last answer. */
  follow_ups: string[]
  /** Where things stood, after a break. */
  recap: { text: string; at: string | null } | null
  /** By message id. */
  checks: Record<string, AnswerCheck>
}

const chat = (id: string) => `/api/chats/${encodeURIComponent(id)}`
const answer = (id: string, message: string) => `${chat(id)}/messages/${encodeURIComponent(message)}`
const send = (method: string, data?: unknown): RequestInit => ({ method, ...(data === undefined ? {} : { body: JSON.stringify(data) }) })

export const chatViewApi = {
  bookmarks: async () => (await json<{ bookmarks: Bookmark[] }>('/api/bookmarks')).bookmarks,
  bookmark: (id: string, message: string, on: boolean) =>
    json<{ message_id: string; bookmarked_at: string | null }>(`${answer(id, message)}/bookmark`, send('PUT', { on })),

  /** The person looks at this chat: its new answer is no longer new. */
  seen: (id: string) => json<unknown>(`${chat(id)}/seen`, send('POST')),
  archive: (id: string, archived: boolean) => json<unknown>(`${chat(id)}/archive`, send('PUT', { archived })),
  /** Archives every chat nobody wrote in for `days` days; `dryRun` only counts them. */
  archiveOlder: (days: number, dryRun: boolean) =>
    json<{ ids: string[]; count: number }>('/api/chats/archive/older', send('POST', { days, dry_run: dryRun })),
  archiveMany: (ids: string[], archived: boolean) => json<unknown>('/api/chats/archive/many', send('POST', { ids, archived })),

  hints: (id: string) => json<ChatHints>(`${chat(id)}/hints`),
  /** The person opened the chat (or came back to it): time for a recap. */
  opened: (id: string) => json<ChatHints>(`${chat(id)}/hints`, send('POST', { opened: true })),
  hideRecap: (id: string) => json<unknown>(`${chat(id)}/recap`, send('DELETE')),
  check: (id: string, message: string) => json<ChatHints>(`${answer(id, message)}/check`, send('POST')),
  dropCheck: (id: string, message: string) => json<unknown>(`${answer(id, message)}/check`, send('DELETE')),

  manners: async () => (await json<{ manners: Manner[] }>('/api/manners')).manners,
  createManner: (m: Omit<Manner, 'id'>) => json<Manner>('/api/manners', send('POST', m)),
  updateManner: (id: string, m: Partial<Omit<Manner, 'id'>>) => json<Manner>(`/api/manners/${encodeURIComponent(id)}`, send('PATCH', m)),
  deleteManner: (id: string) => json<unknown>(`/api/manners/${encodeURIComponent(id)}`, send('DELETE')),
  setManner: (id: string, manner: string | null) => json<unknown>(chat(id), send('PATCH', { manner })),
}
