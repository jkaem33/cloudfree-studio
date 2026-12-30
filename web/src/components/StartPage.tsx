/**
 * The start page of a new chat: what one can do here, each with one click, and below it what waits or can go on.
 * The message field stands above it (ChatView).
 */
import { useEffect, useState, type ReactNode } from 'react'
import { AudioLines, Bot, CalendarClock, ChevronDown, Clapperboard, FileSearch, FileText, FolderCog, GraduationCap, ImagePlus, LayoutGrid, MessageSquare, Music, TextQuote } from 'lucide-react'
import { AGENT_EVENT, agentApi, openAgent, type AgentRunHead } from '../api/agent'
import type { ChatSummary } from '../api/types'
import { chatDate } from '../lib/format'
import { toolBlocked } from '../lib/policy'
import { openTool } from '../lib/workspaceTools'
import { openArea } from '../state/area'
import { useStudio } from '../state/studio'
import { newVideo } from '../state/videos'
import { useT, type MessageKey } from '../i18n'
import { MenuButton, type MenuEntry } from './ChatExtras'
import './start.css'

const ICON = { width: 18, height: 18, strokeWidth: 1.75, 'aria-hidden': true } as const
const SMALL = { width: 15, height: 15, strokeWidth: 1.75, 'aria-hidden': true } as const
const ROWS = 3

/** Something to try, for a person without any chat yet. */
const EXAMPLES: [MessageKey, MessageKey][] = [
  ['chat.example.friendlyLabel', 'chat.example.friendlyText'],
  ['chat.example.shortenLabel', 'chat.example.shortenText'],
  ['chat.example.explainLabel', 'chat.example.explainText'],
]

/** Runs of the folder agent that are at work or wait for a decision. */
function useAgentWork(enabled: boolean): AgentRunHead[] {
  const [runs, setRuns] = useState<AgentRunHead[]>([])
  useEffect(() => {
    if (!enabled) return
    const load = () => void agentApi.list().then((r) => setRuns((r?.runs ?? []).filter((run) => run.active || run.status === 'plan' || run.open > 0)), () => {})
    load()
    window.addEventListener(AGENT_EVENT, load)
    return () => window.removeEventListener(AGENT_EVENT, load)
  }, [enabled])
  return enabled ? runs : []
}

export function StartPage({ active, chats, text, vision, onText, onImage, onAttach, onTalk, onResearch, researchMissing, onChat }: {
  /** The page is on the screen. */
  active: boolean
  /** The saved chats, in any order. */
  chats: ChatSummary[]
  /** What stands in the message field: a picture or a video starts from it. */
  text: string
  /** The chat model can look at pictures. */
  vision: boolean
  onText: (text: string) => void
  onImage: () => void
  onAttach: () => void
  onTalk: () => void
  /** null: not possible here. */
  onResearch: (() => void) | null
  /** `onResearch` first gets the model it needs. */
  researchMissing: boolean
  onChat: (id: string) => void
}) {
  const t = useT()
  const { status } = useStudio()
  const agents = useAgentWork(active)
  const may = (tool: Parameters<typeof toolBlocked>[1]) => !toolBlocked(status, tool)

  const tile = (icon: ReactNode, name: MessageKey, hint: MessageKey, run: () => void) => (
    <li key={name}>
      <button type="button" className="start__tile" onClick={run}>
        {icon}
        <span className="start__words">
          <span className="start__name">{t(name)}</span>
          <span className="start__hint">{t(hint)}</span>
        </span>
      </button>
    </li>
  )
  const more: MenuEntry[] = [
    ...(onResearch ? [{ key: 'research', label: t('chat.start.research'), hint: t(researchMissing ? 'chat.start.researchMissing' : 'chat.start.researchHint'), icon: <FileSearch {...SMALL} />, onSelect: onResearch }] : []),
    ...(may('schedules') ? [{ key: 'schedule', label: t('chat.start.schedule'), hint: t('chat.start.scheduleHint'), icon: <CalendarClock {...SMALL} />, onSelect: () => openTool('schedule') }] : []),
    ...(may('audio') ? [{ key: 'sound', label: t('chat.start.sound'), hint: t('chat.start.soundHint'), icon: <Music {...SMALL} />, onSelect: () => openArea('soundTab') }] : []),
    { key: 'tools', separated: true, label: t('chat.start.tools'), icon: <LayoutGrid {...SMALL} />, onSelect: () => openArea('overview') },
  ]

  const row = (key: string, icon: ReactNode, name: string, note: string, run: () => void, loud = false) => (
    <li key={key}>
      <button type="button" className="start__row" onClick={run}>
        {icon}
        <span className="start__title">{name}</span>
        <span className={loud ? 'start__note is-loud' : 'start__note'}>{note}</span>
      </button>
    </li>
  )
  const recent = chats.filter((c) => !c.temporary && !c.archived).sort((a, b) => Number(!!b.unseen) - Number(!!a.unseen) || b.updated_at.localeCompare(a.updated_at))
  const goOn = [
    ...agents.map((run) => row(`agent-${run.id}`, <Bot {...SMALL} />, run.goal, t(run.active ? 'chat.start.works' : 'chat.start.waits'), () => openAgent(run.id), !run.active)),
    ...recent.map((c) => row(c.id, <MessageSquare {...SMALL} />, c.title || t('chat.view.newChat'), c.unseen ? t('chat.start.newAnswer') : chatDate(c.updated_at), () => onChat(c.id), !!c.unseen)),
  ].slice(0, ROWS)

  return (
    <div className="start">
      <ul className="start__tiles" aria-label={t('chat.start.label')}>
        {may('image') && tile(<ImagePlus {...ICON} />, 'chat.start.image', 'chat.start.imageHint', onImage)}
        {may('video') && tile(<Clapperboard {...ICON} />, 'chat.start.video', 'chat.start.videoHint', () => newVideo(text.trim() ? { prompt: text.trim() } : undefined))}
        {tile(<FileText {...ICON} />, 'chat.start.document', vision ? 'chat.start.documentHint' : 'chat.start.documentHintText', onAttach)}
        {tile(<AudioLines {...ICON} />, 'chat.start.talk', 'chat.start.talkHint', onTalk)}
        {tile(<GraduationCap {...ICON} />, 'chat.start.learn', 'chat.start.learnHint', () => openArea('learnTab'))}
        {may('workflows') && tile(<FolderCog {...ICON} />, 'chat.start.folder', 'chat.start.folderHint', () => openAgent())}
      </ul>
      <MenuButton label={t('chat.start.more')} className="link-btn link-btn--muted start__more" items={more}>
        {t('chat.start.more')} <ChevronDown width={14} height={14} strokeWidth={1.75} aria-hidden />
      </MenuButton>
      <section className="start__list" aria-labelledby="start-list">
        <h3 id="start-list">{t(goOn.length ? 'chat.start.again' : 'chat.start.tryOut')}</h3>
        <ul>
          {goOn.length ? goOn : EXAMPLES.map(([label, example]) => row(label, <TextQuote {...SMALL} />, t(label), '', () => onText(t(example))))}
        </ul>
      </section>
    </div>
  )
}
