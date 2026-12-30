import { useRef, useState } from 'react'
import { useT } from '../i18n'
import { draftOf, setDraft, useDraft } from '../lib/drafts'
import { useUndoable } from '../lib/undoable'
import { undoHint, useToast } from './ui'
import { Go, More } from './ToolPane'

const FACTS = 'studio.facts.v1', NOTES = 'studio.agentNotes'
export interface GoalRun { goal: string; memory: string }

function savedFacts(): Record<string, string> {
  try {
    const data = JSON.parse(localStorage.getItem(FACTS) || '{}')
    return Object.fromEntries(Object.entries(data).filter(([k, v]) => k.length <= 80 && typeof v === 'string' && v.length <= 2000).slice(0, 40)) as Record<string, string>
  } catch { return {} }
}

/** A goal instead of steps: the model plans, works and checks. What it may know of the notes is ticked for each run. */
export function GoalAgent({ busy, blocked, tooLong, run, changed, fail }: {
  busy: boolean
  blocked: React.ReactNode
  /** The input is longer than a step may be. */
  tooLong: boolean
  run: (run: GoalRun) => void
  /** The goal is another one: an old proposal no longer belongs to it. */
  changed: () => void
  fail: (error: unknown) => void
}) {
  const t = useT()
  const toast = useToast()
  const undoable = useUndoable()
  const box = useRef<HTMLDivElement>(null)
  const [goal, setGoal] = useDraft('work.goal')
  const [topic, setTopic] = useDraft('work.topic')
  const [note, setNote] = useDraft('work.fact')
  const [facts, setFacts] = useState(savedFacts)
  const [shared, share] = useState<string[]>([])
  const [memory, setMemory] = useState(() => draftOf('work.notes') || localStorage.getItem(NOTES) || '')
  const [withNotes, takeNotes] = useState(false)
  const names = Object.keys(facts), given = shared.length + (withNotes ? 1 : 0)

  function remember(data: Record<string, string>) {
    try {
      localStorage.setItem(FACTS, JSON.stringify(data))
      share([]); setFacts(data); setTopic(''); setNote('')
    } catch (e) { fail(e) }
  }
  function dropFact(key: string) {
    const text = facts[key]
    remember(Object.fromEntries(Object.entries(facts).filter(([k]) => k !== key)))
    box.current?.querySelector<HTMLElement>('[data-near=fact]')?.focus()
    undoable('gone', key, () => remember({ ...savedFacts(), [key]: text }))
  }
  function dropNotes() {
    const old = localStorage.getItem(NOTES), text = memory, unsaved = draftOf('work.notes')
    localStorage.removeItem(NOTES); setDraft('work.notes', ''); setMemory(''); takeNotes(false)
    if (text) toast(t('look.removed.notes', { hint: undoHint() }), 'neutral', { label: t('common.action.undo'), undo: true, onClick: () => {
      if (old !== null) localStorage.setItem(NOTES, old)
      setDraft('work.notes', unsaved); setMemory(text)
    } })
  }

  return <div className="tool-form" ref={box}>
    <label>{t('models.workspace.goal')}
      <textarea rows={4} disabled={busy} maxLength={4000} value={goal} placeholder={t('work.goal.placeholder')}
        onChange={event => { setGoal(event.target.value); changed() }} />
    </label>
    <Go label={t('models.workspace.runAgent')} disabled={busy} why={blocked || !goal.trim() && t('work.goal.need') || tooLong && t('work.steps.longText')} onClick={() => {
      run({ goal, memory: [withNotes ? memory : '', ...shared.map(key => key + ' — ' + facts[key])].filter(Boolean).join('\n').slice(0, 8000) })
      // what may be read counts for this run only
      share([]); takeNotes(false)
    }} />
    <More title="work.goal.notes" state={given ? String(given) : names.length || memory ? '' : undefined}>
      <p>{t('work.goal.notesHint')}</p>
      <label>{t('models.workspace.agentNotes')}
        <textarea rows={3} value={memory} maxLength={4000} disabled={busy}
          onChange={event => { takeNotes(false); setMemory(event.target.value); setDraft('work.notes', event.target.value) }} />
      </label>
      <label><input disabled={busy || !memory} type="checkbox" checked={withNotes} onChange={event => takeNotes(event.target.checked)} /> {t('models.workspace.shareNotes')}</label>
      <div className="library-tools">
        <button type="button" className="btn btn--secondary btn--sm" disabled={busy || !memory} onClick={() => { localStorage.setItem(NOTES, memory); setDraft('work.notes', '') }}>{t('models.workspace.saveNotes')}</button>
        <button type="button" className="btn btn--ghost btn--sm" disabled={busy || !memory} onClick={dropNotes}>{t('models.library.remove')}</button>
      </div>
      <fieldset disabled={busy} className="tool-group">
        <legend>{t('models.workspace.facts')}</legend>
        <ul className="note-list">
          {names.map(key => <li key={key}>
            <label><input type="checkbox" checked={shared.includes(key)} disabled={!shared.includes(key) && shared.length >= 2} title={t('models.workspace.shareTopic')}
              onChange={event => share(event.target.checked ? [...shared, key] : shared.filter(k => k !== key))} /> <span><strong>{key}</strong> {facts[key]}</span></label>
            <button type="button" className="btn btn--ghost btn--sm" aria-label={t('models.library.remove') + ' ' + key} onClick={() => dropFact(key)}>{t('models.library.remove')}</button>
          </li>)}
        </ul>
        <div className="form-row">
          <label>{t('models.workspace.topic')}<input type="text" data-near="fact" maxLength={80} value={topic} onChange={event => setTopic(event.target.value)} /></label>
          <label>{t('models.workspace.currentNotes')}<input type="text" maxLength={2000} value={note} onChange={event => setNote(event.target.value)} /></label>
        </div>
        <button type="button" className="btn btn--secondary btn--sm" disabled={!topic.trim() || !note.trim() || names.length >= 40 || Object.hasOwn(facts, topic.trim())}
          onClick={() => remember({ ...facts, [topic.trim()]: note })}>{t('models.workspace.rememberFact')}</button>
      </fieldset>
    </More>
  </div>
}
