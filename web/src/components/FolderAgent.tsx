import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { Folder, Trash2 } from 'lucide-react'
import { AGENT_EVENT, agentApi, followRun, OPEN_AGENT_EVENT, openAgent, type AgentFiles, type AgentLive, type AgentRun, type AgentRunHead, type AgentState, type Rights } from '../api/agent'
import { api } from '../api/client'
import { formatDate, t as translate, useT } from '../i18n'
import { useDraft } from '../lib/drafts'
import { shortPrompt } from '../lib/format'
import { plain } from '../lib/plainText'
import { notifyChat, studioInBackground } from '../lib/notify'
import { AgentRunView, toStart } from './AgentRunView'
import { FolderPicker } from './Knowledge'
import { ModelsButton } from './ModelsButton'
import { StatesPanel } from './StatesPanel'
import { Go, More } from './ToolPane'
import { ConfirmDialog, ErrorNote, useToast } from './ui'
import './folder-agent.css'

const RIGHTS = ['read', 'ask', 'allow'] as const
const EXAMPLES = ['explain', 'dates', 'overview', 'names', 'spelling'] as const
const READ_ONLY: readonly string[] = ['explain', 'dates']

let wanted: string | true | undefined
/** Opening the agent from elsewhere: the workspace may have to open first, so the wish waits here. */
export function wantAgent(run?: string) { wanted = run ?? true }

/** Says that the agent is done or needs an answer, unless the person is looking at it. Without the goal: the system keeps notifications. */
export function useAgentNotices() {
  const toast = useToast()
  useEffect(() => {
    const on = (event: Event) => {
      const run = (event as CustomEvent<{ id: string; status: string; ended?: boolean } | null>).detail
      if (!run?.ended || run.status !== 'plan' && run.status !== 'done' && run.status !== 'failed') return
      const text = translate(`agent.folder.notice.${run.status}`), open = () => openAgent(run.id)
      if (studioInBackground()) notifyChat('Cloudfree Studio', text, { tag: `agent-${run.id}`, onOpen: open })
      else if (document.querySelector<HTMLElement>(`[data-agent-run="${CSS.escape(run.id)}"]`)?.offsetParent) return
      toast(text, run.status === 'failed' ? 'error' : 'neutral', { label: translate('agent.folder.notice.show'), onClick: open })
    }
    window.addEventListener(AGENT_EVENT, on)
    return () => window.removeEventListener(AGENT_EVENT, on)
  }, [toast])
}

/** What the agent can do with the files in a folder. */
function inFolder({ change, read, none, names, more }: AgentFiles & { names: string[] }): string {
  return [
    !change && !read && !none && translate('agent.folder.in.empty'),
    change > 0 && translate('agent.folder.in.change', { count: change }),
    read > 0 && translate('agent.folder.in.read', { count: read }),
    none > 0 && translate('agent.folder.in.none', { count: none, names: names.slice(0, 3).map(plain).join(', ') }),
    more && translate('agent.folder.in.more', { count: change + read + none }),
  ].filter(Boolean).join(' ')
}

/** `run`: taken over from this run, so it stays on the drive of that one. On another stick it can have the same path. */
type Chosen = { pfad: string; anzeige: string; run?: string }
const folderOf = (run: AgentRunHead | AgentRun): Chosen => ({ pfad: run.folder, anzeige: run.folder_shown, run: run.id })

const needsYou = (run: AgentRunHead) => run.active || run.status === 'plan' || run.open > 0
const when = (at: string) => formatDate(at, { dateStyle: 'medium', timeStyle: 'short' })

/** An agent that reads a folder, makes a plan and proposes changes. The run lives on the server: closing or reloading Studio's page does not stop it. */
export function FolderAgent({ enterprise, blocked, canInstall }: {
  enterprise: boolean
  /** Why no run can start, null: it can. */
  blocked: string | null
  canInstall?: boolean
}) {
  const t = useT()
  const id = useId()
  const place = useRef<HTMLElement>(null)
  const picker = useRef<HTMLButtonElement>(null)
  /** The run whose events are being read right now, and how to stop that. */
  const following = useRef<{ id: string; live: boolean; stop: AbortController } | null>(null)
  const marks = useRef(new Map<string, string>())
  const [runs, setRuns] = useState<AgentRunHead[]>([])
  const [limits, setLimits] = useState({ rounds: 6, kept: 20 })
  const [states, setStates] = useState<AgentState[]>([])
  const [shown, show] = useState<string>()
  const [run, setRun] = useState<AgentRun>()
  const [live, setLive] = useState<AgentLive | null>(null)
  const [again, follow] = useState(0)
  const [folder, setFolder] = useState<Chosen>()
  const [files, setFiles] = useState<AgentFiles & { of: Chosen; names: string[] }>()
  const [goal, setGoal] = useDraft('work.agentGoal')
  const [rights, setRights] = useState<Rights>('ask')
  const [planFirst, setPlanFirst] = useState(true)
  const [rounds, setRounds] = useState(3)
  const [picking, pick] = useState(false)
  const [shortcuts, setShortcuts] = useState<{ name: string; pfad: string }[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [asking, ask] = useState<{ remove?: AgentRunHead; states?: true }>()
  const [asked, setAsked] = useState('')

  const load = useCallback(async () => {
    const [list, points] = await Promise.all([agentApi.list(), agentApi.states()])
    setRuns(list.runs)
    setLimits({ rounds: list.rounds_max, kept: list.kept })
    setStates(points)
    return list.runs
  }, [])
  const reach = useCallback(() => requestAnimationFrame(() => {
    toStart(place.current)
    place.current?.querySelector<HTMLElement>('.agent-run h4, button')?.focus({ preventScroll: true })
  }), [])

  useEffect(() => {
    if (enterprise) return
    let on = true
    const open = () => {
      const run = wanted
      wanted = undefined
      if (typeof run === 'string') show(run)
      if (run) reach()
    }
    load().then(list => {
      if (!on) return
      // back after a reload: what is at work or waits for the person comes first
      const first = list.find(needsYou)
      if (first && typeof wanted !== 'string') show(first.id)
      if (list[0]) setFolder(old => old ?? folderOf(list[0]))
      open()
    }, e => { if (on) setError(e instanceof Error ? e.message : String(e)) })
    const changed = (event: Event) => {
      const now = (event as CustomEvent<{ id: string; status: string } | null>).detail
      void load().catch(() => { /* the next event brings it */ })
      if (now) follow(n => n + 1) // another window may have decided something
    }
    window.addEventListener(AGENT_EVENT, changed)
    window.addEventListener(OPEN_AGENT_EVENT, open)
    return () => {
      on = false
      window.removeEventListener(AGENT_EVENT, changed)
      window.removeEventListener(OPEN_AGENT_EVENT, open)
    }
  }, [enterprise, load, reach])

  useEffect(() => {
    // an event says that something changed: while the stream is open it says that itself
    if (!shown || following.current?.id === shown && following.current.live) return
    const mine = { id: shown, live: true, stop: new AbortController() }, { signal } = mine.stop
    following.current = mine
    followRun(shown, signal, setRun, setLive).then(() => {
      mine.live = false
      if (!signal.aborted) load().catch(() => { /* the list stays as it is */ })
    }, e => {
      mine.live = false
      if (signal.aborted) return
      setRun(undefined)
      show(undefined)
      setError(e instanceof Error ? e.message : String(e))
    })
  }, [shown, again, load])
  useEffect(() => () => { following.current?.stop.abort(); following.current = null }, [shown])

  const chosen = shown ? undefined : folder
  useEffect(() => {
    if (!chosen) return
    const stop = new AbortController()
    agentApi.look(chosen.pfad, chosen.run, stop.signal).then(found => setFiles({ ...found, of: chosen }), () => { /* the start says what is wrong with the folder */ })
    return () => stop.abort()
  }, [chosen])

  async function start() {
    setBusy(true)
    setError('')
    try {
      const run = await agentApi.start({ folder: folder!.pfad, run: folder!.run, goal, rights, plan_first: planFirst, rounds })
      setRun(run)
      setLive(null)
      setFolder(folderOf(run))
      show(run.id)
      setGoal('')
      reach()
      await load()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }
  function close() {
    pick(false)
    requestAnimationFrame(() => picker.current?.focus())
  }
  async function confirm() {
    setBusy(true)
    setAsked('')
    try {
      if (asking?.remove) {
        await agentApi.remove(asking.remove.id)
        if (shown === asking.remove.id) { show(undefined); setRun(undefined) }
      } else await agentApi.dropStates()
      ask(undefined)
      await load()
    } catch (e) {
      setAsked(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }
  async function goBack(id: string, also: string[]) {
    const state = states.find(s => s.id === id)!
    const { problems } = await agentApi.restore(id, marks.current.get(id) ?? '', also)
    const stayed = Object.values(problems)
    await load()
    return stayed.length ? [t('agent.folder.problems'), ...stayed].join(' ') : t('agent.states.done', { when: when(state.at) })
  }
  async function look(id: string) {
    const { mark, files } = await agentApi.state(id)
    marks.current.set(id, mark)
    return files.map(f => ({ path: f.path, before: f.before, after: f.after, changed: f.changed,
      note: f.lost ? t('agent.folder.stateLost') : f.kind === 'rename' ? t('agent.folder.stateRenamed', { name: f.path }) + (f.from ? ` (${f.from})` : '')
        : f.kind === 'create' ? t('agent.folder.stateCreated') : f.kind === 'remove' ? t('agent.folder.stateRemoved')
        : f.before === null || f.after === null ? t('agent.folder.noText') : undefined }))
  }

  if (enterprise) return <section className="text-tool"><header className="tool-head"><h3>{t('agent.folder.title')}</h3></header><p className="tool-need">{t('agent.folder.enterprise')}</p></section>
  const current = run && run.id === shown ? run : undefined
  const others = runs.filter(r => r.id !== shown)
  const missing = blocked ? <>{blocked} {canInstall && <ModelsButton purpose="chat" />}</> : !folder && t('agent.folder.noFolder')
  return <section className="text-tool folder-agent" ref={place} data-agent-run={current?.id}>
    <header className="tool-head"><h3>{t('agent.folder.title')}</h3>{!current && <p>{t('agent.folder.hint')}</p>}</header>
    {!current && <div className="tool-form">
      <div className="agent-place">
        <span id={id + 'place'}>{t('agent.folder.place')}</span>
        <div className="library-tools">
          {folder && <span className="agent-badge"><Folder size={16} strokeWidth={1.75} aria-hidden /> {folder.anzeige}</span>}
          <button type="button" ref={picker} className={folder ? 'btn btn--secondary btn--sm' : 'btn btn--primary'} onClick={() => {
            api.knowledge().then(data => setShortcuts(data.schnellwahl ?? []), () => { /* the list is enough */ })
            pick(true)
          }}>{!folder && <Folder size={16} strokeWidth={1.75} aria-hidden />}{t(folder ? 'agent.folder.change' : 'agent.folder.pick')}</button>
        </div>
        <p role="status">{folder && files?.of === folder && inFolder(files)}</p>
      </div>
      <label>{t('agent.folder.goal')}
        <textarea rows={3} maxLength={6000} value={goal} placeholder={t('agent.folder.goalPlaceholder')} onChange={e => setGoal(e.target.value)} /></label>
      {!goal.trim() && <div className="library-tools" role="group" aria-label={t('agent.folder.examples')}>
        {EXAMPLES.map(key => <button type="button" key={key} className="chip" onClick={() => {
          setGoal(t(`agent.folder.example.${key}.goal`))
          if (READ_ONLY.includes(key)) setRights('read')
          else if (rights === 'read') setRights('ask')
        }}>{t(`agent.folder.example.${key}.label`)}</button>)}
      </div>}
      <fieldset className="agent-rights">
        <legend>{t('agent.folder.rights')}</legend>
        {RIGHTS.map(right => <label key={right} data-on={rights === right || undefined}>
          <input type="radio" name={id + 'rights'} checked={rights === right} aria-describedby={id + right} onChange={() => setRights(right)} />
          <span><strong>{t(`agent.folder.right.${right}`)}</strong> <span id={id + right}>{t(`agent.folder.rightHint.${right}`)}</span></span>
        </label>)}
      </fieldset>
      <Go label={t('agent.folder.start')} disabled={busy} why={missing || !goal.trim() && t('agent.folder.noGoal')} onClick={() => void start()} />
      <More state={[planFirst ? '' : t('agent.folder.noPlan'), rounds === 3 ? '' : `${t('agent.folder.rounds')}: ${rounds}`].filter(Boolean).join(' · ')}>
        <div className="agent-option">
          <label><input type="checkbox" checked={planFirst} aria-describedby={id + 'plan'} onChange={e => setPlanFirst(e.target.checked)} /> {t('agent.folder.planFirst')}</label>
          <p id={id + 'plan'}>{t('agent.folder.planFirstHint')}</p>
        </div>
        <div className="library-tools agent-option">
          <label>{t('agent.folder.rounds')} <select value={rounds} aria-describedby={id + 'rounds'} onChange={e => setRounds(Number(e.target.value))}>
            {Array.from({ length: limits.rounds }, (_, i) => <option key={i} value={i + 1}>{i + 1}</option>)}</select></label>
          <p id={id + 'rounds'}>{t('agent.folder.roundsHint')}</p>
        </div>
      </More>
    </div>}
    {error && <ErrorNote>{error}</ErrorNote>}
    {current && <AgentRunView key={current.id} run={current} live={live} onRun={next => {
      setRun(next)
      follow(n => n + 1)
    }} onNew={() => {
      setFolder(folderOf(current))
      show(undefined)
      setRun(undefined)
      reach()
    }} />}
    {others.length > 0 && <details className="agent-runs">
      <summary>{t('agent.folder.runs', { count: others.length })}</summary>
      <p>{t('agent.folder.runsHint', { count: limits.kept })}</p>
      <ul>{others.map(r => <li key={r.id}>
        <span className="agent-runs__what"><strong>{r.goal}</strong>
          <span>{[when(r.created), r.folder_shown,
            r.open ? t('agent.folder.waits', { count: r.open }) : r.status === 'done' && r.reached !== null ? t(r.reached ? 'agent.folder.reached' : 'agent.folder.notReached')
              : r.active || r.status === 'working' || r.status === 'planning' || r.status === 'checking' ? t('agent.folder.task.doing') : t(`agent.folder.status.${r.status}`)].join(' · ')}</span></span>
        <button type="button" className="btn btn--secondary btn--sm" onClick={() => { setError(''); show(r.id); reach() }}>{t('agent.folder.show')}</button>
        <button type="button" className="btn btn--ghost btn--sm" disabled={r.active} aria-label={`${t('agent.folder.remove')}: ${shortPrompt(r.goal, 80)}`}
          onClick={() => { setAsked(''); ask({ remove: r }) }}><Trash2 size={14} aria-hidden /> {t('agent.folder.remove')}</button>
      </li>)}</ul>
    </details>}
    {states.length > 0 && <StatesPanel busy={busy || !!runs.find(r => r.active)} rows={states.map(s => ({
      id: s.id, when: `${when(s.at)} · ${s.folder_shown}`, files: s.files.map(f => f.path),
      title: s.reason.kind === 'back' ? t('agent.states.back', { when: s.reason.to ? when(s.reason.to) : '' }) : t('agent.states.before', { what: shortPrompt(s.reason.goal ?? '', 120) }),
    }))} look={look} go={goBack}>
      <button type="button" className="btn btn--ghost btn--sm" disabled={busy} onClick={() => { setAsked(''); ask({ states: true }) }}><Trash2 size={14} aria-hidden /> {t('agent.folder.dropStates')}</button>
    </StatesPanel>}
    <ConfirmDialog open={!!asking} danger busy={busy} error={asked} title={t(asking?.states ? 'agent.folder.dropTitle' : 'agent.folder.removeTitle')}
      confirmLabel={t('agent.folder.remove')} onConfirm={() => void confirm()} onCancel={() => ask(undefined)}>
      {t(asking?.states ? 'agent.folder.dropText' : 'agent.folder.removeText')}</ConfirmDialog>
    {picking && <FolderPicker open shortcuts={shortcuts} onClose={close} choose={{
      title: t('agent.folder.pickTitle'), hint: t('agent.folder.pickHint'),
      action: name => name ? t('agent.folder.useNamed', { name }) : t('agent.folder.use'),
      onChosen: ({ pfad, anzeige }) => { setFolder({ pfad, anzeige }); setError(''); close() },
    }} />}
  </section>
}
