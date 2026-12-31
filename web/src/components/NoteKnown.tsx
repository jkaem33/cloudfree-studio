import { useEffect, useRef, useState } from 'react'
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
 * Of several notes only some may be out of date: the person ticks them, and none is ticked before.
 */
export function KnownNotes({ notes, wide, busy, onReplace, onKeep }: {
  notes: Note[]
  wide: boolean
  busy: boolean
  onReplace: (ids: string[]) => void
  onKeep: () => void
}) {
  const t = useT()
  const { list } = useProjekte()
  const keep = useRef<HTMLButtonElement>(null)
  // the button that was just pressed has gone; the answer that takes nothing away gets the focus
  useEffect(() => keep.current?.focus(), [])
  const [ticked, setTicked] = useState<string[]>([])
  const count = notes.length
  const old = count > 1 ? notes.filter((n) => ticked.includes(n.id)) : notes
  const question = t('sources.notes.known', { count })
  const hint = t('sources.notes.knownHint', { count })
  const more = old.some((n) => /[,;]|[.!?] |\b(?:und|and|aber|but)\b/i.test(n.text)) && t('sources.notes.knownMore')
  return (
    <div className="note-known" role="group" aria-label={question}>
      <p className="note-known__title">{question}</p>
      <ul>
        {notes.map((n) => {
          const project = list?.find((p) => p.id === n.projekt_id)
          const note = (
            <span>
              {t('sources.notes.quoted', { text: n.text })}
              {project && <NoteTag name={project.name} />}
              <span className="note-meta"><NoteDay note={n} /></span>
            </span>
          )
          return (
            <li key={n.id}>
              {count > 1 ? (
                <label>
                  <input type="checkbox" checked={ticked.includes(n.id)} disabled={busy}
                    onChange={(e) => setTicked((ids) => (e.target.checked ? [...ids, n.id] : ids.filter((id) => id !== n.id)))} />
                  {note}
                </label>
              ) : note}
            </li>
          )
        })}
      </ul>
      <p className="note-meta">
        {[...(count > 1 ? [hint, more] : [more, hint]), wide && old.some((n) => !n.projekt_id) && t('sources.notes.knownWide')].filter(Boolean).join(' ')}
      </p>
      <div className="note-known__acts">
        <button ref={keep} type="button" className="btn btn--secondary btn--sm" disabled={busy} onClick={onKeep}>
          {t('sources.notes.keep', { count })}
        </button>
        <button type="button" className="btn btn--primary btn--sm" disabled={busy || !old.length} onClick={() => onReplace(old.map((n) => n.id))}>
          {t('sources.notes.replace', { count })}
        </button>
      </div>
    </div>
  )
}
