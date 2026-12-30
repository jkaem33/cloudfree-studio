import { ArrowUpRight, Captions, Code, Clapperboard, FileDiff, Files, FolderCog, GraduationCap, Layers, ListOrdered, MessagesSquare, MicVocal, Music, Palette, Scissors, SlidersHorizontal, Split, Target, Volume2, WandSparkles, Workflow, CalendarClock, type LucideIcon } from 'lucide-react'
import { useT } from '../i18n'
import { TOOLS, type Area, type Tool } from '../lib/workspaceTools'

export const TOOL_ICONS: Record<Tool, LucideIcon> = {
  steps: ListOrdered, goal: Target, batch: Files, schedule: CalendarClock, graph: Workflow,
  speak: Volume2, transcribe: Captions, talk: MessagesSquare, song: MicVocal, compose: Music, split: Split,
  clip: Clapperboard, layers: Layers, convert: WandSparkles, compare: SlidersHorizontal, render: Palette,
  film: Scissors, folder: FolderCog, diff: FileDiff, code: Code, learn: GraduationCap,
}

/** What a person can do in this area: one entry per tool, with a sentence. The chosen one stands beside the list. */
export function ToolChoice({ area, value, offered, disabled, needs, onChoose }: {
  area: Area
  value: Tool
  /** Some tools do not run on every computer. */
  offered: (tool: Tool) => boolean
  disabled: boolean
  /** Tools that wait for a model: said here already, not only after the click. */
  needs: (tool: Tool) => boolean
  onChoose: (tool: Tool) => void
}) {
  const t = useT()
  return <nav className="tool-choice" aria-label={t('work.tool.choose')}>
    {TOOLS[area].filter(offered).map(tool => {
      const Icon = TOOL_ICONS[tool]
      return <button key={tool} type="button" data-tool={tool} aria-pressed={value === tool} disabled={disabled} onClick={() => onChoose(tool)}>
        <Icon size={18} strokeWidth={1.75} aria-hidden />
        <span className="tool-choice__text">
          <strong>{t(`work.tool.${tool}.name`)}{tool === 'clip' && <ArrowUpRight size={14} aria-hidden />}</strong>
          <span className="tool-choice__what">{t(`work.tool.${tool}.what`)}</span>
          {needs(tool) && <span className="tool-choice__needs">{t('work.tool.needs')}</span>}
        </span>
      </button>
    })}
  </nav>
}
