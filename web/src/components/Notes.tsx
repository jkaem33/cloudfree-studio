import { useEffect, useId, useState } from 'react'
import { ChevronDown } from 'lucide-react'
import type { Note, Projekt } from '../api/types'
import { useT } from '../i18n'
import type { NoteChoice } from '../api/sources'
import { NoteSuggest } from './ChatExtras'
import { KnownNotes } from './NoteKnown'
import { useProjekte } from './Projects'
import './sources.css'

/** Which chats a note counts in: those of one project, or all. */
export function NotePlace({ projekt, only, onChange, disabled }: { projekt: Pick<Projekt, 'name'>; only: boolean; onChange: (only: boolean) => void; disabled?: boolean }) {
  const t = useT()
  const name = useId()
  return (
    <fieldset className="note-place" disabled={disabled}>
      <legend className="sr-only">{t('sources.notes.place')}</legend>
      {[true, false].map((here) => (
        <label key={String(here)}>
          <input type="radio" name={name} checked={only === here} onChange={() => onChange(here)} />
          <span>{here ? t('sources.notes.forProject', { name: projekt.name }) : t('sources.notes.forAll')}</span>
        </label>
      ))}
    </fieldset>
  )
}

/**
 * The card for a note from a chat: from "Remember that …", from the bookmark under a question, or
 * suggested by the model. In a chat of a project it asks whether the note is for that project (the
 * preset: too narrow does less harm than too wide) or for every chat.
 */
export function NoteCard({ initial, projekt, suggested, onSave, onDismiss, focus }: {
  initial: string
  projekt: Projekt | null
  suggested?: boolean
  /** Gives back the notes to decide about first, if there are any; then nothing is saved yet. */
  onSave: (text: string, projektId: string | null, choice: NoteChoice) => Promise<Note[] | void>
  onDismiss: () => void
  focus?: boolean
}) {
  const t = useT()
  const [only, setOnly] = useState(true)
  const place = projekt && only ? projekt.id : null
  return (
    <NoteSuggest
      initial={initial}
      onSave={(text, choice) => onSave(text, place, choice)}
      onDismiss={onDismiss}
      focus={focus}
      title={suggested ? t('sources.notes.suggested') : undefined}
      hint={projekt ? t('sources.notes.hintProject') : suggested ? t('sources.notes.suggestedHint') : undefined}
      place={place}
      question={(known, busy, save) => (
        <KnownNotes notes={known} wide={!!place} busy={busy} onReplace={() => save({ replaces: known.map((n) => n.id) })} onKeep={() => save({})} />
      )}
    >
      {projekt && <NotePlace projekt={projekt} only={only} onChange={setOnly} />}
    </NoteSuggest>
  )
}

/** '' all notes, 'general' those for every chat, else the id of a project. */
export type NoteFilter = string

/** Filter and place for the list of notes; nothing without projects. */
export function NoteSelect({ value, onChange, projekte, label, all }: {
  value: NoteFilter
  onChange: (value: NoteFilter) => void
  projekte: Projekt[]
  label: string
  /** The entry for all notes, only in the filter. */
  all?: boolean
}) {
  const t = useT()
  // the project was deleted meanwhile
  const gone = !!value && value !== 'general' && !projekte.some((p) => p.id === value)
  useEffect(() => { if (gone) onChange(all ? '' : 'general') }, [gone, all, onChange])
  return (
    <span className="cs-select-wrap note-select">
      <select className="input cs-select" aria-label={label} value={gone ? (all ? '' : 'general') : value} onChange={(e) => onChange(e.target.value)}>
        {all && <option value="">{t('sources.notes.showAll')}</option>}
        <option value="general">{t('sources.notes.forAll')}</option>
        {projekte.map((p) => <option key={p.id} value={p.id}>{t('sources.notes.forProject', { name: p.name })}</option>)}
      </select>
      <ChevronDown width={14} height={14} strokeWidth={1.75} className="cs-select-wrap__chev" aria-hidden />
    </span>
  )
}

/** The part of the list of notes that is about projects: names, the filter and where a new or changed note counts. */
export function useNotePlaces(notes: Note[] | null) {
  const { list } = useProjekte()
  const projekte = list ?? []
  const [filter, setFilter] = useState<NoteFilter>('')
  const nameOf = (n: Note) => projekte.find((p) => p.id === n.projekt_id)?.name ?? null
  const placeOf = (n: Note): NoteFilter => (nameOf(n) ? n.projekt_id! : 'general')
  return {
    projekte,
    filter,
    setFilter,
    nameOf,
    placeOf,
    shown: notes?.filter((n) => !filter || placeOf(n) === filter) ?? null,
  }
}

/** A place as the server wants it. */
export const projektIdOf = (place: NoteFilter) => (place && place !== 'general' ? place : null)
