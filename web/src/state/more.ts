/** Self-check, overview, tour and packages open from several places (Operations, Settings, palette). */
import { openSettings } from '../components/ui'

export type MorePage = 'check' | 'usage' | 'tour' | 'pack'

export const MORE_EVENT = 'studio:more'
export const openMore = (page: MorePage) => window.dispatchEvent(new CustomEvent(MORE_EVENT, { detail: page }))

/** Opens the settings at the section with this heading. */
export function openSettingsAt(title: string) {
  openSettings()
  showSettingsPlace(title)
}

/** Brings the section with this heading into view, as soon as the page has it. */
export function showSettingsPlace(title: string) {
  let tries = 20
  const find = () => {
    const heading = [...document.querySelectorAll<HTMLElement>('.set-sec__title')].find((h) => h.textContent?.trim() === title)
    // a folded group opens for the section that is asked for
    const fold = heading?.closest('details')
    if (fold && !fold.open) fold.open = true
    if (heading?.getClientRects().length) {
      heading.tabIndex = -1
      heading.scrollIntoView({ block: 'start' })
      heading.focus({ preventScroll: true })
    } else if (tries--) window.setTimeout(find, 50)
  }
  window.setTimeout(find, 0)
}
