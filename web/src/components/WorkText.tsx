import { useRef, type RefObject } from 'react'
import { useT } from '../i18n'
import { downloadText } from '../lib/chatExport'
import { READABLE_FILES } from '../lib/readFiles'
import { DictateChip } from './Dictation'
import { FileField } from './FileField'
import { copyText, undoHint, useCopyAllowed, useToast } from './ui'

export type Put = (change: (now: string) => string) => void

/**
 * A text a tool works with: one field, and below it everything that brings text in or out.
 * Every tool that takes a text uses this one, so files, dictation and Clear are always in the same place.
 */
export function WorkText({ label, placeholder, value, put, take, dropOnly, accept = READABLE_FILES, rows, disabled, listen = false, multiple = true, add, code, out, inputRef, children }: {
  label: string
  placeholder: string
  value: string
  put: Put
  /** Reads files into the text. Without it the field takes none. */
  take?: (files: File[]) => void
  /** The field takes dropped files, but has no button for them: it is mostly typed into. */
  dropOnly?: boolean
  accept?: string
  rows: number
  disabled: boolean
  /** The microphone may be used here. */
  listen?: boolean
  multiple?: boolean
  /** The button for files, where it needs other words. `name` tells two of them apart for screen readers. */
  add?: { label: string; name?: string }
  /** Not prose: no spelling marks. */
  code?: boolean
  /** A result: it can be copied and saved here. */
  out?: string
  inputRef?: RefObject<HTMLTextAreaElement | null>
  children?: React.ReactNode
}) {
  const t = useT()
  const toast = useToast()
  const mayCopy = useCopyAllowed()
  const own = useRef<HTMLTextAreaElement>(null)
  const field = inputRef ?? own
  return <div className="work-text">
    <label>{label}
      <textarea ref={field} rows={rows} value={value} placeholder={placeholder} disabled={disabled} spellCheck={code ? false : undefined} onChange={event => put(() => event.target.value)}
        onDragOver={event => { if (event.dataTransfer.types.includes('Files')) event.preventDefault() }}
        onDrop={event => {
          const files = [...event.dataTransfer.files]
          if (!files.length || !take) return
          event.preventDefault()
          if (!disabled) take(files)
        }} />
    </label>
    <div className="work-text__bar">
      {take && !dropOnly && <FileField label={add?.label ?? t('work.input.add')} name={add?.name} accept={accept} multiple={multiple} disabled={disabled} onFiles={take} />}
      {listen && <DictateChip inputRef={field} onInsert={put} sprache="auto" disabled={disabled} />}
      {children}
      {value && <>
        <span className="work-text__size">{t('work.size.chars', { count: value.length })}</span>
        {out && mayCopy && <button type="button" className="btn btn--ghost btn--sm" onClick={() => void copyText(value).then(done => { if (done) toast(t('work.copied')) })}>{t('work.copyText')}</button>}
        <button type="button" className="btn btn--ghost btn--sm" onClick={() => downloadText(out ?? 'Cloudfree.txt', value, 'text/plain')}>{t('work.saveText')}</button>
        <button type="button" className="btn btn--ghost btn--sm" disabled={disabled} onClick={() => {
          const old = value
          put(() => '')
          // not back into the field: there the keys for Undo belong to the text
          toast(t('work.input.cleared', { hint: undoHint() }), 'neutral', { label: t('common.action.undo'), undo: true, onClick: () => put(now => now ? old + '\n\n' + now : old) })
        }}>{t('work.input.clear')}</button>
      </>}
    </div>
  </div>
}
