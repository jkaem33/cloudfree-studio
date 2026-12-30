/** Opens "Take over chats" from the settings and from the chat list; App.tsx shows it once (ChatImport.tsx). */
import type { ChatImportJob, ImportChat } from '../api/share'
import type { Status } from '../api/types'

let open = false
const listeners = new Set<() => void>()

export const importOpen = {
  get: () => open,
  subscribe: (listener: () => void) => {
    listeners.add(listener)
    return () => void listeners.delete(listener)
  },
  set: (next: boolean) => {
    open = next
    for (const listener of listeners) listener()
  },
}

/** The strict profile of Enterprise takes no foreign chats: no way to them either (the server refuses it). */
export const importOffered = (status: Status | null | undefined) =>
  !(status?.protection?.mode === 'enterprise' && status.protection.profile === 'high')

/** Here already, unchanged or continued by the person: taking it over would do nothing. */
export const canTake = (c: ImportChat) => c.status !== 'here' && c.status !== 'changed'

/** Chosen at first. What was deleted here on purpose does not come back by itself. */
export const firstChoice = (job: ChatImportJob) => new Set((job.chats ?? []).filter((c) => c.status === 'new' || c.status === 'newer').map((c) => c.key))

/** The oldest and the newest date of the chats that have one. */
export function dateRange(chats: ImportChat[]): [string, string] | null {
  const all = chats.flatMap((c) => c.updated_at ?? c.created_at ?? []).sort()
  return all.length ? [all[0], all[all.length - 1]] : null
}
