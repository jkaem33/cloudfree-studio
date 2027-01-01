import { useCallback, useEffect, useEffectEvent, useRef, useState, type RefObject } from 'react'
import { t } from '../i18n'
import { calm } from '../lib/chatView'
import { sectionTitle } from '../lib/settingsSearch'
import { PLACES, type Place } from '../lib/settingsPlaces'
import { inAddress } from '../lib/workspaceAddress'
import { SETTINGS_PLACE_EVENT } from '../state/more'

const SCROLL_KEYS = ['PageUp', 'PageDown', 'ArrowUp', 'ArrowDown', 'Home', 'End', ' ', 'Tab']

const named = (title: string) => (PLACES as readonly Place[]).find((p) => t(p.title) === title)
const inHash = () => (PLACES as readonly Place[]).find((p) => location.hash === `#${p.id}`)
const sections = (root: HTMLElement) => [...root.querySelectorAll<HTMLElement>('.set-sec:not([hidden])')]

function keep(hash: string) {
  if (!inAddress() && location.hash !== hash) history.replaceState(history.state, '', location.pathname + location.search + hash)
}

function inView(root: HTMLElement): Place | undefined {
  const scroller = root.parentElement!
  // in a closed fold a section has no place on the page
  const seen = sections(root).filter((s) => !s.closest('details:not([open])'))
  const top = scroller.getBoundingClientRect().top + 120
  // the section under the upper edge; at the very end it is the last one
  const atEnd = scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 4
  const passed = scroller.scrollTop ? seen.filter((s) => atEnd || s.getBoundingClientRect().top <= top) : []
  const now = passed.at(-1) ?? seen[0]
  return now && named(sectionTitle(now))
}

function show(root: HTMLElement | null, place: Place, smooth = false) {
  const section = root && sections(root).find((s) => sectionTitle(s) === t(place.title))
  if (!section) return
  const fold = section.closest('details')
  if (fold) fold.open = true
  // the first one of a group comes with the name of the group
  const group = section.closest<HTMLElement>('.set-group')
  const top = group?.querySelector('.set-sec:not([hidden])') === section ? group : section
  top.scrollIntoView({ block: 'start', behavior: smooth && !calm() ? 'smooth' : 'auto' })
  const heading = section.querySelector<HTMLElement>('h2')!
  heading.tabIndex = -1
  if (document.activeElement !== heading) heading.focus({ preventScroll: true })
}

/**
 * The section of the settings in view, and the way to one. It stands in the address (/einstellungen#backup), so a
 * reload, Back or a bookmark comes to it again. One that is asked for (the command search, a link, the address, the
 * list beside the page) is written there at once and stays in view while the rest of the page loads. The address
 * follows what is in view only when the person scrolls.
 */
export function useSettingsPlace(body: RefObject<HTMLElement | null>, active: boolean, filter: string) {
  const [current, setCurrent] = useState<Place | null>(null)
  /** What was asked for, until the person scrolls. */
  const asked = useRef<Place | null>(null)
  /** Nobody has touched the page since: it may still move there. */
  const waiting = useRef(false)

  const go = useCallback((place: Place | undefined, smooth?: boolean) => {
    if (!place) return
    asked.current = place
    waiting.current = true
    setCurrent(place)
    keep(`#${place.id}`)
    show(body.current, place, smooth)
  }, [body])
  const look = useEffectEvent((write: boolean) => {
    if (asked.current || !body.current) return
    const place = inView(body.current)
    setCurrent(place ?? null)
    // the page starts at the first one anyway
    if (write && !filter.trim()) keep(place && place.id !== PLACES[0].id ? `#${place.id}` : '')
  })

  useEffect(() => {
    const on = (e: Event) => go(named((e as CustomEvent<string>).detail))
    window.addEventListener(SETTINGS_PLACE_EVENT, on)
    return () => window.removeEventListener(SETTINGS_PLACE_EVENT, on)
  }, [go])

  useEffect(() => {
    const root = body.current, scroller = root?.parentElement
    if (!active || !root || !scroller) return
    const open = () => {
      const place = inHash()
      // Back from the workspace, for example, comes to the same place
      if (place !== asked.current) go(place)
    }
    if (asked.current) show(root, asked.current)
    else open()
    /** From here on the person moves through the page. */
    const touched = () => { waiting.current = false }
    const scrolls = () => {
      waiting.current = false
      asked.current = null
    }
    const pressed = (e: PointerEvent) => (e.target === scroller || e.button === 1 ? scrolls() : touched())
    const typed = (e: KeyboardEvent) => (SCROLL_KEYS.includes(e.key) ? scrolls() : touched())
    const scrolled = () => look(true)
    const grown = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(() => { if (waiting.current && asked.current) show(root, asked.current) })
    grown?.observe(root)
    window.addEventListener('popstate', open)
    window.addEventListener('pointerdown', pressed, true)
    window.addEventListener('keydown', typed, true)
    scroller.addEventListener('wheel', scrolls, { passive: true })
    scroller.addEventListener('touchmove', scrolls, { passive: true })
    scroller.addEventListener('scroll', scrolled, { passive: true })
    return () => {
      scrolls()
      grown?.disconnect()
      window.removeEventListener('popstate', open)
      window.removeEventListener('pointerdown', pressed, true)
      window.removeEventListener('keydown', typed, true)
      scroller.removeEventListener('wheel', scrolls)
      scroller.removeEventListener('touchmove', scrolls)
      scroller.removeEventListener('scroll', scrolled)
    }
  }, [body, active, go])

  // after the effect above: a section in the address comes first. A search puts other sections on the page
  useEffect(() => {
    if (!active || waiting.current) return
    asked.current = null
    look(true)
  }, [active, filter])

  return { current: current && t(current.title), go: useCallback((title: string) => go(named(title), true), [go]) }
}
