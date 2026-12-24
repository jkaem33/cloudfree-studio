import { useEffect, useState, type RefObject } from 'react'
import { useT } from '../i18n'

type Entry = { title: string; section: HTMLElement }

/**
 * The sections of the settings as a list beside them. It reads the page instead of keeping a second
 * list: which sections exist depends on the system, the mode and the search.
 */
export function SettingsNav({ body, active }: { body: RefObject<HTMLElement | null>; active: boolean }) {
  const tr = useT()
  const [entries, setEntries] = useState<Entry[]>([])
  const [current, setCurrent] = useState<HTMLElement | null>(null)

  useEffect(() => {
    const root = body.current
    if (!root || !active) return
    const read = () => {
      const next = [...root.querySelectorAll<HTMLElement>('.set-sec:not([hidden])')].flatMap((section) => {
        const title = section.querySelector('h2')?.textContent?.trim()
        return title ? [{ title, section }] : []
      })
      setEntries((was) => (was.length === next.length && was.every((e, i) => e.title === next[i].title && e.section === next[i].section) ? was : next))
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
      const top = scroller.getBoundingClientRect().top + 120
      const atEnd = scroller.scrollTop > 0 && scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 4
      const passed = entries.filter((e) => e.section.getBoundingClientRect().top <= top)
      setCurrent((atEnd ? entries.at(-1) : (passed.at(-1) ?? entries[0]))?.section ?? null)
    }
    look()
    scroller.addEventListener('scroll', look, { passive: true })
    return () => scroller.removeEventListener('scroll', look)
  }, [body, entries, active])

  if (entries.length < 3) return null
  return (
    <nav className="set-nav" aria-label={tr('look.settings.nav')}>
      {entries.map(({ title, section }, i) => (
        <button
          key={i}
          type="button"
          aria-current={section === current ? 'location' : undefined}
          onClick={() => {
            section.scrollIntoView({ block: 'start', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' })
            const heading = section.querySelector<HTMLElement>('h2')
            heading?.setAttribute('tabindex', '-1')
            heading?.focus({ preventScroll: true })
          }}
        >
          {title}
        </button>
      ))}
    </nav>
  )
}
