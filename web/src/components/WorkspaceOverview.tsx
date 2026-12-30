import { ArrowUpRight } from 'lucide-react'
import { useT } from '../i18n'
import { AREAS, TOOLS, type Area, type Tool } from '../lib/workspaceTools'
import { AreaArt } from './AreaArt'
import { TOOL_ICONS } from './ToolChoice'

/** The start page: what can be done here, each tool one click away. An area with one tool says what that is for. */
export function WorkspaceOverview({ offered, disabled, area, tool }: {
  offered: (tool: Tool) => boolean
  disabled: boolean
  area: (area: Area) => void
  tool: (tool: Tool) => void
}) {
  const t = useT()
  return <section className="workspace-areas" aria-labelledby="workspace-areas">
    <h3 id="workspace-areas">{t('work.area.more')}</h3>
    <ul className="workspace-areas__list">
      {AREAS.map(key => {
        const tools = ([...TOOLS[key]] as Tool[]).filter(offered)
        return <li key={key} className="area-card">
          <button type="button" className="area-card__open" disabled={disabled} onClick={() => area(key)}>
            <AreaArt area={key} />
            <strong>{t(`models.workspace.${key}`)}</strong>
            {tools.length < 2 && <span>{t(`work.area.${key as 'timeline' | 'learnTab'}`)}</span>}
          </button>
          {tools.length > 1 && <ul className="area-card__tools" aria-label={t(`models.workspace.${key}`)}>
            {tools.map(id => {
              const Icon = TOOL_ICONS[id]
              return <li key={id}><button type="button" disabled={disabled} title={t(`work.tool.${id}.what`)} onClick={() => tool(id)}>
                <Icon size={15} strokeWidth={1.75} aria-hidden /><span>{t(`work.tool.${id}.name`)}</span>{id === 'clip' && <ArrowUpRight size={13} aria-hidden />}
              </button></li>
            })}
          </ul>}
        </li>
      })}
    </ul>
  </section>
}
