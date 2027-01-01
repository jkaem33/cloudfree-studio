import { ChevronDown, ChevronUp, Copy, ListFilter, MoreHorizontal, Plus, Trash2 } from 'lucide-react'
import { useRef, useState } from 'react'
import { useT } from '../i18n'
import { useUndoable } from '../lib/undoable'
import { MenuButton } from './ChatExtras'
import { OnlyIf } from './OnlyIf'

export const MAX_STEPS = 12
const IDEAS = ['short', 'plain', 'spelling', 'tasks', 'translate', 'reply'] as const
const ICON = { size: 15, strokeWidth: 1.75, 'aria-hidden': true } as const

/** A step that runs only sometimes begins with "[if:word]" or "[unless:word]" in the text; the person sees a sentence. */
export function readStep(row: string) {
  const rule = /^\s*\[(if|unless):([^\]\n]+)\] ?(.*)$/.exec(row)
  return rule ? { word: rule[2], not: rule[1] === 'unless', text: rule[3] } : { word: '', not: false, text: row }
}
const writeStep = ({ word, not, text }: ReturnType<typeof readStep>) => word.trim() ? `[${not ? 'unless' : 'if'}:${word}] ${text}` : text

/**
 * The steps of a workflow as a numbered list. They are kept as one text with a line for each step, as before,
 * so saved workflows and schedules stay readable. Enter begins the next step, pasted lines become steps.
 */
export function StepList({ value, onChange, example, disabled }: {
  value: string
  onChange: (value: string) => void
  /** These are the steps Studio put there: the first idea takes their place instead of joining them. */
  example: boolean
  disabled: boolean
}) {
  const t = useT()
  const undoable = useUndoable()
  const list = useRef<HTMLOListElement>(null)
  const rows = value.split('\n')
  /** The step that is getting a condition and has no word for it yet: nothing of it is in the text. */
  const [asking, ask] = useState<{ at: number; not: boolean }>()
  const store = (next: string[]) => onChange(next.join('\n'))
  const focus = (index: number) => requestAnimationFrame(() => {
    const field = list.current?.querySelectorAll('textarea')[index]
    field?.focus()
    field?.setSelectionRange(field.value.length, field.value.length)
  })
  const full = rows.filter(row => row.trim()).length >= MAX_STEPS
  function change(index: number, text: string) {
    store(rows.map((row, i) => i === index ? text : row))
  }
  function when(index: number, word: string, not: boolean) {
    const step = readStep(rows[index])
    change(index, writeStep({ ...step, word: word.replace(/[\]\n]/g, ''), not }))
    ask(word.trim() ? undefined : { at: index, not })
  }
  function move(index: number, to: number) {
    ask(undefined)
    const next = [...rows]
    next.splice(to, 0, ...next.splice(index, 1))
    store(next)
  }
  function remove(index: number) {
    ask(undefined)
    store(rows.length > 1 ? rows.filter((_, i) => i !== index) : [''])
    const name = readStep(rows[index]).text.trim() || t('work.steps.step', { n: index + 1 })
    if (rows[index].trim()) undoable('gone', name.length > 40 ? name.slice(0, 40) + '…' : name, () => onChange(value))
    else focus(Math.max(0, index - 1))
  }
  function add(text = '') {
    const filled = rows.filter(row => row.trim())
    if (text && example) return store([text])
    // the same idea twice would only do the work twice
    const there = text ? rows.findIndex(row => row.trim() === text) : -1
    if (there >= 0) return focus(there)
    store([...(filled.length ? text ? filled : rows : []), text])
    if (!text) focus(filled.length ? rows.length : 0)
  }

  return <div className="step-list">
    <ol ref={list}>
      {rows.map((row, i) => {
        const step = readStep(row), open = asking?.at === i
        const put = (text: string) => writeStep({ ...step, text })
        return <li key={i}>
        <span className="step-list__no" aria-hidden>{i + 1}</span>
        <textarea rows={1} aria-label={t('work.steps.step', { n: i + 1 })} placeholder={i ? undefined : t('work.steps.placeholder')} value={step.text} disabled={disabled}
          onChange={event => {
            // pasted text can have several lines: each is a step of its own
            const lines = event.target.value.split(/\r?\n/)
            if (lines.length === 1) return change(i, put(lines[0]))
            store([...rows.slice(0, i), put(lines[0]), ...lines.slice(1), ...rows.slice(i + 1)])
            focus(i + lines.length - 1)
          }}
          onKeyDown={event => {
            if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
              event.preventDefault()
              if (full || !step.text.trim()) return
              store([...rows.slice(0, i + 1), '', ...rows.slice(i + 1)])
              focus(i + 1)
            }
            if (event.key === 'Backspace' && !row && rows.length > 1) {
              event.preventDefault()
              store(rows.filter((_, at) => at !== i))
              focus(Math.max(0, i - 1))
            }
          }} />
        <MenuButton label={t('work.steps.menu', { n: i + 1 })} className="icon-btn" disabled={disabled} items={[
          { key: 'up', label: t('work.steps.up'), icon: <ChevronUp {...ICON} />, disabled: !i, onSelect: () => move(i, i - 1) },
          { key: 'down', label: t('work.steps.down'), icon: <ChevronDown {...ICON} />, disabled: i === rows.length - 1, onSelect: () => move(i, i + 1) },
          { key: 'when', label: t(step.word || open ? 'work.only.always' : 'work.only.sometimes'), icon: <ListFilter {...ICON} />, onSelect: () => {
            if (step.word || open) { ask(undefined); change(i, step.text); return focus(i) }
            ask({ at: i, not: false })
            requestAnimationFrame(() => list.current?.children[i]?.querySelector<HTMLInputElement>('.only-if input')?.focus())
          } },
          { key: 'copy', label: t('work.steps.copy'), icon: <Copy {...ICON} />, disabled: full || !row.trim(), onSelect: () => store([...rows.slice(0, i), row, ...rows.slice(i)]) },
          { key: 'remove', label: t('work.steps.remove'), icon: <Trash2 {...ICON} />, separated: true, onSelect: () => remove(i) },
        ]}><MoreHorizontal size={16} strokeWidth={1.75} aria-hidden /></MenuButton>
        {(step.word || open) && <div className="step-list__only">
          <OnlyIf disabled={disabled} word={step.word} not={step.word ? step.not : !!asking?.not} change={(word, not) => when(i, word, not)} hint={t('work.steps.onlyHint')} />
        </div>}
      </li>
      })}
    </ol>
    <button type="button" className="btn btn--ghost btn--sm step-list__add" disabled={disabled || full} onClick={() => add()}><Plus size={15} aria-hidden />{t('work.steps.add')}</button>
    <div className="step-list__ideas" role="group" aria-label={t('work.steps.ideas')}>
      {IDEAS.map(idea => <button key={idea} type="button" className="chip" disabled={disabled || full && !example} title={t(`work.steps.idea.${idea}.text`)}
        onClick={() => add(t(`work.steps.idea.${idea}.text`))}>{t(`work.steps.idea.${idea}.name`)}</button>)}
    </div>
  </div>
}
