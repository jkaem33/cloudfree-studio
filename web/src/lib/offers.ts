import { useEffect, useRef } from 'react'
import type { MenuEntry } from '../components/ChatExtras'

/**
 * What the menus of an area offer right now: the chat, its last answer, the images. The command search runs the same
 * entries, so a function has one place and one state.
 */
export type Area = 'chat' | 'answer' | 'image'
const areas = new Map<Area, () => MenuEntry[]>()

/** An entry that does something, with the way to it. */
export interface Offer extends MenuEntry {
  /** The keys from the menu down to it. */
  path: string
  /** The name of the menu it is in, when it is not the first one. */
  menu?: string
}

/** null: this one offers nothing (an answer further up). */
export function useOffers(area: Area | null, entries: MenuEntry[]) {
  const ref = useRef(entries)
  ref.current = entries
  useEffect(() => (area ? putOffers(area, () => ref.current) : undefined), [area])
}
export function putOffers(area: Area, entries: () => MenuEntry[]) {
  areas.set(area, entries)
  return () => { if (areas.get(area) === entries) areas.delete(area) }
}

const leaves = (list: MenuEntry[], above?: Offer): Offer[] => list.flatMap((e) => {
  if (e.heading) return []
  const offer: Offer = { ...e, path: above ? `${above.path}/${e.key}` : e.key, disabled: e.disabled || above?.disabled,
    menu: above && typeof above.label === 'string' ? above.label : undefined }
  return e.items ? leaves(e.items, offer) : [offer]
})

export const offers = (area: Area) => leaves(areas.get(area)?.() ?? [])
export const offered = (area: Area, key: string) => offers(area).find((e) => e.key === key)
