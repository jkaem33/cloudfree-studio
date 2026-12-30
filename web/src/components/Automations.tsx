import { useEffect, useId, useRef, useState } from 'react'
import { request } from '../api/client'
import { formatDate, useT, type MessageKey } from '../i18n'
import { validFlow, type FlowNode } from '../lib/flow'
import { SCHEDULE_EVENT, SHOW_RESULT_EVENT, takeWanted, when, type Scheduled, type ScheduleRun } from '../lib/schedules'
import { errorText } from '../state/studio'
import { newSchedule, scheduleBody, ScheduleForm, scheduleGap } from './ScheduleForm'
import './schedules.css'

type Spec = { name: string; steps: string[]; text: string; profile: string; knowledge: boolean; folders?: string[] }
type Action = 'pause' | 'resume' | 'remove' | 'run' | 'stop'
const endpoint = '/api/workspace/schedules'
const date = (seconds: number) => formatDate(new Date(seconds * 1000), { dateStyle: 'medium', timeStyle: 'short' })
const time = (seconds: number) => formatDate(new Date(seconds * 1000), { timeStyle: 'short' })
const place = (item: Scheduled, run: ScheduleRun) => `run-${item.id}-${run.at}`

export function Automations({ spec, busy, nodes, blocked = null, locks = false }: { nodes:FlowNode[]; spec: Spec; busy: boolean
  /** Why schedules may not run, null: they may. */
  blocked?: string | null
  /** The Enterprise mode locks Studio after a while; schedules wait then. It also uses no folders. */
  locks?: boolean
}) {
  const t = useT()
  const why = useId()
  const box = useRef<HTMLDetailsElement>(null)
  const [isGraph,chooseGraph]=useState(false)
  const invalid=isGraph ? !validFlow(nodes) || nodes.some(n=>n.output||n.kind==='team'||n.kind==='infer'&&!n.instruction.trim()) :
    !spec.steps.length || spec.steps.length>12 || spec.steps.some(s=>s.length>4000)
  const [draft, setDraft] = useState(newSchedule)
  const [items, setItems] = useState<Scheduled[]>([])
  const [expanded, setExpanded] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [unread, setUnread] = useState('')
  /** A result a notification points to, until it is on screen */
  const [target, aim] = useState<{ id: string; at: number }>()
  const fromFile = draft.kind === 'file'
  const missing: MessageKey | null = !spec.name.trim() || spec.name.length > 100 ? 'work.schedule.needName'
    : !fromFile && !spec.text.trim() ? 'work.schedule.needText' : !fromFile && spec.text.length > 50000 ? 'work.schedule.longText'
    : invalid ? isGraph ? 'work.schedule.needGraph' : 'work.schedule.needSteps' : scheduleGap(draft)
  useEffect(() => {
    const show = () => {
      const found = takeWanted()
      if (!found) return
      if (box.current) box.current.open = true
      setExpanded(true)
      aim(found)
    }
    show()
    window.addEventListener(SHOW_RESULT_EVENT, show)
    return () => window.removeEventListener(SHOW_RESULT_EVENT, show)
  }, [])
  useEffect(() => {
    const run = target && document.getElementById(`run-${target.id}-${target.at}`)
    if (!run) return
    aim(undefined);
    (run as HTMLDetailsElement).open = true
    run.scrollIntoView({ block: 'center' })
    run.querySelector('summary')?.focus({ preventScroll: true })
  }, [target, items])
  useEffect(() => {
    if (!expanded || saving || blocked) return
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
  }, [expanded, saving, blocked])

  async function send(path: string, body: object) {
    setSaving(true)
    setError('')
    try {
      const res = await request(endpoint + path, { method: 'POST', body: JSON.stringify(body) })
      setItems(await res.json())
    } catch (e) { setError(errorText(e)) }
    finally { setSaving(false) }
  }
  const add = () => send('', { ...spec, ...(isGraph ? {graph:nodes.map(n=>({...n,position:undefined})),steps:[]} : {}),
    ...(fromFile && { text: '' }), ...scheduleBody(draft), approved: true })

  return <details ref={box} onToggle={e => { if (e.target === e.currentTarget) setExpanded(e.currentTarget.open) }}>
    <summary>{t('models.workspace.schedules')}</summary>
    <p>{t('models.workspace.automationHint')}</p>
    {locks && !blocked && <p>{t('work.schedule.locked')}</p>}
    {blocked ? <p>{blocked}</p> : <fieldset disabled={busy || saving} className="layer-tools">
      <label><input type="checkbox" checked={isGraph} onChange={e=>chooseGraph(e.target.checked)}/> {t('models.workspace.scheduleGraph')}</label>
      {isGraph && nodes.some(n=>n.output||n.kind==='team') && <p>{t('models.workspace.approvalRequired')}</p>}
      <ScheduleForm draft={draft} change={setDraft} files={!locks} />
      <details key={String(isGraph)}>
        <summary>{t('models.workspace.review')} · {spec.name || t('models.workspace.name')}</summary>
        {fromFile ? <p>{t('connect.schedule.fileInput')}</p> : <pre>{spec.text}</pre>}
        {isGraph ? <Review nodes={nodes}/> : <ol>{spec.steps.map((s,i) => <li key={i}>{s}</li>)}</ol>}
        {spec.knowledge && <p>{t('models.workspace.allowKnowledge')}</p>}
        {missing && <p id={why}>{t(missing)}</p>}
        <button className="btn btn--secondary" disabled={!!missing} aria-describedby={missing ? why : undefined}
          onClick={() => void add()}>{t('models.workspace.scheduleGo')}</button>
      </details>
      {items.map(item => <Entry key={item.id} item={item} act={action => void send(`/${item.id}/${action}`, {})} />)}
    </fieldset>}
    {unread && <p role="alert">{unread}</p>}
    {error && <p role="alert">{error}</p>}
  </details>
}

/** How it stands with an entry, in one or two sentences. */
function State({ item }: { item: Scheduled }) {
  const t = useT()
  const over = !!item.once && !item.enabled && new Date(item.once).getTime() <= Date.now()
  const reason = item.waiting && t(`work.schedule.wait.${item.waiting}`)
  if (item.running) return <p role="status">{t('models.workspace.running')}{item.file && ' · ' + item.file}</p>
  return <>
    <p>{item.enabled ? !item.watch ? t('models.workspace.next') + ' ' + date(item.next)
        : item.looked ? t('connect.schedule.watching', { time: time(item.looked) }) : t('connect.schedule.watchingSoon')
      : over ? t('connect.schedule.over') : t('models.workspace.paused')}</p>
    {item.manual ? <p role="status">{reason ? t('connect.schedule.manualWaits', { reason })
        : item.manual * 1000 > Date.now() ? t('work.schedule.retry', { date: date(item.manual) }) : t('connect.schedule.manualSoon')}</p>
      : item.enabled && (reason ? <p>{item.watch ? t('connect.schedule.watchWaits', { reason }) : t('work.schedule.waiting', { reason })}</p>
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
  return <article>
    <strong>{item.name} · {when(item, item.shown?.watch)}</strong>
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
    <details><summary>{t('models.workspace.steps')}</summary>{item.graph?<Review nodes={item.graph}/>:<pre>{item.steps.join('\n')}</pre>}{item.text && <pre>{item.text}</pre>}</details>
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
      {h.empty ? <p>{t('work.schedule.empty')}</p> : h.text && <pre>{h.text}</pre>}
    </details>)}
  </article>
}

function Review({nodes}:{nodes:FlowNode[]}) {
  const t=useT()
  return <>
    <p>{t('models.workspace.graphResults')}</p>
    {nodes.map(n=><div key={n.id}>
      <strong>{n.parents.length?n.parents.map(id=>'#'+id).join(' + '):t('models.workspace.source')} → #{n.id} · {t(`models.workspace.${n.kind}`)}</strong>
      {n.condition && <p>{n.invert?t('models.workspace.invert')+' · ':''}{t('models.workspace.contains')} · {n.condition}</p>}
      <p>{t('models.workspace.repeat')} · {n.repeat} {n.kind==='infer' && t('models.workspace.retries')+' · '+n.retries}</p>
      {(n.kind==='infer'||n.kind==='substitute') && <pre>{n.instruction}</pre>}
    </div>)}
  </>
}
