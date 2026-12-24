import type { Status } from '../api/types'
import type { MessageKey } from '../i18n'

/** Groups of tools an IT policy can switch off (server: enterprise.py). */
export type Tool = 'workflows' | 'schedules' | 'vision' | 'image' | 'video' | 'audio' | 'adapters'

/** Why the Enterprise mode has switched this tool off, null: it may be used. */
export function toolBlocked(status: Pick<Status, 'protection'> | null | undefined, tool: Tool): MessageKey | null {
  const state = status?.protection
  if (state?.mode !== 'enterprise' || state.tools.includes(tool)) return null
  // Without an own policy the default applies, and the person can still choose another mode
  return state.profile === 'enterprise' ? 'models.workspace.toolBlockedOpen' : 'models.workspace.toolBlocked'
}
