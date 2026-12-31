import { useEffect, useRef } from 'react'
import { FolderOpen } from 'lucide-react'
import type { Note } from '../api/types'
import { formatDate, useT } from '../i18n'
import { useProjekte } from './Projects'

/** Where a note of the list counts; nothing for one that counts everywhere. */
export function NoteTag({ name }: { name: string }) {
  const t = useT()
  return (
    <span className="note-tag" title={t('sources.notes.forProject', { name })}>
      <FolderOpen width={12} height={12} strokeWidth={1.75} aria-hidden />
      <span className="sr-only">{t('sources.notes.forProject', { name })}</span>
      <span aria-hidden>{name}</span>
    </span>
  )
}

/** The day a note was saved or changed last: of two that contradict each other the newer one counts. */
export function NoteDay({ note }: { note: Note }) {
  const t = useT()
  return note.updated_at ? <time dateTime={note.updated_at}>{t('sources.notes.asOf', { date: formatDate(note.updated_at) })}</time> : null
}

/**
 * The question before a note is saved beside others about the same thing. `wide`: the new note is meant
 * for one project only. The buttons of the form around it stay where they are; nothing is saved before a click.
 */
export function KnownNotes({ notes, wide, busy, onReplace, onKeep }: {
  notes: Note[]
  wide: boolean
  busy: boolean
  onReplace: () => void
  onKeep: () => void
}) {
  const t = useT()
  const { list } = useProjekte()
  const keep = useRef<HTMLButtonElement>(null)
  // the button that was just pressed has gone; the answer that takes nothing away gets the focus
  useEffect(() => keep.current?.focus(), [])
  const count = notes.length
  const question = t('sources.notes.known', { count })
  return (
    <div className="note-known" role="group" aria-label={question}>
      <p className="note-known__title">{question}</p>
      <ul>
        {notes.map((n) => {
          const project = list?.find((p) => p.id === n.projekt_id)
          return (
            <li key={n.id}>
              {t('sources.notes.quoted', { text: n.text })}
              {project && <NoteTag name={project.name} />}
              <span className="note-meta"><NoteDay note={n} /></span>
            </li>
          )
        })}
      </ul>
      <p className="note-meta">
        {notes.some((n) => /[,;]|[.!?] |\b(?:und|and|aber|but)\b/i.test(n.text)) && `${t('sources.notes.knownMore')} `}
        {t('sources.notes.knownHint', { count })}
        {wide && notes.some((n) => !n.projekt_id) && ` ${t('sources.notes.knownWide')}`}
      </p>
      <div className="note-known__acts">
        <button ref={keep} type="button" className="btn btn--secondary btn--sm" disabled={busy} onClick={onKeep}>
          {t('sources.notes.keep', { count })}
        </button>
        <button type="button" className="btn btn--primary btn--sm" disabled={busy} onClick={onReplace}>
          {t('sources.notes.replace', { count })}
        </button>
      </div>
    </div>
  )
}
