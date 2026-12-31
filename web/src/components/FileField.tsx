import { useId, useRef, useState, type ReactNode, type RefObject } from 'react'
import { useT } from '../i18n'
import { cx } from './ui'

/** The file dialog filters by itself, a dropped file has to be checked. */
export function accepts(accept: string | undefined, file: File): boolean {
  const rules = (accept ?? '').toLowerCase().split(',').map((rule) => rule.trim()).filter(Boolean)
  const name = file.name.toLowerCase()
  return !rules.length || rules.some((rule) => rule.startsWith('.') ? name.endsWith(rule)
    : rule.endsWith('/*') ? file.type.startsWith(rule.slice(0, -1)) : file.type === rule)
}

/** Only the file dialog, for a menu item: `picker.current?.click()` opens it. */
export function FilePicker({ picker, onFiles, accept, multiple }: {
  picker: RefObject<HTMLInputElement | null>
  onFiles: (files: File[]) => void
  accept?: string
  multiple?: boolean
}) {
  return <input ref={picker} type="file" hidden tabIndex={-1} accept={accept} multiple={multiple} onChange={event => {
    const chosen = Array.from(event.target.files ?? [])
    // the same file can be chosen again
    event.target.value = ''
    if (chosen.length) onFiles(chosen)
  }} />
}

/**
 * Every place where a person picks a file. The browser's own field speaks the language of the system and
 * looks different in each browser, so it stays hidden behind a normal button.
 *
 * Without `files` it is only that button: the file is used at once. With `files` it is a field: a caption,
 * the button, the chosen names beside it, and the whole field takes dropped files.
 */
export function FileField({ label, onFiles, files, onClear, accept, multiple, disabled, name, title, className = 'btn btn--secondary btn--sm', children, beside }: {
  /** Text of the button, or the caption of the field. */
  label: string
  /** Never called with an empty list. */
  onFiles: (files: File[]) => void
  /** What is chosen now, [] for nothing. A field that uses its file at once always passes []. */
  files?: File[]
  onClear?: () => void
  accept?: string
  multiple?: boolean
  disabled?: boolean
  /** Name for screen readers, when the text alone does not say which file is meant. */
  name?: string
  title?: string
  className?: string
  /** Contents of the button in place of `label`, for example an icon. */
  children?: ReactNode
  /** Another way to choose, beside the button of a field. */
  beside?: ReactNode
}) {
  const t = useT()
  const id = useId()
  const input = useRef<HTMLInputElement>(null)
  const button = useRef<HTMLButtonElement>(null)
  const [over, setOver] = useState(false)
  const [wrong, setWrong] = useState('')
  const take = (chosen: File[]) => {
    setWrong('')
    if (chosen.length) onFiles(chosen)
  }
  const picker = <FilePicker picker={input} accept={accept} multiple={multiple} onFiles={take} />
  const open = () => input.current?.click()
  if (!files) return <>
    <button type="button" ref={button} className={className} disabled={disabled} title={title} aria-label={name} onClick={open}>
      {children ?? label}
    </button>
    {picker}
  </>

  const names = files.map(file => file.name).join(', ')
  return <div className={cx('file-field', over && 'is-over')}
    onDragOver={event => {
      if (!event.dataTransfer.types.includes('Files')) return
      event.preventDefault()
      setOver(!button.current?.matches(':disabled'))
    }}
    onDragLeave={event => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOver(false) }}
    onDrop={event => {
      const dropped = Array.from(event.dataTransfer.files).slice(0, multiple ? undefined : 1)
      setOver(false)
      if (!dropped.length) return
      event.preventDefault()
      // also disabled by a fieldset around it
      if (button.current?.matches(':disabled')) return
      const odd = dropped.find(file => !accepts(accept, file))
      if (odd) setWrong(odd.name)
      else take(dropped)
    }}>
    <span id={id + 'label'}>{label}</span>
    <div className="file-field__row">
      <button type="button" ref={button} id={id + 'button'} className="btn btn--secondary btn--sm" disabled={disabled} title={title}
        aria-labelledby={`${id}label ${id}button`} aria-describedby={id + 'names'} onClick={open}>
        {t(multiple ? 'common.file.chooseMany' : 'common.file.choose')}
      </button>
      {beside}
      <span id={id + 'names'} className={names ? 'file-field__names' : undefined}>
        {names || t(multiple ? 'common.file.dropMany' : 'common.file.drop')}</span>
      {names && onClear && <button type="button" className="btn btn--ghost btn--sm" disabled={disabled}
        aria-label={t('common.file.remove', { name: names })} onClick={() => { setWrong(''); onClear(); button.current?.focus() }}>
        {t('models.library.remove')}
      </button>}
    </div>
    {wrong && <p role="alert">{t('common.file.wrong', { name: wrong })}</p>}
    {picker}
  </div>
}
