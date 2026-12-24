import {validFlow,type FlowNode} from '../lib/flow'
import { useEffect, useId, useState } from 'react'
import { request } from '../api/client'
import { formatDate, useT, type MessageKey } from '../i18n'
import { errorText } from '../state/studio'

type Spec = { graph?:FlowNode[]; name: string; steps: string[]; text: string; profile: string; knowledge: boolean; folders?: string[] }
type Scheduled = Spec & { id: string; enabled: boolean; next: number; running: boolean; minutes: number
  /** Why a due entry does not start right now. */
  waiting?: 'battery' | 'paused' | 'update' | 'busy' | 'space' | 'check' | null
  /** Failed attempts since the last regular run. */
  tries?: number
  history: {at: number; sources?: string[]; text?: string; model?: string; error?: string; truncated?: boolean; shortened?: boolean; empty?: boolean}[]
  /** The entry as it stands in the file when Studio could not read it (switched off). */
  damaged?: unknown }
const endpoint = '/api/workspace/schedules'
const date = (seconds: number) => formatDate(new Date(seconds * 1000), { dateStyle: 'medium', timeStyle: 'short' })

export function Automations({ spec, busy, nodes, blocked = null, locks = false }: { nodes:FlowNode[]; spec: Spec; busy: boolean
  /** Why schedules may not run, null: they may. */
  blocked?: string | null
  /** The Enterprise mode locks Studio after a while; schedules wait then. */
  locks?: boolean
}) {
  const t = useT()
  const why = useId()
  const [isGraph,chooseGraph]=useState(false)
  const invalid=isGraph ? !validFlow(nodes) || nodes.some(n=>n.output||n.kind==='team'||n.kind==='infer'&&!n.instruction.trim()) :
    !spec.steps.length || spec.steps.length>12 || spec.steps.some(s=>s.length>4000)
  const [minutes, setMinutes] = useState(60)
  const [items, setItems] = useState<Scheduled[]>([])
  const [expanded, setExpanded] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [unread, setUnread] = useState('')
  const every = (n: number) => n % 1440 === 0 ? t('work.schedule.days', { count: n / 1440 })
    : n % 60 === 0 ? t('work.schedule.hours', { count: n / 60 }) : t('work.schedule.minutes', { count: n })
  const missing: MessageKey | null = !spec.name.trim() || spec.name.length > 100 ? 'work.schedule.needName'
    : !spec.text.trim() ? 'work.schedule.needText' : spec.text.length > 50000 ? 'work.schedule.longText'
    : invalid ? isGraph ? 'work.schedule.needGraph' : 'work.schedule.needSteps' : null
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
    return () => { controller.abort(); clearInterval(timer) }
  }, [expanded, saving, blocked])

  async function update(path: string) {
    setSaving(true)
    setError('')
    try {
      const res = await request(endpoint + path, { method: 'POST',
        body: JSON.stringify(path ? {} : { ...spec, ...(isGraph ? {graph:nodes.map(n=>({...n,position:undefined})),steps:[]} : {}), minutes, approved: true }) })
      setItems(await res.json())
    } catch (e) { setError(errorText(e)) }
    finally { setSaving(false) }
  }
  return <details onToggle={e => setExpanded(e.currentTarget.open)}>
    <summary>{t('models.workspace.schedules')}</summary>
    <p>{t('models.workspace.automationHint')}</p>
    {locks && !blocked && <p>{t('work.schedule.locked')}</p>}
    {blocked ? <p>{blocked}</p> : <fieldset disabled={busy || saving} className="layer-tools">
      <label><input type="checkbox" checked={isGraph} onChange={e=>chooseGraph(e.target.checked)}/> {t('models.workspace.scheduleGraph')}</label>
      {isGraph && nodes.some(n=>n.output||n.kind==='team') && <p>{t('models.workspace.approvalRequired')}</p>}
      <label>{t('models.workspace.every')} <select value={minutes} onChange={e => setMinutes(Number(e.target.value))}>
        {[15,60,1440,10080].map(n => <option value={n} key={n}>{every(n)}</option>)}
      </select></label>
      <details key={String(isGraph)}>
        <summary>{t('models.workspace.review')} · {spec.name || t('models.workspace.name')}</summary>
        <pre>{spec.text}</pre>
        {isGraph ? <Review nodes={nodes}/> : <ol>{spec.steps.map((s,i) => <li key={i}>{s}</li>)}</ol>}
        {spec.knowledge && <p>{t('models.workspace.allowKnowledge')}</p>}
        {missing && <p id={why}>{t(missing)}</p>}
        <button className="btn btn--secondary" disabled={!!missing} aria-describedby={missing ? why : undefined}
          onClick={() => void update('')}>{t('models.workspace.scheduleGo')}</button>
      </details>
      {items.map(item => <article key={item.id}>
        <strong>{item.name}{item.damaged === undefined && ' · ' + every(item.minutes)}</strong>
        {item.damaged !== undefined ? <><p role="alert">{t('backup.schedule.damaged')}</p><pre>{JSON.stringify(item.damaged, null, 2)}</pre></> : <>
        <p>{item.running ? t('models.workspace.running') : item.enabled ? t('models.workspace.next') + ' ' + date(item.next) : t('models.workspace.paused')}</p>
        {item.enabled && !item.running && item.waiting && <p>{t('work.schedule.waiting', { reason: t(`work.schedule.wait.${item.waiting}`) })}</p>}
        {item.enabled && !item.running && !item.waiting && !!item.tries && <p>{t('work.schedule.retry', { date: date(item.next) })}</p>}
        <button className="btn btn--secondary btn--sm" onClick={() => void update('/'+item.id+(item.enabled ? '/pause' : '/resume'))}>
          {item.enabled ? t('models.workspace.pause') : t('models.workspace.resume')}
        </button></>}
        <button className="btn btn--ghost btn--sm" onClick={() => {
          if (window.confirm(t('models.workspace.removeSchedule'))) void update('/'+item.id+'/remove')
        }}>{t('models.library.remove')}</button>
        {item.damaged === undefined && <details><summary>{t('models.workspace.steps')}</summary>{item.graph?<Review nodes={item.graph}/>:<pre>{item.steps.join('\n')}</pre>}<pre>{item.text}</pre></details>}
        {item.history.map(h => <details key={h.at}>
          <summary>{[date(h.at), t(h.error ? 'work.schedule.failed' : 'work.schedule.result'), h.model].filter(Boolean).join(' · ')}</summary>
          {h.error && <p className="result-error">{h.error}</p>}
          {h.sources && <p>{h.sources.length ? t('work.sources.used', { count: h.sources.length, files: [...new Set(h.sources)].join(', ') }) : t('work.sources.none')}</p>}
          {h.truncated && <p className="result-cut">{t('work.schedule.cut')}</p>}
          {h.shortened && <p>{t('work.schedule.shortened')}</p>}
          {h.empty ? <p>{t('work.schedule.empty')}</p> : h.text && <pre>{h.text}</pre>}
        </details>)}
      </article>)}
    </fieldset>}
    {unread && <p role="alert">{unread}</p>}
    {error && <p role="alert">{error}</p>}
  </details>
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
