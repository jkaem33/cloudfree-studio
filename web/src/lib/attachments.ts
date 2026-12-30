import { useEffect, useRef } from 'react'
import { draftOf, setDraft } from './drafts'

/**
 * Files attached to a message that is not sent yet. The server has them since they were attached; what is
 * kept here is which message they belong to, next to its text (drafts.ts). The server does not clean up
 * files that are named there (`drafted_ids` in workspace_state.py).
 */
type Kind = 'documents' | 'images' | 'chats'
type Kept<T> = { chat: string; value: T }

/** `files.documents.chat.new`; the name of the message comes last, `forgetChatDrafts` looks for it. */
const nameOf = (kind: Kind, chat: string) => `files.${kind}.${chat}`

/** What names a file on its chip. The other fields are plain values too; what is stored can come from a restored backup. */
const NAMED: Record<Kind, string[]> = { documents: ['id', 'name', 'kind'], images: ['id', 'name'], chats: ['id', 'title'] }
const usable = (kind: Kind, value: unknown) =>
  !!value && NAMED[kind].every((field) => typeof (value as Record<string, unknown>)[field] === 'string') &&
  Object.values(value).every((v) => v === null || typeof v !== 'object')

export function keptFiles<T extends { id: string }>(kind: Kind): Kept<T>[] {
  const found: Kept<T>[] = []
  try {
    const start = 'studio.text.' + nameOf(kind, '')
    for (const key of Object.keys(localStorage)) {
      if (!key.startsWith(start)) continue
      const chat = key.slice(start.length)
      const values: unknown = JSON.parse(draftOf(nameOf(kind, chat)))
      if (Array.isArray(values)) found.push(...(values as T[]).filter((v) => usable(kind, v)).map((value) => ({ chat, value })))
    }
  } catch {
    /* a blocked store or a broken entry: the message starts without files */
  }
  return found
}

/** Writes what is attached whenever it changes. Another window may have changed messages this one did not touch. */
export function useKeepFiles<T>(kind: Kind, files: Kept<T>[]) {
  const written = useRef<Map<string, string>>(undefined)
  useEffect(() => {
    const now = new Map<string, T[]>()
    for (const { chat, value } of files) now.set(chat, [...(now.get(chat) ?? []), value])
    const next = new Map([...now].map(([chat, values]) => [chat, JSON.stringify(values)]))
    const before = written.current
    written.current = next
    if (!before) return // the first time these are the stored ones
    for (const chat of new Set([...before.keys(), ...next.keys()]))
      if (before.get(chat) !== next.get(chat)) setDraft(nameOf(kind, chat), next.get(chat) ?? '')
  })
}
