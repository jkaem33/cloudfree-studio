import { useRef, useState } from 'react'
import { X } from 'lucide-react'
import { useT } from '../i18n'
import { useDraft } from '../lib/drafts'
import { useUndoable } from '../lib/undoable'
import { StepList } from './StepList'
import { More } from './ToolPane'

type Workflow = { name: string; steps: string }
const KEY = 'studio.workflows'

function savedWorkflows(): Workflow[] {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) || '[]')
    return saved.filter((v: Workflow) => typeof v?.name === 'string' && typeof v.steps === 'string')
  } catch { return [] }
}

/** What happens with the text: the steps, and the ones a person saved for another time. */
export function StepsEditor({ value, onChange, example, busy, fail, children }: {
  value: string; onChange: (value: string) => void; example: boolean; busy: boolean; fail: (error: unknown) => void
  /** The main button of the place the steps stand in. */
  children?: React.ReactNode
}) {
  const t = useT()
  const undoable = useUndoable()
  const box = useRef<HTMLDivElement>(null)
  const [name, setName] = useDraft('work.name')
  const [saved, setSaved] = useState(savedWorkflows)
  const trimmed = name.trim()
  function store(items: Workflow[]) {
    try { localStorage.setItem(KEY, JSON.stringify(items)); setSaved(items) }
    catch (e) { fail(e) }
  }
  function keep() {
    const entry = { name: trimmed, steps: value }, old = saved.find(item => item.name === entry.name)
    const put = (w: Workflow) => store([w, ...savedWorkflows().filter(item => item.name !== w.name)])
    put(entry)
    if (old && old.steps !== value) undoable('replaced', entry.name, () => put(old))
  }
  function drop(old: Workflow) {
    store(saved.filter(item => item !== old))
    // the button went with the entry; not into a text field: there the keys for Undo belong to the text
    box.current?.querySelector<HTMLElement>('summary')?.focus()
    undoable('gone', old.name, () => store([old, ...savedWorkflows().filter(item => item.name !== old.name)]))
  }
  return <div className="tool-form" ref={box}>
    <h4>{t('work.steps.title')}</h4>
    <StepList value={value} onChange={onChange} example={example} disabled={busy} />
    {children}
    <More title="work.steps.keep" state={saved.length ? t('work.steps.saved', { count: saved.length }) : undefined}>
      {saved.map(item => <div key={item.name} className="tool-row workflow-row">
        <button type="button" className="btn btn--secondary btn--sm" disabled={busy} onClick={() => { onChange(item.steps); setName(item.name) }}>{item.name}</button>
        <button type="button" className="icon-btn" disabled={busy} aria-label={t('models.library.remove') + ' ' + item.name} onClick={() => drop(item)}><X size={14} aria-hidden /></button>
      </div>)}
      <div className="tool-row">
        <input type="text" value={name} disabled={busy} maxLength={100} placeholder={t('models.workspace.name')} aria-label={t('models.workspace.name')} onChange={event => setName(event.target.value)} />
        <button type="button" className="btn btn--secondary btn--sm" disabled={busy || !trimmed || !value.trim()} onClick={keep}>{t('models.workspace.save')}</button>
      </div>
    </More>
  </div>
}
