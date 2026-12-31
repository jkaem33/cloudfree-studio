import { useEffect, useRef } from 'react'
import type { MenuEntry } from '../components/ChatExtras'

/**
 * What the menus of an area offer right now. The command search runs the same entries, so a function has one place
 * and one state. An entry is known by its key.
 */
type Area = 'chat' | 'image'
const areas = new Map<Area, () => MenuEntry[]>()

export function useOffers(area: Area, entries: MenuEntry[]) {
  const ref = useRef(entries)
  ref.current = entries
  useEffect(() => putOffers(area, () => ref.current), [area])
}
export function putOffers(area: Area, entries: () => MenuEntry[]) {
  areas.set(area, entries)
  return () => { areas.delete(area) }
}

const leaves = (list: MenuEntry[], off = false): MenuEntry[] =>
  list.flatMap((e) => (e.heading ? [] : e.items ? leaves(e.items, off || e.disabled) : [off ? { ...e, disabled: true } : e]))

export const offered = (area: Area, key: string): MenuEntry | undefined => leaves(areas.get(area)?.() ?? []).find((e) => e.key === key)
