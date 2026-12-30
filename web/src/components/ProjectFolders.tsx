import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { FolderOpen, TriangleAlert } from 'lucide-react'
import { api } from '../api/client'
import type { KnowledgeFolder, Note, Projekt } from '../api/types'
import { chatDraft, staysHere } from '../lib/drafts'
import { errorText, useStudio } from '../state/studio'
import { useT } from '../i18n'
import { ErrorNote, Spinner } from './ui'
import { openSettingsAt } from '../state/more'
import './sources.css'

/** The shared folders, read again when `key` changes. null: not known (yet). */
function useFolders(key: unknown): { folders: KnowledgeFolder[] | null; error: string | null } {
  const [state, setState] = useState<{ folders: KnowledgeFolder[] | null; error: string | null }>({ folders: null, error: null })
  useEffect(() => {
    let left = false
    api.knowledge()
      .then((k) => { if (!left) setState({ folders: k.ordner, error: null }) })
      .catch((err) => { if (!left) setState((s) => ({ ...s, error: errorText(err) })) })
    return () => { left = true }
  }, [key])
  return state
}

/** Part of the project dialog: which folders its questions search, and whether Knowledge is on from the start. */
export function ProjectFolders({ folders, knowledge, onChange, onLeave }: {
  folders: string[]
  knowledge: boolean
  onChange: (next: { folders: string[]; knowledge: boolean }) => void
  /** Closes the dialog, which would cover the settings; missing while something in it is not saved. */
  onLeave?: () => void
}) {
  const t = useT()
  const { status } = useStudio()
  const hint = useId()
  const { folders: shared, error } = useFolders(status?.leerlauf?.wissen?.folders)
  // Enterprise reads no folder outside its volume
  if (status?.protection?.mode === 'enterprise') return null
  const gone = shared ? folders.filter((id) => !shared.some((f) => f.id === id)) : []
  const toggle = (id: string, on: boolean) =>
    onChange({ folders: on ? [...folders, id] : folders.filter((f) => f !== id), knowledge })
  return (
    <fieldset className="project-folders" aria-describedby={hint}>
      <legend className="field__label">{t('sources.project.title')} <span className="field__opt">{t('image.projects.dialog.optional')}</span></legend>
      {!shared && !error && <p className="project-folders__note"><Spinner size={13} /> {t('common.state.loading')}</p>}
      {error && <ErrorNote>{error}</ErrorNote>}
      {shared?.length === 0 && !gone.length && (
        <p className="project-folders__note">
          {t('sources.project.noneShared')}{' '}
          {onLeave && <button type="button" className="link-btn" onClick={() => { onLeave(); openSettingsAt(t('chat.knowledge.title')) }}>{t('sources.at.openSettings')}</button>}
        </p>
      )}
      {!!(shared?.length || gone.length) && (
        <div className="project-folders__list">
          {shared?.map((f) => (
            <label key={f.id}>
              <input type="checkbox" checked={folders.includes(f.id)} onChange={(e) => toggle(f.id, e.target.checked)} />
              <span>{f.anzeige || f.name}{f.fehlt && <span className="project-folders__off"> · {t('sources.project.away')}</span>}</span>
            </label>
          ))}
          {gone.map((id) => (
            <label key={id}>
              <input type="checkbox" checked onChange={() => toggle(id, false)} />
              <span className="project-folders__off">{t('chatMore.folders.goneItem')}</span>
            </label>
          ))}
        </div>
      )}
      <p className="sb-hint" id={hint}>{t(folders.length ? 'sources.project.hintSome' : 'sources.project.hintAll')}</p>
      <label className="project-folders__switch">
        <input type="checkbox" checked={knowledge} onChange={(e) => onChange({ folders, knowledge: e.target.checked })} />
        <span>{t('sources.project.on')}</span>
      </label>
    </fieldset>
  )
}

/** In the message field of a chat whose project has its own folders: which ones are searched. */
export function ProjectFoldersLine({ projekt, shared }: { projekt: Projekt; shared?: number }) {
  const t = useT()
  const { folders } = useFolders(shared)
  const ids = projekt.folders ?? []
  const there = folders?.filter((f) => ids.includes(f.id)) ?? []
  const gone = folders ? ids.length - there.length : 0
  return (
    <p className="project-folders__line">
      <FolderOpen width={14} height={14} strokeWidth={1.75} aria-hidden />
      <span>
        {there.length || !folders
          ? t('sources.project.searches', { name: projekt.name, folders: there.map((f) => f.name).join(', ') || '…' })
          : t('sources.project.allGone', { name: projekt.name })}
        {gone > 0 && there.length > 0 && (
          <strong> <TriangleAlert width={12} height={12} aria-hidden /> {t('chatMore.folders.goneShort', { count: gone })}</strong>
        )}
      </span>
    </p>
  )
}

/**
 * What was switched by hand in the chats of a project whose Knowledge is on from the start; by unsent
 * message. Kept for the newest chats, so that it does not switch itself on again after a reload.
 */
const HAND_KEY = 'studio.knowledge.hand'
const HAND_MAX = 100
const byHand = new Map<string, boolean>(readHand())

function readHand(): [string, boolean][] {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(HAND_KEY) ?? '[]')
    return Array.isArray(saved) ? saved.filter((e): e is [string, boolean] => Array.isArray(e) && typeof e[0] === 'string' && typeof e[1] === 'boolean') : []
  } catch {
    return [] // no store, or not ours
  }
}

function setHand(message: string, on: boolean | undefined) {
  byHand.delete(message)
  if (on !== undefined) byHand.set(message, on)
  try {
    // a new chat starts as its project says; a temporary one is written nowhere
    const kept = [...byHand].filter(([name]) => name !== chatDraft(null) && !staysHere(name)).slice(-HAND_MAX)
    if (kept.length) localStorage.setItem(HAND_KEY, JSON.stringify(kept))
    else localStorage.removeItem(HAND_KEY)
  } catch {
    /* no store: it counts until the page is left */
  }
}

/**
 * The "Knowledge" switch: as everywhere, or in a project that has it on from the start: on, until
 * somebody switches it off in this chat.
 */
export function useProjectKnowledge(projekt: Projekt | null, here: string, on: boolean, setOn: (on: boolean) => void) {
  const [, redraw] = useState(0)
  const own = !!projekt?.knowledge
  const set = useCallback((next: boolean) => {
    if (!own) return setOn(next)
    setHand(here, next)
    redraw((n) => n + 1)
  }, [own, here, setOn])
  return [own ? (byHand.get(here) ?? true) : on, set] as const
}

/** Another chat goes on with the message (see `moveDraft`): the switch stays as it was. */
export function moveKnowledge(from: string, to: string) {
  const set = byHand.get(from)
  setHand(from, undefined)
  if (set !== undefined) setHand(to, set)
}

/** How many notes belong to a project; known before somebody deletes it, so that the question does not grow under the pointer. */
export function useProjectNotes(id: string | null) {
  const [notes, setNotes] = useState<Note[]>([])
  const asked = useRef<string | null>(null)
  useEffect(() => {
    asked.current = id
    setNotes([])
    if (!id) return
    api.notes().then((all) => { if (asked.current === id) setNotes(all.filter((n) => n.projekt_id === id)) }).catch(() => {})
  }, [id])
  return notes.length
}
