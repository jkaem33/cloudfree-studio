import { useCallback, useSyncExternalStore } from 'react'
import { markUnsaved } from './unsaved'

/**
 * Text a person typed and has not sent or saved yet. It survives a reload, a quit and a change of the
 * mode. Every text has a name and lives in localStorage as `studio.text.<name>`; persist.ts keeps all
 * of them with the Studio data. A text that does not fit stays on the page and counts as unsaved.
 */
const PREFIX = 'studio.text.'
/** Well above what a message or a step may have. Larger texts would fill the browser's store. */
const MAX = 250_000

/** What fields on this page show, and texts that could not be stored. */
const texts = new Map<string, string>()
const unstored = new Set<string>()
const fields = new Map<string, Set<() => void>>()

/** The unsent message of a new temporary chat. */
export const TEMPORARY_DRAFT = 'chat.temporary'
/** Messages of temporary chats: they stay on this page and are written nowhere. */
const pageOnly = new Set([TEMPORARY_DRAFT])
/** What belongs to a message besides its text (attachments.ts): files, and earlier chats as sources. */
const ATTACHED = ['files.documents.', 'files.images.', 'files.chats.']
/** `queue.`: files of messages that wait in the chat (state/queue.ts); `from.`: see `quotedIn`. */
const ofMessage = (name: string) => name.replace(/^((files|queue)\.(documents|images|chats)|from)\./, '')
/** Is anything written or attached there? */
export const hasDraft = (message: string) => ['', ...ATTACHED].some((kind) => !!draftOf(kind + message))
/** A message of a temporary chat: nothing about it is stored. */
export const staysHere = (name: string) => pageOnly.has(ofMessage(name))

/** `on`: the unsent message of this chat is not stored. Off: it is from now on ("Keep this chat"). */
export function keepOnPage(chat: string, on: boolean) {
  const message = chatDraft(chat)
  if (pageOnly.has(message) === on) return
  const names = ['', ...ATTACHED].map((kind) => kind + message)
  const now = names.map(draftOf)
  if (on) pageOnly.add(message)
  else pageOnly.delete(message)
  names.forEach((name, i) => {
    if (on) removeStored(name)
    setDraft(name, now[i])
  })
}

function removeStored(name: string) {
  try {
    localStorage.removeItem(PREFIX + name)
  } catch {
    /* this browser blocks its store */
  }
}

export function draftOf(name: string): string {
  const text = texts.get(name)
  if (text !== undefined) return text
  try {
    return localStorage.getItem(PREFIX + name) ?? ''
  } catch {
    return '' // this browser blocks its store
  }
}

/** Also works for a text no field shows right now, such as the message of another chat. */
export function setDraft(name: string, next: string | ((now: string) => string)) {
  const text = typeof next === 'function' ? next(draftOf(name)) : next
  unstored.delete(name)
  if (staysHere(name)) {
    if (text) texts.set(name, text)
    else texts.delete(name)
    fields.get(name)?.forEach((show) => show())
    return
  }
  try {
    if (!text) localStorage.removeItem(PREFIX + name)
    else if (text.length > MAX) unstored.add(name)
    else localStorage.setItem(PREFIX + name, text)
  } catch {
    if (text) unstored.add(name) // the browser's store is full
  }
  markUnsaved('text:' + name, unstored.has(name))
  if (fields.has(name) || unstored.has(name)) texts.set(name, text)
  else texts.delete(name)
  fields.get(name)?.forEach((show) => show())
}

/** Like useState for a text. The setter stays with its name: it writes there even when the field moved on. */
export function useDraft(name: string) {
  const subscribe = useCallback((show: () => void) => {
    texts.set(name, draftOf(name))
    const shown = fields.get(name) ?? new Set()
    fields.set(name, shown.add(show))
    return () => {
      shown.delete(show)
      if (shown.size) return
      fields.delete(name)
      if (!unstored.has(name) && !staysHere(name)) texts.delete(name)
    }
  }, [name])
  const text = useSyncExternalStore(subscribe, () => draftOf(name))
  const set = useCallback((next: string | ((now: string) => string)) => setDraft(name, next), [name])
  return [text, set] as const
}

/** The unsent message of a chat; null: of the new chat. */
export const chatDraft = (id: string | null) => 'chat.' + (id ?? 'new')

/** Takes the unsent message of a chat that is being deleted, with its files; the answer puts it back ("Undo"). */
export function leaveDraft(id: string): () => void {
  const names = ['', ...ATTACHED].map((kind) => kind + chatDraft(id))
  const were = names.map(draftOf)
  for (const name of names) setDraft(name, '')
  return () => names.forEach((name, i) => were[i] && setDraft(name, were[i]))
}

/**
 * Chats the unsent message of a new chat quotes. They go to the server with it: text from a document or a
 * program that stands in one of them stays foreign text in the new chat.
 */
export const quotedIn = (message: string) => draftOf(`from.${message}`).split(' ').filter(Boolean)
export const setQuoted = (message: string, chats: string[]) => setDraft(`from.${message}`, [...new Set(chats)].join(' '))

/** Another chat goes on with the message, for example the one that was just created for it. */
export function moveDraft(from: string, to: string) {
  const text = draftOf(from)
  if (!text) return
  const quotes = quotedIn(from)
  if (quotes.length) {
    setQuoted(from, [])
    // a chat that exists already has them
    if (to === chatDraft(null) || to === TEMPORARY_DRAFT) setQuoted(to, [...quotedIn(to), ...quotes])
  }
  setDraft(from, '')
  setDraft(to, (now) => (now ? `${text}\n${now}` : text))
}

/**
 * For text that arrives late, such as a dictation: it goes into the text it was started for, also when that
 * one moved to another name since (the new chat became a real one while the recording was running).
 */
export function draftWriter(name: string) {
  let to = name
  return {
    write: (change: (now: string) => string) => setDraft(to, change),
    follow: (next: string) => { to = next },
  }
}

/** Chats can also be deleted in another window or by a restore: their messages go as well. */
export function forgetChatDrafts(exists: (id: string) => boolean) {
  try {
    for (const key of Object.keys(localStorage)) {
      const name = key.startsWith(PREFIX) ? key.slice(PREFIX.length) : ''
      const chat = ofMessage(name)
      if (chat.startsWith('chat.') && chat !== chatDraft(null) && !exists(chat.slice(5))) setDraft(name, '')
    }
  } catch {
    /* this browser blocks its store */
  }
}
