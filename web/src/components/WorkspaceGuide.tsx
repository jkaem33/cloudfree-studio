import { X } from 'lucide-react'
import { useState } from 'react'
import { useT, type MessageKey } from '../i18n'
import { AREAS, TOOLS, type Tab, type Tool } from '../lib/workspaceTools'
import { useShortcutText } from './ShortcutKeys'
import { isMac } from './ui'

const w = <K extends string>(key: K) => `models.workspace.${key}` as const
/** What the guide knows about a tool beyond the sentence at its head. */
const PAGES: Record<Tool, MessageKey[]> = {
  steps: [w('helpSteps'), 'work.steps.only', w('routingHint'), w('switch')],
  goal: [w('agentHint')],
  batch: [w('batchHelp')],
  schedule: [w('automationHint')],
  graph: [w('flowHelp'), w('teamHint'), w('moveNode')],
  speak: [w('audioHelp')],
  transcribe: [w('audioLimit'), w('voicesHint')],
  talk: [w('handsHint')],
  song: [w('songHelp')],
  compose: [w('arrangeHint'), w('noteHint'), w('tickHelp'), w('hybrid'), w('lyricHelp')],
  split: ['work.error.musicLimit'],
  clip: [],
  layers: [w('helpLayers'), w('drag'), w('paintHint')],
  convert: [w('guidedHint'), w('srHelp'), w('restoreHint'), w('mlxFilm'), w('wanClips'), w('temporalHint'), w('lipHelp')],
  compare: [w('tuningHint')],
  render: [w('renderHint')],
  film: [w('timelineHelp'), w('keyHelp')],
  folder: ['agent.folder.help'],
  diff: [w('compareHint')],
  code: [w('codeHint')],
  learn: [w('learnHelp')],
}

/**
 * The guide as a panel beside the tools: what is written there can be done at the same time. It opens at the
 * tool that is in use.
 */
export function WorkspaceGuide({ open, close, tab, tool, busy, offered, go }: {
  open: boolean
  close: () => void
  tab: Tab
  tool?: Tool
  busy: boolean
  offered: (tool: Tool) => boolean
  go: (tool: Tool) => void
}) {
  const t = useT()
  const keyText = useShortcutText()
  const [search, setSearch] = useState('')
  const wanted = search.trim().toLowerCase()
  const lines = (id: Tool) => [...(id in HEADS ? [t(`work.tool.${id as Head}.how`)] : []), ...PAGES[id].map(key => t(key))]
  const found = (id: Tool) => !wanted || [t(`work.tool.${id}.name`), t(`work.tool.${id}.what`), ...lines(id)].join(' ').toLowerCase().includes(wanted)
  const areas = AREAS.map(area => ({ area, tools: ([...TOOLS[area]] as Tool[]).filter(id => id !== 'clip' && offered(id) && found(id)) })).filter(({ tools }) => tools.length)
  // the area in use comes first
  areas.sort((a, b) => Number(b.area === tab) - Number(a.area === tab))
  const keys = keyText('workspace.guide')
  return <aside className="workspace-manual" hidden={!open} aria-label={t('models.workspace.manualTitle')} onKeyDown={event => {
    if (event.key !== 'Escape') return
    // only the panel: Escape further out closes the window
    event.preventDefault(); event.stopPropagation(); close()
  }}>
    <div className="workspace-manual__head">
      <h3>{t('models.workspace.manualTitle')}</h3>
      <button type="button" className="icon-btn" onClick={close} aria-label={t('work.shell.guideClose')} title={t('work.shell.guideClose')}><X size={17} aria-hidden /></button>
    </div>
    <input type="search" aria-label={t('models.workspace.guideSearch')} placeholder={t('models.workspace.guideSearch')} value={search} onChange={event => setSearch(event.target.value)} />
    {areas.map(({ area, tools }) => <section key={area}>
      <h4>{t(`models.workspace.${area}`)}</h4>
      {tools.map(id => <details key={id} open={!!wanted || id === tool}>
        <summary>{t(`work.tool.${id}.name`)}</summary>
        {lines(id).map(line => <p key={line}>{line}</p>)}
        {id !== tool && <button type="button" disabled={busy} className="btn btn--secondary btn--sm" onClick={() => go(id)}>{t('work.shell.guideOpen')}</button>}
      </details>)}
    </section>)}
    {!areas.length && <p>{t('work.shell.guideNone')}</p>}
    {!wanted && <section>
      <h4>{t('models.workspace.overview')}</h4>
      <p>{t('models.workspace.layoutHelp', { key: isMac ? '⌥' : 'Alt' })}{keys && ` ${keys}: ${t('models.workspace.manualTitle')}.`}</p>
      <p>{t('models.workspace.helpHub')}</p>
    </section>}
  </aside>
}

const HEADS = { steps: 1, goal: 1, batch: 1, schedule: 1, graph: 1, speak: 1, transcribe: 1, talk: 1, song: 1, compose: 1, split: 1, layers: 1, convert: 1, compare: 1, render: 1, film: 1 } as const
type Head = keyof typeof HEADS
