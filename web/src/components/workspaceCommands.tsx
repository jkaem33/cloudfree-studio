import type { Status } from '../api/types'
import { t } from '../i18n'
import { canRender } from '../lib/platform'
import { ALL_TOOLS, areaOf, openTool, type Tool } from '../lib/workspaceTools'
import type { Cmd } from './paletteCommands'
import { TOOL_ICONS } from './ToolChoice'

/** The palette has these already: the start page offers them too, the folder agent brings its own words. */
const ELSEWHERE: Tool[] = ['clip', 'learn', 'schedule', 'folder']
/** Only with a model that Studio does not offer for download at present; the workspace knows whether it is there. */
const RARE: Tool[] = ['song']
/** Not offered where no pictures can be made, as in the workspace itself. */
const PICTURES: Tool[] = ['convert', 'compare', 'render']

/** Commands of the palette: every tool of the workspace by its name, without the way through the areas. */
export function workspaceCommands(status: Status | null | undefined): Cmd[] {
  return ALL_TOOLS.filter(tool => !ELSEWHERE.includes(tool) && !RARE.includes(tool) && (canRender(status) || !PICTURES.includes(tool))).map(tool => {
    const Icon = TOOL_ICONS[tool]
    return {
      id: `werkzeug-${tool}`,
      group: 'aktionen',
      icon: <Icon width={16} height={16} strokeWidth={1.75} aria-hidden />,
      label: t(`work.tool.${tool}.name`),
      sub: t(`models.workspace.${areaOf(tool)}`),
      words: t(`work.tool.${tool}.what`),
      run: () => requestAnimationFrame(() => openTool(tool)),
    }
  })
}
