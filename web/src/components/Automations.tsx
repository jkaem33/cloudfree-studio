import { useEffect, useState } from 'react'
import { request } from '../api/client'
import { formatDate, useT, type MessageKey } from '../i18n'
import { useDraft } from '../lib/drafts'
import { validFlow, type FlowNode } from '../lib/flow'
import { SCHEDULE_EVENT, SHOW_RESULT_EVENT, takeWanted, when, type Scheduled, type ScheduleRun } from '../lib/schedules'
import { errorText } from '../state/studio'
import { scheduleBody, ScheduleForm, scheduleGap, type ScheduleDraft } from './ScheduleForm'
import { Markdown } from './Markdown'
import { Go } from './ToolPane'
import { useToast } from './ui'
import './schedules.css'

type Spec = { name: string; steps: string[]; text: string; profile: string; knowledge: boolean; folders?: string[] }
type Action = 'pause' | 'resume' | 'remove' | 'run' | 'stop'
const endpoint = '/api/workspace/schedules'
const date = (seconds: number) => formatDate(new Date(seconds * 1000), { dateStyle: 'medium', timeStyle: 'short' })
const time = (seconds: number) => formatDate(new Date(seconds * 1000), { timeStyle: 'short' })
const place = (item: Scheduled, run: ScheduleRun) => `run-${item.id}-${run.at}`

export interface Schedules {
  items: Scheduled[]
  saving: boolean
  error: string
  unread: string
  /** The list as it is afterwards, null: the server did not take it. */
  send: (path: string, body: object) => Promise<Scheduled[] | null>
  /** A result a notification points to, until it is on screen */
  target?: { id: string; at: number }
  shown: () => void
}

/** The schedules on the server. `active`: they are on screen, only then the list follows the server. */
export function useSchedules(active: boolean): Schedules {
  const [items, setItems] = useState<Scheduled[]>([])
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [unread, setUnread] = useState('')
  const [target, aim] = useState<{ id: string; at: number }>()
  useEffect(() => {
    const show = () => {
      const found = takeWanted()
      if (found) aim(found)
    }
    show()
    window.addEventListener(SHOW_RESULT_EVENT, show)
    return () => window.removeEventListener(SHOW_RESULT_EVENT, show)
  }, [])
  useEffect(() => {
    if (!active || saving) return
    const controller = new AbortController()
    async function read() {
      try {
        const res = await request(endpoint, {signal: controller.signal})
        const data = await res.json()
        if (controller.signal.aborted) return
        setItems(data)
        setUnread('')
      } catch (e) { if (!controller.signal.aborted) setUnread(errorText(e)) }
    }
    void read()
    const timer = setInterval(read, 15000)
    window.addEventListener(SCHEDULE_EVENT, read)
    return () => { controller.abort(); clearInterval(timer); window.removeEventListener(SCHEDULE_EVENT, read) }
  }, [active, saving])
  async function send(path: string, body: object) {
    setSaving(true)
    setError('')
    try {
      const res = await request(endpoint + path, { method: 'POST', body: JSON.stringify(body) })
      const now: Scheduled[] = await res.json()
      setItems(now)
      return now
    } catch (e) { setError(errorText(e)); return null }
    finally { setSaving(false) }
  }
  return { items, saving, error, unread, send, target, shown: () => aim(undefined) }
}

/** What is planned already, with the results. It stands above the form for a new one. */
export function ScheduleCards({ schedules, busy, blocked = null, locks = false }: { schedules: Schedules; busy: boolean
  /** Why schedules may not run, null: they may. */
  blocked?: string | null
  /** The Enterprise mode locks Studio after a while; schedules wait then. */
  locks?: boolean
}) {
  const t = useT()
  const { items, saving, unread, send, target, shown } = schedules
  useEffect(() => {
    const run = target && document.getElementById(`run-${target.id}-${target.at}`)
    if (!run) return
    shown();
    (run as HTMLDetailsElement).open = true
    run.scrollIntoView({ block: 'center' })
    run.querySelector('summary')?.focus({ preventScroll: true })
  })
  if (blocked) return <p className="tool-need">{blocked}</p>
  return <>
    {locks && <p>{t('work.schedule.locked')}</p>}
    {unread && <p role="alert">{unread}</p>}
    {items.length > 0 && <>
      <h4>{t('work.schedule.existing')}</h4>
      <fieldset disabled={busy || saving} className="schedule-cards">
        {items.map(item => <Entry key={item.id} item={item} act={action => void send(`/${encodeURIComponent(item.id)}/${action}`, {})} />)}
      </fieldset>
      <h4>{t('work.schedule.create')}</h4>
    </>}
  </>
}

/** Name, time and what happens with the result. What runs is entered above it (Workspace.tsx). */
export function NewSchedule({ schedules, spec, nodes, graph, draft, setDraft, busy, files }: { schedules: Schedules; nodes: FlowNode[]; spec: Omit<Spec, 'name'>; busy: boolean
  /** The workflow with branches runs instead of the steps. */
  graph: boolean
  draft: ScheduleDraft
  setDraft: (draft: ScheduleDraft) => void
  /** Folders may be used (not in Enterprise). */
  files: boolean
}) {
  const t = useT()
  const [name, setName] = useDraft('work.name')
  const toast = useToast()
  const { items, saving, error, send } = schedules
  const fromFile = draft.kind === 'file'
  const invalid = graph ? !validFlow(nodes) || nodes.some(n => n.kind === 'infer' && !n.instruction.trim())
    : !spec.steps.length || spec.steps.length > 12 || spec.steps.some(s => s.length > 4000)
  const missing: MessageKey | null = !fromFile && !spec.text.trim() ? 'work.schedule.needText' : !fromFile && spec.text.length > 50000 ? 'work.schedule.longText'
    : graph && nodes.some(n => n.output || n.kind === 'team') ? 'models.workspace.approvalRequired'
    : invalid ? graph ? 'work.schedule.needGraph' : 'work.schedule.needSteps'
    : !name.trim() || name.length > 100 ? 'work.schedule.needName' : scheduleGap(draft)
  const add = async () => {
    const now = await send('', { ...spec, name, ...(graph ? { graph: nodes.map(n => ({ ...n, position: undefined })), steps: [] } : {}),
      ...(fromFile && { text: '' }), ...scheduleBody(draft), approved: true })
    if (!now) return
    toast(t('work.schedule.added', { name }))
    setName('')
    // it stands above the form, and everything about it happens there
    const fresh = now.find(item => !items.some(old => old.id === item.id))
    if (fresh) requestAnimationFrame(() => {
      const card = document.getElementById('schedule-' + fresh.id)
      card?.scrollIntoView({ block: 'center' })
      card?.focus({ preventScroll: true })
    })
  }
  return <>
    <h4>{t('work.schedule.plan')}</h4>
    <fieldset disabled={busy || saving} className="schedule-form">
      <label className="field-short">{t('work.schedule.name')} <input type="text" maxLength={100} value={name} placeholder={t('work.schedule.nameExample')} onChange={event => setName(event.target.value)} /></label>
      <ScheduleForm draft={draft} change={setDraft} files={files} />
    </fieldset>
    <Go label={t('models.workspace.scheduleGo')} disabled={busy || saving} why={missing && t(missing)} onClick={() => void add()} />
    {error && <p role="alert">{error}</p>}
  </>
}

/** How it stands with an entry, in one or two sentences. */
function State({ item }: { item: Scheduled }) {
  const t = useT()
  const over = !!item.once && !item.enabled && new Date(item.once).getTime() <= Date.now()
  const reason = item.waiting && t(`work.schedule.wait.${item.waiting}`)
  if (item.running) return <p role="status">{item.waiting ? reason : t('models.workspace.running')}{item.file && ' · ' + item.file}</p>
  return <>
    <p>{item.enabled ? !item.watch ? t('models.workspace.next') + ' ' + date(item.next)
        : item.looked ? t('connect.schedule.watching', { time: time(item.looked) }) : t('connect.schedule.watchingSoon')
      : over ? t('connect.schedule.over') : t('models.workspace.paused')}</p>
    {item.manual ? <p role="status">{reason ? t('connect.schedule.manualWaits', { reason })
        : item.manual * 1000 > Date.now() ? t('work.schedule.retry', { date: date(item.manual) }) : t('connect.schedule.manualSoon')}</p>
      : item.enabled && (reason ? <p>{item.watch && item.waiting !== 'busy' ? t('connect.schedule.watchWaits', { reason }) : t('work.schedule.waiting', { reason })}</p>
        : !!item.tries && <p>{t('work.schedule.retry', { date: date(item.next) })}</p>)}
    {item.note && (item.note.error ? <p role="alert">{item.note.error}</p> : <p role="status">{t('connect.schedule.nothingNew', { time: time(item.note.at) })}</p>)}
  </>
}

function Entry({ item, act }: { item: Scheduled; act: (action: Action) => void }) {
  const t = useT()
  const remove = <button className="btn btn--ghost btn--sm" onClick={() => {
    if (window.confirm(t('models.workspace.removeSchedule'))) act('remove')
  }}>{t('models.library.remove')}</button>
  if (item.damaged !== undefined) return <article>
    <strong>{item.name}</strong>
    <p role="alert">{t('backup.schedule.damaged')}</p><pre>{JSON.stringify(item.damaged, null, 2)}</pre>{remove}
  </article>
  const over = !!item.once && new Date(item.once).getTime() <= Date.now()
  return <article id={'schedule-' + item.id} tabIndex={-1} aria-label={item.name}>
    <h5>{item.name}</h5>
    <p className="schedule-when-it-runs">{when(item, item.shown?.watch)}</p>
    <State item={item} />
    {(item.shown?.save || item.notify) && <p className="schedule-note">{[item.shown?.save && t('connect.schedule.savesTo', { folder: item.shown.save }),
      item.notify && t('connect.schedule.notifies')].filter(Boolean).join(' ')}</p>}
    <div className="library-tools">
      {item.running || item.manual
        ? <button className="btn btn--secondary btn--sm" onClick={() => act('stop')}>{t('connect.schedule.stop')}</button>
        : <button className="btn btn--secondary btn--sm" onClick={() => act('run')}>{t(item.watch ? 'connect.schedule.lookNow' : 'connect.schedule.runNow')}</button>}
      {(item.enabled || !over) && <button className="btn btn--secondary btn--sm" onClick={() => act(item.enabled ? 'pause' : 'resume')}>
        {item.enabled ? t('models.workspace.pause') : t('models.workspace.resume')}
      </button>}
      {remove}
    </div>
    <details><summary>{t('work.schedule.content')}</summary>{item.graph?<Review nodes={item.graph}/>:<pre>{item.steps.join('\n')}</pre>}{item.text && <pre>{item.text}</pre>}</details>
    {item.history.map(h => <details key={h.at} id={place(item, h)}>
      <summary>{[date(h.at), t(h.error ? 'work.schedule.failed' : 'work.schedule.result'), h.file, h.model].filter(Boolean).join(' · ')}</summary>
      {h.late && <p>{t('connect.schedule.late', { date: date(h.late) })}</p>}
      {h.by_hand && <p>{t('connect.schedule.byHand')}</p>}
      {h.error && <p className="result-error">{h.error}</p>}
      {h.file_cut && <p>{t('connect.schedule.fileCut')}</p>}
      {h.sources && <p>{h.sources.length ? t('work.sources.used', { count: h.sources.length, files: [...new Set(h.sources)].join(', ') }) : t('work.sources.none')}</p>}
      {h.truncated && <p className="result-cut">{t('work.schedule.cut')}{item.save && ' ' + t('connect.schedule.cutNotSaved')}</p>}
      {h.shortened && <p>{t('work.schedule.shortened')}</p>}
      {h.saved && <p>{t('connect.schedule.saved', { path: h.saved })}</p>}
      {h.save_error && <p className="result-error">{h.save_error}</p>}
      {h.empty ? <p>{t('work.schedule.empty')}</p> : h.text && <div className="result-card__text md"><Markdown answer text={h.text} /></div>}
    </details>)}
  </article>
}

/** The steps of a workflow in words. */
export function Review({nodes}:{nodes:FlowNode[]}) {
  const t=useT()
  return <>
    <p>{t('models.workspace.graphResults')}</p>
    {nodes.map(n=><div key={n.id}>
      <strong>{t('models.workspace.step')} {n.id} · {t(`models.workspace.${n.kind}`)}</strong>
      <p>{t('work.flow.uses',{what:n.parents.length?n.parents.map(id=>t('models.workspace.step')+' '+id).join(' + '):t('work.input.text')})}</p>
      {n.condition && <p>{n.invert?t('models.workspace.invert')+' · ':''}{t('models.workspace.contains')} · {n.condition}</p>}
      <p>{t('models.workspace.repeat')} · {n.repeat} {n.kind==='infer' && t('models.workspace.retries')+' · '+n.retries}</p>
      {(n.kind==='infer'||n.kind==='substitute') && <pre>{n.instruction}</pre>}
    </div>)}
  </>
}
