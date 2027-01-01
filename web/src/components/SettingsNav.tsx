import { useEffect, useState, type RefObject } from 'react'
import { sectionTitle } from '../lib/settingsSearch'
import { useT } from '../i18n'

type Part = { title: string; entries: string[] }

/**
 * The groups of the settings as a list beside them; the one in view also shows its sections. It reads the
 * page instead of keeping a second list: which sections exist depends on the system, the mode and the search.
 */
export function SettingsNav({ body, active, searching, current, onGo }: {
  body: RefObject<HTMLElement | null>
  active: boolean
  searching: boolean
  /** The name of the section in view. */
  current: string | null
  /** To the section with this name. */
  onGo: (title: string) => void
}) {
  const tr = useT()
  const [parts, setParts] = useState<Part[]>([])

  useEffect(() => {
    const root = body.current
    if (!root || !active) return
    const read = () => {
      const next = [...root.querySelectorAll<HTMLElement>('.set-group:not([hidden])')].flatMap((group) => {
        const entries = [...group.querySelectorAll<HTMLElement>('.set-sec:not([hidden])')].map(sectionTitle).filter(Boolean)
        const title = group.querySelector('.set-group__title')?.textContent?.trim()
        return title && entries.length ? [{ title, entries }] : []
      })
      setParts((was) => (JSON.stringify(was) === JSON.stringify(next) ? was : next))
    }
    read()
    const watch = new MutationObserver(read)
    watch.observe(root, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['hidden'] })
    return () => watch.disconnect()
  }, [body, active])

  if (parts.length < 2) return null
  return (
    <nav className="set-nav" aria-label={tr('look.settings.nav')}>
      {parts.map(({ title, entries }) => {
        const here = entries.some((e) => e === current)
        return (
          <div className="set-nav__part" key={title}>
            <button type="button" className="set-nav__group" aria-current={here ? 'true' : undefined} onClick={() => onGo(entries[0])}>
              {title}
            </button>
            {(here || searching) && entries.length > 1 && entries.map((e) => (
              <button key={e} type="button" className="set-nav__entry" aria-current={e === current ? 'location' : undefined} onClick={() => onGo(e)}>
                {e}
              </button>
            ))}
          </div>
        )
      })}
    </nav>
  )
}
