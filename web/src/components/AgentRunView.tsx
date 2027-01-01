import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { Check, CheckCircle2, Circle, CircleDot, CircleSlash, Download, Eye, FilePen, FilePlus, FileX, FolderPen, HelpCircle, MessageCircleQuestion, Square } from 'lucide-react'
import { agentApi, type AgentChange, type AgentLive, type AgentRun, type Rights } from '../api/agent'
import { useT } from '../i18n'
import { wordsIn } from '../lib/amount'
import { runMarkdown, stepMeta, toolText, verdict } from '../lib/agentLog'
import { downloadText } from '../lib/chatExport'
import type { LineComment } from '../lib/codeFiles'
import type { Place } from '../lib/editBlocks'
import { plain } from '../lib/plainText'
import { DiffView } from './DiffView'
import { Markdown } from './Markdown'
import { ProposalReview } from './ProposalReview'
import { ErrorNote, Spinner } from './ui'

const ICON = { width: 16, height: 16, strokeWidth: 1.75, 'aria-hidden': true } as const
const RIGHT_ICONS = { read: Eye, ask: MessageCircleQuestion, allow: FolderPen }
const KIND_ICONS = { create: FilePlus, edit: FilePen, delete: FileX, rename: FilePen }
const TASK_ICONS = { open: Circle, doing: CircleDot, begun: CircleDot, unsure: HelpCircle, done: CheckCircle2 }

/** Scrolls to the start of something; the bar with the areas covers the top of the window. */
export function toStart(element: HTMLElement | null) {
  if (!element) return
  element.style.scrollMarginTop = `${(element.closest('dialog')?.querySelector<HTMLElement>('.workspace-bar')?.offsetHeight ?? 0) + 8}px`
  element.scrollIntoView({ block: 'start' })
}

/** What the agent may do in this run, in the same words as in the form. */
export function RightsBadge({ rights }: { rights: Rights }) {
  const t = useT(), Icon = RIGHT_ICONS[rights]
  return <span className="agent-badge"><Icon {...ICON} /> {t(`agent.folder.right.${rights}`)}</span>
}

type Texts = { rev: number; before: string | null; after: string | null; /** Another version stood here before. */ again?: boolean }

function Change({ run, change, open, choose, unread, busy, onSeen, act, comment }: {
  run: AgentRun
  change: AgentChange
  open: boolean
  choose: (open: boolean) => void
  /** The agent changed it after the person looked at it. */
  unread: boolean
  busy: boolean
  /** This version stands on the screen. */
  onSeen: (id: number, rev: number) => void
  act: (accept: boolean, change: AgentChange, left?: Place[]) => void
  comment: (change: AgentChange, comments: LineComment[], left: Place[]) => void
}) {
  const t = useT()
  const [texts, setTexts] = useState<Texts>()
  const [error, setError] = useState('')
  const [tries, setTries] = useState(0)
  const waits = change.state === 'proposed'
  const shown = texts?.rev === change.rev ? texts : undefined
  useEffect(() => {
    if (!open || shown) return
    let live = true
    agentApi.change(run.id, change.id).then(found => {
      if (!live) return
      setTexts(old => ({ ...found, again: !!old && (old.again || old.rev !== found.rev) }))
      setError('')
    }, e => { if (live) setError(e instanceof Error ? e.message : String(e)) })
    return () => { live = false }
  }, [open, shown, run.id, change.id, change.rev, tries])
  const seen = open && shown?.rev
  useEffect(() => { if (seen) onSeen(change.id, seen) }, [seen, change.id, onSeen])
  const name = plain(change.kind === 'rename' ? `${change.source ?? ''} → ${change.target ?? ''}` : change.source ?? change.target ?? '')
  const Icon = KIND_ICONS[change.kind]
  const text = shown && !change.binary && shown.before !== null && shown.after !== null ? { before: shown.before, after: shown.after } : null
  const label = `${t(`agent.folder.kind.${change.kind}`)}: ${name}`
  // deleting is one decision about the whole file: no ticks and no comments inside it
  const review = waits && text && change.kind !== 'delete' && text.before !== text.after
  return <details className="agent-change" data-state={change.state} open={open} onToggle={e => { if (e.currentTarget.open !== open) choose(e.currentTarget.open) }}>
    <summary>
      <Icon {...ICON} />
      <span className="agent-change__name">{name}</span>
      <span className="agent-change__kind">{t(`agent.folder.kind.${change.kind}`)}</span>
      {(change.added > 0 || change.removed > 0) && <span className="agent-change__lines" aria-label={(['added', 'removed'] as const).filter(kind => change[kind]).map(kind => t(`work.texts.${kind}`, { count: change[kind] })).join(', ')}>
        <span className="is-in">+{change.added}</span> <span className="is-out">−{change.removed}</span></span>}
      <span className="agent-badge" data-tone={waits ? 'wait' : change.state === 'stale' ? 'err' : change.state === 'rejected' ? undefined : 'ok'}>
        {t(unread ? 'agent.folder.unread' : `agent.folder.state.${change.partial ? 'partly' : change.state}`)}</span>
    </summary>
    {open && <div className="agent-change__body">
      {change.error && <ErrorNote>{plain(change.error)}</ErrorNote>}
      {error && !shown && <>
        <ErrorNote>{error}</ErrorNote>
        <button type="button" className="btn btn--secondary btn--sm" onClick={() => { setError(''); setTries(tries + 1) }}>{t('common.action.retry')}</button>
      </>}
      {waits && shown?.again && <p className="agent-change__again" role="status">{t('agent.folder.again')}</p>}
      {change.kind === 'rename' && <p>{t('agent.folder.moveTo', { name: plain(change.target ?? '') })}</p>}
      {change.kind === 'delete' && <p>{t('agent.folder.toTrash')}</p>}
      {!shown && !error && <Spinner />}
      {shown && !text && change.kind !== 'rename' && <p>{t('agent.folder.noText')}</p>}
      {review
        ? <ProposalReview key={`${change.id}-${change.rev}`} before={text.before} after={text.after} label={label} busy={busy}
            onAccept={left => act(true, change, left)} onReject={() => act(false, change)} onSend={(comments, left) => comment(change, comments, left)} />
        : <>
          {text && text.before !== text.after && <DiffView before={text.before} after={text.after} label={label} />}
          {(waits || change.state === 'stale') && <div className="library-tools">
            {waits && <button type="button" className="btn btn--primary" disabled={busy || !shown && !change.binary} onClick={() => act(true, change)}>{t('agent.folder.accept')}</button>}
            <button type="button" className="btn btn--secondary" disabled={busy} onClick={() => act(false, change)}>
              {t(waits ? 'agent.folder.reject' : 'agent.folder.dismiss')}</button>
          </div>}
        </>}
    </div>}
  </details>
}

/** One run of the folder agent: plan, tasks, changes, report and every step. */
export function AgentRunView({ run, live, onRun, onNew }: {
  run: AgentRun
  live: AgentLive | null
  /** The run after something the person did; it may be at work again. */
  onRun: (run: AgentRun) => void
  onNew: () => void
}) {
  const t = useT()
  const id = useId()
  const [plan, setPlan] = useState<{ of: string; text: string }>()
  const [wish, setWish] = useState('')
  const [busy, setBusy] = useState(false)
  const [stopping, setStopping] = useState(false)
  const [error, setError] = useState('')
  const root = useRef<HTMLElement>(null)
  const { status, active, changes } = run
  const planText = plan?.of === run.plan ? plan.text : run.plan
  const waiting = changes.filter(c => c.state === 'proposed')
  /** The version of each proposal that stood on the screen last. */
  const [seen, setSeen] = useState<Readonly<Record<number, number>>>({})
  const onSeen = useCallback((change: number, rev: number) => setSeen(old => old[change] === rev ? old : { ...old, [change]: rev }), [])
  const unread = waiting.filter(c => c.id in seen && seen[c.id] !== c.rev)
  const ready = waiting.filter(c => !unread.includes(c))
  const [chosen, choose] = useState<Readonly<Record<number, boolean>>>({})
  // the first one that waits is open
  const isOpen = (c: AgentChange) => chosen[c.id] ?? c === waiting[0]
  // an open one shows its new version in a moment
  const closed = unread.filter(c => !isOpen(c)).length
  useEffect(() => { if (!active) setStopping(false) }, [active])

  async function send(task: () => Promise<AgentRun>, then?: () => void) {
    setBusy(true)
    setError('')
    try {
      onRun(await task())
      then?.()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
      // the proposal or the state may be another one now
      await agentApi.run(run.id).then(onRun, () => { /* the message above says it */ })
    } finally {
      setBusy(false)
    }
  }
  const decide = (accept: boolean, picks: AgentChange[], left?: Place[]) => void send(() =>
    agentApi.decide(run.id, accept, picks.map(({ id, rev }) => ({ id, rev, ...(left?.length && { leave_out: left }) }))),
  // on to the next one; what was decided closes, and the page gets shorter
  () => requestAnimationFrame(() => {
    const next = root.current?.querySelector<HTMLElement>('[data-state=proposed] > summary') ?? root.current?.querySelector<HTMLElement>('.agent-change > summary')
    next?.focus({ preventScroll: true })
    next?.scrollIntoView({ block: 'center' })
  }))
  const comment = (change: AgentChange, comments: LineComment[], left: Place[]) => void send(() => agentApi.goOn(run.id, '', [
    ...comments.map(({ line, side, text }) => ({ change: change.id, line, side, text })),
    // a place without its tick is a comment too; these words are for the model
    ...left.map(([from, , start, end]) => ({ change: change.id, side: end > start ? 'new' as const : 'old' as const, line: (end > start ? start : from) + 1, text: 'Take back this change.' })),
  ].slice(0, 50)), () => { // up to where one sees it work
    toStart(root.current)
    root.current?.querySelector<HTMLElement>('h4')?.focus({ preventScroll: true })
  })

  const now = !active ? '' : stopping ? t('agent.folder.stopping')
    : live?.phase === 'waiting' ? live.reason || t('agent.folder.wait')
    : live?.phase === 'loading' ? t('agent.folder.loading')
    : live?.phase === 'reading' ? `${toolText('read', live.target)} …`
    : live?.tool ? `${toolText(live.tool, live.target)} …`
    : live?.tokens ? t('agent.folder.writing', { count: wordsIn(live.tokens) })
    : run.steps.length ? '' : t('agent.folder.begins')
  const last = run.steps.at(-1)

  return <section className="agent-run" ref={root} aria-labelledby={id + 'goal'}>
    <header className="agent-run__head">
      <h4 id={id + 'goal'} tabIndex={-1}>{run.goal}</h4>
      <div className="library-tools">
        <span className="agent-badge">{plain(run.folder_shown)}</span>
        <RightsBadge rights={run.rights} />
        <button type="button" className="btn btn--ghost btn--sm" disabled={active} onClick={onNew}>{t('agent.folder.another')}</button>
      </div>
    </header>

    <div className="agent-run__now" data-active={active || undefined}>
      <div>
        <p className="agent-run__status" role="status">
          {active ? <Spinner /> : status === 'plan' || status === 'done' && run.check?.reached == null ? <HelpCircle {...ICON} />
            : status === 'done' && run.check?.reached ? <Check {...ICON} /> : <CircleSlash {...ICON} />}
          <strong>{status === 'done' && run.check ? verdict(run) : t(`agent.folder.status.${status}`, { n: run.round, total: run.rounds_max })}</strong>
          {waiting.length > 0 && <span>{t('agent.folder.waits', { count: waiting.length })}</span>}
        </p>
        {/* changes every second: shown, not read out */}
        {active && <p className="agent-run__live">{now || last && toolText(last.tool, last.target)}</p>}
      </div>
      {active && <button type="button" className="btn btn--secondary" disabled={stopping} onClick={() => {
        setStopping(true)
        void send(() => agentApi.stop(run.id))
      }}><Square size={14} aria-hidden /> {t('agent.folder.stop')}</button>}
    </div>
    {run.check?.reason && !active && <p className="agent-run__why">{run.check.reason}</p>}
    {run.reason && !active && <p className="agent-run__why">{run.reason}</p>}
    {error && <ErrorNote>{error}</ErrorNote>}

    {status === 'plan' ? <div className="agent-plan">
      <label>{t('agent.folder.planText')}
        <textarea rows={Math.min(14, planText.split('\n').length + 2)} maxLength={8000} value={planText} disabled={busy}
          onChange={e => setPlan({ of: run.plan, text: e.target.value })} /></label>
      <p>{t('agent.folder.planHint')}</p>
      <div className="library-tools">
        <button type="button" className="btn btn--primary" disabled={busy || !planText.trim()} onClick={() => void send(() => agentApi.plan(run.id, 'start', planText))}>{t('agent.folder.planStart')}</button>
        <button type="button" className="btn btn--secondary" disabled={busy} onClick={() => void send(() => agentApi.plan(run.id, 'discard', ''))}>{t('agent.folder.planNo')}</button>
      </div>
    </div> : <>
      {run.tasks.length > 0 && <>
        <h5>{t('agent.folder.tasks')}</h5>
        <ul className="agent-tasks">{run.tasks.map((task, n) => {
          const state = task.unsure ? 'unsure' : task.state === 'doing' && !active ? 'begun' : task.state
          const Icon = TASK_ICONS[state]
          return <li key={n} data-state={task.state}><Icon {...ICON} /><span>{task.title}</span> <span className="agent-tasks__state">{t(`agent.folder.task.${state}`)}</span></li>
        })}</ul>
        {run.check?.reached && !active && run.tasks.some(task => task.state !== 'done') && <p>{t(run.tasks.some(task => task.unsure) ? 'agent.folder.tasksUnsure' : 'agent.folder.tasksOpen')}</p>}
      </>}
      {run.report && <>
        <h5>{t('agent.folder.report')}</h5>
        <div className="agent-report"><Markdown text={run.report} /></div>
      </>}
      {run.files && run.readable > 0 && !active && <p>
        {t('agent.folder.opened', { count: run.opened, total: run.readable })}
        {run.files.more && ` ${t('agent.folder.in.more', { count: run.files.change + run.files.read + run.files.none })}`}
      </p>}
      {changes.length > 0 && <>
        <h5>{t('agent.folder.changes')}</h5>
        {waiting.length > 1 && <>
          {closed > 0 && <p>{t('agent.folder.leftOut', { count: closed })}</p>}
          <div className="library-tools">
            <button type="button" className="btn btn--primary" disabled={busy || !ready.length} onClick={() => decide(true, ready)}>{t('agent.folder.all', { count: ready.length })}</button>
            <button type="button" className="btn btn--secondary" disabled={busy} onClick={() => decide(false, waiting)}>{t('agent.folder.none')}</button>
          </div>
        </>}
        <div className="agent-changes">{changes.map(change => <Change key={change.id} run={run} change={change} open={isOpen(change)} choose={open => choose(old => ({ ...old, [change.id]: open }))}
          unread={unread.includes(change)} busy={busy} onSeen={onSeen}
          act={(accept, one, left) => decide(accept, [one], left)} comment={comment} />)}</div>
      </>}
      <div className="agent-wish">
        <label>{t(active ? 'agent.folder.wishNow' : 'agent.folder.wishNext')}
          <textarea rows={2} maxLength={6000} value={wish} disabled={busy} onChange={e => setWish(e.target.value)} /></label>
        {active && <p>{t(run.waiting_wishes ? 'agent.folder.wishWaits' : 'agent.folder.wishNowHint')}</p>}
        <button type="button" className="btn btn--secondary btn--sm" disabled={busy || !wish.trim() && (active || run.check?.reached === true)}
          onClick={() => void send(() => agentApi.goOn(run.id, wish), () => setWish(''))}>{t(active ? 'agent.folder.wishSend' : 'agent.folder.wishGo')}</button>
      </div>
      {run.plan && <details><summary>{t('agent.folder.planTitle')}</summary><p className="agent-text">{run.plan}</p></details>}
    </>}
    {run.skipped.length > 0 && <details>
      <summary>{t('agent.folder.skipped', { count: run.skipped.length + (run.skipped_more ?? 0) })}</summary>
      <ul className="agent-skipped">{run.skipped.map(s => <li key={s.path}>{plain(s.path)}: {t(`agent.folder.why.${s.why}`)}</li>)}
        {run.skipped_more > 0 && <li>{t('agent.folder.skippedMore', { count: run.skipped_more })}</li>}</ul>
    </details>}
    {run.steps.length > 0 && <details className="agent-log">
      <summary>{t('agent.folder.log', { count: run.steps.length })}</summary>
      <button type="button" className="btn btn--secondary btn--sm" onClick={() => downloadText(`agent-${run.folder_name}-${run.created.slice(0, 10)}.md`, runMarkdown(run))}>
        <Download size={14} aria-hidden /> {t('agent.folder.saveLog')}</button>
      <ol>{run.steps.map(step => <li key={step.n} data-ok={step.ok}>
        <span className="agent-log__what">{toolText(step.tool, step.target)}</span>
        <span className="agent-log__meta">{stepMeta(step)}</span>
        {step.note && <span className="agent-log__note">{plain(step.note)}</span>}
        {step.result && <details><summary>{t('agent.folder.result')}</summary><pre>{plain(step.result)}</pre></details>}
      </li>)}</ol>
    </details>}
  </section>
}
