/** Self-check, overview, tour and packages open from several places (Operations, Settings, palette). */
import { openSettings } from '../components/ui'

export type MorePage = 'check' | 'usage' | 'tour' | 'pack'

export const MORE_EVENT = 'studio:more'
export const openMore = (page: MorePage) => window.dispatchEvent(new CustomEvent(MORE_EVENT, { detail: page }))

export const SETTINGS_PLACE_EVENT = 'studio:settings-place'

/** Opens the settings at the section with this heading (components/useSettingsPlace.ts). */
export function openSettingsAt(title: string) {
  openSettings()
  window.dispatchEvent(new CustomEvent(SETTINGS_PLACE_EVENT, { detail: title }))
}
