/** The active project ("Arbeitsbereich"): kept in this browser, read when a chat or job is created. */
const KEY = 'studio.projekt'

/** Server events about projects (created, changed, chats or images moved), re-sent as a window event. */
export const PROJEKT_EVENT = 'studio:projekt'

export function storedProjekt(): string | null {
  try {
    const v = localStorage.getItem(KEY)
    return v && /^p-[0-9a-f]{10}$/.test(v) ? v : null
  } catch {
    return null
  }
}

export function storeProjekt(id: string | null) {
  try {
    if (id) localStorage.setItem(KEY, id)
    else localStorage.removeItem(KEY)
  } catch {
    /* private mode: the project stays for this tab only */
  }
}
