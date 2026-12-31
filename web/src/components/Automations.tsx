import { useEffect, useState } from 'react'
import { request } from '../api/client'
import { formatDate, useT } from '../i18n'
import { useDraft } from '../lib/drafts'
import type { FlowNode } from '../lib/flow'
import { lineByLine } from '../lib/results'
import { SCHEDULE_EVENT, SHOW_RESULT_EVENT, takeWanted, when, type Scheduled, type ScheduleRun } from '../lib/schedules'
import { errorText } from '../state/studio'
import { EditSchedule, type ScheduleTools } from './ScheduleEdit'
import { scheduleBody, ScheduleForm, scheduleGap, type ScheduleDraft, type ScheduleWork } from './ScheduleForm'
import { FlowWords, StepWords } from './FlowNodes'
import { Markdown } from './Markdown'
import { ResultActions } from './ResultActions'
import { Go } from './ToolPane'
import { useToast } from './ui'
import './schedules.css'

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
  send: (path: string, body: object, method?: 'PUT') => Promise<Scheduled[] | null>
  /** The entry the last error is about, '': the new one */
  failed: string
  /** A result a notification points to, until it is on screen */
  target?: { id: string; at: number }
  shown: () => void
}

/** The schedules on the server. `active`: they are on screen, only then the list follows the server. */
export function useSchedules(active: boolean): Schedules {
  const [items, setItems] = useState<Scheduled[]>([])
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [failed, setFailed] = useState('')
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
  async function send(path: string, body: object, method: 'POST' | 'PUT' = 'POST') {
    setSaving(true)
    setError('')
    setFailed(method === 'PUT' ? path : '')
    try {
      const res = await request(endpoint + path, { method, body: JSON.stringify(body) })
      const now: Scheduled[] = await res.json()
      setItems(now)
      return now
    } catch (e) { setError(errorText(e)); return null }
    finally { setSaving(false) }
  }
  return { items, saving, error, failed, unread, send, target, shown: () => aim(undefined) }
}

/** What is planned already, with the results. It stands above the form for a new one. */
export function ScheduleCards({ schedules, tools, busy, blocked = null, locks = false }: { schedules: Schedules; tools: ScheduleTools; busy: boolean
  /** Why schedules may not run, null: they may. */
  blocked?: string | null
  /** The Enterprise mode locks Studio after a while; schedules wait then. */
  locks?: boolean
}) {
  const t = useT()
  const { items, saving, unread, target, shown } = schedules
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
        {items.map(item => <Entry key={item.id} item={item} schedules={schedules} tools={tools} busy={busy || saving} />)}
      </fieldset>
      <h4>{t('work.schedule.create')}</h4>
    </>}
  </>
}

/** Name, time and what happens with the result. What runs is entered above it (Workspace.tsx). */
export function NewSchedule({ schedules, spec, nodes, graph, draft, setDraft, busy, files }: { schedules: Schedules; nodes: FlowNode[]; spec: Omit<ScheduleWork, 'name' | 'nodes'>; busy: boolean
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
  const { items, saving, error, failed, send } = schedules
  const work = { ...spec, name, nodes: graph ? nodes : null }
  const missing = scheduleGap(work, draft)
  const add = async () => {
    const now = await send('', scheduleBody(work, draft))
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
    {error && !failed && <p role="alert">{error}</p>}
  </>
}

/** How it stands with an entry, in one or two sentences. */
function State({ item }: { item: Scheduled }) {
  const t = useT()
  const over = !!item.once && !item.enabled && new Date(item.once).getTime() <= Date.now()
  const reason = item.waiting && t(`work.schedule.wait.${item.waiting}`)
  const more = !!item.files_waiting && <p role="status">{t('work.schedule.filesWait', { count: item.files_waiting })}</p>
  if (item.running) return <><p role="status">{item.waiting ? reason : t('models.workspace.running')}{item.file && ' · ' + item.file}</p>{more}</>
  return <>
    <p>{item.enabled ? !item.watch ? t('models.workspace.next') + ' ' + date(item.next)
        : item.looked ? t('connect.schedule.watching', { time: time(item.looked) }) : t('connect.schedule.watchingSoon')
      : over ? t('connect.schedule.over') : t('models.workspace.paused')}</p>
    {more}
    {item.manual ? <p role="status">{reason ? t('connect.schedule.manualWaits', { reason })
        : item.manual * 1000 > Date.now() ? t('work.schedule.retry', { date: date(item.manual) }) : t('connect.schedule.manualSoon')}</p>
      : item.enabled && (reason ? <p>{item.watch && item.waiting !== 'busy' ? t('connect.schedule.watchWaits', { reason }) : t('work.schedule.waiting', { reason })}</p>
        : !!item.tries && <p>{t('work.schedule.retry', { date: date(item.next) })}</p>)}
    {item.note && (item.note.error ? <p role="alert">{item.note.error}</p> : <p role="status">{t('connect.schedule.nothingNew', { time: time(item.note.at) })}</p>)}
  </>
}

function Entry({ item, schedules, tools, busy }: { item: Scheduled; schedules: Schedules; tools: ScheduleTools; busy: boolean }) {
  const t = useT()
  const toast = useToast()
  const { send, error, failed } = schedules
  const path = '/' + encodeURIComponent(item.id)
  const act = (action: Action) => void send(`${path}/${action}`, {})
  /** The entry as it was when the person began to change it: the list goes on following the server. */
  const [editing, edit] = useState<Scheduled>()
  const remove = <button className="btn btn--ghost btn--sm" onClick={() => {
    if (window.confirm(t('models.workspace.removeSchedule'))) act('remove')
  }}>{t('models.library.remove')}</button>
  if (item.damaged !== undefined) return <article>
    <strong>{item.name}</strong>
    <p role="alert">{t('backup.schedule.damaged')}</p><pre>{JSON.stringify(item.damaged, null, 2)}</pre>{remove}
  </article>
  const card = 'schedule-' + item.id
  if (editing) return <article id={card} tabIndex={-1} className="schedule-editing" aria-label={item.name}>
    <EditSchedule item={editing} tools={tools} busy={busy} error={failed === path ? error : ''} save={async body => {
      const done = !!await send(path, body, 'PUT')
      if (done) toast(t('work.schedule.edited', { name: (body as { name: string }).name }))
      return done
    }} close={() => {
      edit(undefined)
      requestAnimationFrame(() => {
        document.getElementById(card)?.scrollIntoView({ block: 'nearest' })
        document.getElementById(card)?.focus({ preventScroll: true })
      })
    }} />
  </article>
  const over = !!item.once && new Date(item.once).getTime() <= Date.now()
  return <article id={card} tabIndex={-1} aria-label={item.name}>
    <h5>{item.name}</h5>
    <p className="schedule-when-it-runs">{when(item, item.shown?.watch)}</p>
    <State item={item} />
    {item.read && <p className="schedule-note">{t(item.read.file ? 'work.schedule.readsFile' : 'work.schedule.readsAll', { folder: item.shown?.read ?? item.read.folder, file: item.read.file ?? '' })}</p>}
    {(item.shown?.save || item.notify) && <p className="schedule-note">{[item.shown?.save && t('connect.schedule.savesTo', { folder: item.shown.save }),
      item.notify && t('connect.schedule.notifies')].filter(Boolean).join(' ')}</p>}
    <div className="library-tools">
      {item.running || item.manual
        ? <button className="btn btn--secondary btn--sm" onClick={() => act('stop')}>{t('connect.schedule.stop')}</button>
        : <button className="btn btn--secondary btn--sm" onClick={() => act('run')}>{t(item.watch ? 'connect.schedule.lookNow' : 'connect.schedule.runNow')}</button>}
      {(item.enabled || !over) && <button className="btn btn--secondary btn--sm" onClick={() => act(item.enabled ? 'pause' : 'resume')}>
        {item.enabled ? t('models.workspace.pause') : t('models.workspace.resume')}
      </button>}
      <button className="btn btn--secondary btn--sm" onClick={() => edit(item)}>{t('work.schedule.change')}</button>
      {remove}
    </div>
    <details><summary>{t('work.schedule.content')}</summary>
      {item.graph ? <><FlowWords nodes={item.graph} /><p>{t('models.workspace.graphResults')}</p></> : <StepWords steps={item.steps} />}
      {item.model && <p className="schedule-note">{t('work.schedule.withModel', { model: tools.nameOf(item.model) })}</p>}
      {item.text && <pre>{item.text}</pre>}</details>
    {item.history.map(h => <details key={h.at} id={place(item, h)}>
      <summary>{[date(h.at), t(h.error ? 'work.schedule.failed' : 'work.schedule.result'), h.file].filter(Boolean).join(' · ')}</summary>
      {h.late && <p>{t('connect.schedule.late', { date: date(h.late) })}</p>}
      {h.by_hand && <p>{t('connect.schedule.byHand')}</p>}
      {h.error && <p className="result-error">{h.error}</p>}
      {h.read && <p>{t('work.schedule.read', { count: h.read.length, files: h.read.join(', ') })}</p>}
      {!!h.unread?.length && <p>{t('work.schedule.unread', { files: h.unread.join(', ') })}</p>}
      {!!h.left && <p>{t('work.schedule.left', { count: h.left })}</p>}
      {h.file_cut && <p>{t(h.read && h.read.length > 1 ? 'work.schedule.lastCut' : 'connect.schedule.fileCut')}</p>}
      {h.sources && <p>{h.sources.length ? t('work.sources.used', { count: h.sources.length, files: [...new Set(h.sources)].join(', ') }) : t('work.sources.none')}</p>}
      {h.truncated && <p className="result-cut">{t('work.schedule.cut')}{item.save && ' ' + t('connect.schedule.cutNotSaved')}</p>}
      {h.shortened && <p>{t('work.schedule.shortened')}</p>}
      {h.saved && <p>{t('connect.schedule.saved', { path: h.saved })}</p>}
      {h.save_error && <p className="result-error">{h.save_error}</p>}
      {h.empty ? <p>{t('work.schedule.empty')}</p> : h.text && <>
        <div className="result-card__text md"><Markdown answer text={h.lines ? lineByLine(h.text) : h.text} /></div>
        <ResultActions text={h.text} title={item.name} lines={h.lines} />
      </>}
      {h.model && <p className="schedule-note">{t('work.schedule.ranWith', { model: tools.nameOf(h.model) })}</p>}
    </details>)}
  </article>
}
