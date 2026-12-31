import { useEffect, useState, type RefObject } from 'react'
import { useT } from '../i18n'

type Entry = { title: string; section: HTMLElement }
type Part = { title: string; group: HTMLElement; entries: Entry[] }

const same = (a: Part[], b: Part[]) =>
  a.length === b.length && a.every((p, i) => p.title === b[i].title && p.group === b[i].group && p.entries.length === b[i].entries.length
    && p.entries.every((e, k) => e.title === b[i].entries[k].title && e.section === b[i].entries[k].section))

/**
 * The groups of the settings as a list beside them; the one in view also shows its sections. It reads the
 * page instead of keeping a second list: which sections exist depends on the system, the mode and the search.
 */
export function SettingsNav({ body, active, searching, onView }: {
  body: RefObject<HTMLElement | null>
  active: boolean
  searching: boolean
  /** The person has moved to the section with this name. */
  onView?: (title: string) => void
}) {
  const tr = useT()
  const [parts, setParts] = useState<Part[]>([])
  const [current, setCurrent] = useState<HTMLElement | null>(null)

  useEffect(() => {
    const root = body.current
    if (!root || !active) return
    const read = () => {
      const next = [...root.querySelectorAll<HTMLElement>('.set-group:not([hidden])')].flatMap((group) => {
        const entries = [...group.querySelectorAll<HTMLElement>('.set-sec:not([hidden])')].flatMap((section) => {
          const title = section.querySelector('h2')?.textContent?.trim()
          return title ? [{ title, section }] : []
        })
        const title = group.querySelector('.set-group__title')?.textContent?.trim()
        return title && entries.length ? [{ title, group, entries }] : []
      })
      setParts((was) => (same(was, next) ? was : next))
    }
    read()
    const watch = new MutationObserver(read)
    watch.observe(root, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['hidden'] })
    return () => watch.disconnect()
  }, [body, active])

  // the section under the upper edge is the current one; at the very end it is the last one
  useEffect(() => {
    const scroller = body.current?.parentElement
    if (!scroller || !active) return
    const look = () => {
      const seen = parts.flatMap((p) => p.entries).filter((e) => !folded(e.section))
      const top = scroller.getBoundingClientRect().top + 120
      const atEnd = scroller.scrollTop > 0 && scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 4
      const passed = seen.filter((e) => e.section.getBoundingClientRect().top <= top)
      const now = atEnd ? seen.at(-1) : (passed.at(-1) ?? seen[0])
      setCurrent(now?.section ?? null)
      return now?.title
    }
    look()
    const scrolled = () => {
      const title = look()
      if (title && !searching) onView?.(title)
    }
    scroller.addEventListener('scroll', scrolled, { passive: true })
    return () => scroller.removeEventListener('scroll', scrolled)
  }, [body, parts, active, searching, onView])

  const go = (place: HTMLElement, heading: HTMLElement | null) => {
    const fold = place.closest('details')
    if (fold) fold.open = true
    place.scrollIntoView({ block: 'start', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' })
    heading?.setAttribute('tabindex', '-1')
    heading?.focus({ preventScroll: true })
  }

  if (parts.length < 2) return null
  return (
    <nav className="set-nav" aria-label={tr('look.settings.nav')}>
      {parts.map(({ title, group, entries }) => {
        const here = entries.some((e) => e.section === current)
        return (
          <div className="set-nav__part" key={title}>
            <button type="button" className="set-nav__group" aria-current={here ? 'true' : undefined}
              onClick={() => go(group, entries[0].section.querySelector<HTMLElement>('h2'))}>
              {title}
            </button>
            {(here || searching) && entries.length > 1 && entries.map((e, i) => (
              <button key={i} type="button" className="set-nav__entry" aria-current={e.section === current ? 'location' : undefined}
                onClick={() => go(e.section, e.section.querySelector<HTMLElement>('h2'))}>
                {e.title}
              </button>
            ))}
          </div>
        )
      })}
    </nav>
  )
}

/** In a closed fold: such a section has no place on the page. */
const folded = (section: HTMLElement) => !!section.closest('details:not([open])')
