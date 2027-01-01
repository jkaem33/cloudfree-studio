import { useEffect, useId, useRef, useState, useSyncExternalStore } from 'react'
import { ChevronDown, FolderOpen, FolderPlus, Pencil, Trash2, X } from 'lucide-react'
import { api } from '../api/client'
import type { Projekt, ProjektInput } from '../api/types'
import { errorText, useStudio } from '../state/studio'
import { NEW_PROJECT_EVENT, PROJEKT_EVENT } from '../lib/project'
import { integer } from '../lib/format'
import { useUnsaved } from '../lib/unsaved'
import { MenuButton, type MenuEntry } from './ChatExtras'
import { sourcesApi } from '../api/sources'
import { ProjectFolders, useProjectNotes } from './ProjectFolders'
import { ErrorNote, IconButton, Spinner, cx, keepFocus, useToast, useToastHost } from './ui'
import { t, useT } from '../i18n'

/* ---------- list of projects (server), one for the whole page, reloaded on server events ---------- */

let cache: Projekt[] | null = null
let asked = 0
const watchers = new Set<() => void>()

function setProjekte(next: Projekt[]) {
  cache = next
  for (const watcher of watchers) watcher()
}

async function reloadProjekte() {
  const mine = ++asked
  try {
    const next = await api.projekte()
    // an older answer may not know a project that was made since
    if (mine === asked) setProjekte(next)
  } catch {
    // keep what we know; null stays "unknown" (an active project must not be reset by a hiccup)
  }
}

/** A project that was just made: every part of the page knows it at once, so that it can be selected. */
function addProjekt(p: Projekt) {
  asked++
  setProjekte([...(cache ?? []).filter((x) => x.id !== p.id), p].sort((a, b) => a.name.localeCompare(b.name)))
}

function watchProjekte(watcher: () => void) {
  if (!watchers.size) window.addEventListener(PROJEKT_EVENT, reloadProjekte)
  watchers.add(watcher)
  return () => {
    watchers.delete(watcher)
    if (!watchers.size) window.removeEventListener(PROJEKT_EVENT, reloadProjekte)
  }
}

export function useProjekte(): { list: Projekt[] | null } {
  const list = useSyncExternalStore(watchProjekte, () => cache)
  useEffect(() => void reloadProjekte(), [])
  return { list }
}

export function projekteChanged() {
  window.dispatchEvent(new CustomEvent(PROJEKT_EVENT))
}

/** "3 chats · 12 images" in the UI language (read at render time). */
const counts = (p: Projekt) => {
  const parts = []
  if (p.chats) parts.push(t('common.count.chats', { count: p.chats }))
  if (p.bilder) parts.push(t('common.count.images', { count: p.bilder }))
  return parts.join(' · ') || t('image.projects.empty')
}

/** The active project, or null. Resets a project that no longer exists (only after a successful load). */
export function useActiveProjekt(): {
  projekt: Projekt | null
  id: string | null
  list: Projekt[] | null
} {
  const { view, setView } = useStudio()
  const { list } = useProjekte()
  const projekt = view.projekt ? (list?.find((p) => p.id === view.projekt) ?? null) : null
  useEffect(() => {
    if (list && view.projekt && !list.some((p) => p.id === view.projekt)) setView({ projekt: null })
  }, [list, view.projekt, setView])
  return { projekt, id: view.projekt, list }
}

/* ---------- sidebar: switch the active project ---------- */

export function ProjektSwitch() {
  const t = useT()
  const { setView } = useStudio()
  const { projekt, list } = useActiveProjekt()
  const [dialog, setDialog] = useState<{ edit: Projekt | null } | null>(null)
  useEffect(() => {
    const on = () => setDialog({ edit: null })
    window.addEventListener(NEW_PROJECT_EVENT, on)
    return () => window.removeEventListener(NEW_PROJECT_EVENT, on)
  }, [])
  const items: MenuEntry[] = [
    {
      key: 'alle',
      label: t('image.projects.all'),
      checked: !projekt,
      onSelect: () => setView({ projekt: null }),
    },
    ...(list ?? []).map((p) => ({
      key: p.id,
      label: (
        <span className="pj-menu__label">
          <span className="pj-menu__name">{p.name}</span>
          <span className="sr-only">, </span>
          <span className="pj-menu__meta">{counts(p)}</span>
        </span>
      ),
      checked: projekt?.id === p.id,
      onSelect: () => setView({ projekt: p.id }),
    })),
    {
      key: 'neu',
      label: t('image.projects.new'),
      icon: <FolderPlus width={16} height={16} strokeWidth={1.75} aria-hidden />,
      separated: true,
      onSelect: () => setDialog({ edit: null }),
    },
  ]
  if (projekt)
    items.push({
      key: 'bearbeiten',
      label: t('image.projects.edit', { name: projekt.name }),
      icon: <Pencil width={16} height={16} strokeWidth={1.75} aria-hidden />,
      onSelect: () => setDialog({ edit: projekt }),
    })
  return (
    <>
      <MenuButton
        label={t('image.projects.switchLabel', { name: projekt ? projekt.name : t('image.projects.all') })}
        title={projekt ? t('image.projects.switchTitle', { name: projekt.name }) : t('image.projects.choose')}
        className={cx('projekt-switch', projekt && 'is-on')}
        items={items}
        onOpen={reloadProjekte}
      >
        <FolderOpen width={16} height={16} strokeWidth={1.75} aria-hidden className="projekt-switch__icon" />
        <span className="projekt-switch__name">{projekt ? projekt.name : t('image.projects.all')}</span>
        <ChevronDown width={14} height={14} strokeWidth={1.75} aria-hidden className="projekt-switch__chev" />
      </MenuButton>
      <ProjektDialog
        open={!!dialog}
        projekt={dialog?.edit ?? null}
        onClose={() => setDialog(null)}
        onSaved={(p, created) => {
          setDialog(null)
          if (created) {
            addProjekt(p)
            setView({ projekt: p.id })
          }
          projekteChanged()
        }}
        onDeleted={() => {
          setDialog(null)
          setView({ projekt: null })
          projekteChanged()
        }}
      />
    </>
  )
}

/** A small tag next to a pane title: the project this view belongs to (with its style as tooltip). */
export function ProjektTag({ projekt }: { projekt: Projekt | null }) {
  const t = useT()
  if (!projekt) return null
  return (
    <span
      className="projekt-tag"
      title={
        projekt.stil
          ? t('image.projects.tagStyle', { name: projekt.name, style: projekt.stil })
          : t('image.projects.tag', { name: projekt.name })
      }
    >
      <FolderOpen width={13} height={13} strokeWidth={1.75} aria-hidden />
      <span className="projekt-tag__name">
        <span className="sr-only">{t('image.projects.tagSr')}</span>
        {projekt.name}
        {projekt.stil && <span className="sr-only">{t('image.projects.tagStyleSr', { style: projekt.stil })}</span>}
      </span>
    </span>
  )
}

/* ---------- create / edit ---------- */

const EMPTY: ProjektInput = { name: '', kontext: '', stil: '', folders: [], knowledge: false }
const draftOf = (p: Projekt | null): ProjektInput =>
  p ? { name: p.name, kontext: p.kontext, stil: p.stil, folders: p.folders ?? [], knowledge: !!p.knowledge } : EMPTY

export function ProjektDialog({
  open,
  projekt,
  onClose,
  onSaved,
  onDeleted,
}: {
  open: boolean
  /** null: a new project */
  projekt: Projekt | null
  onClose: () => void
  onSaved: (p: Projekt, created: boolean) => void
  onDeleted: () => void
}) {
  const t = useT()
  const ref = useRef<HTMLDialogElement>(null)
  useToastHost(ref, open)
  const nameRef = useRef<HTMLInputElement>(null)
  const ids = {
    title: useId(),
    kontext: useId(),
    stil: useId(),
    stilHint: useId(),
    kontextHint: useId(),
  }
  const [draft, setDraft] = useState<ProjektInput>(EMPTY)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [askDelete, setAskDelete] = useState(false)
  const [askDiscard, setAskDiscard] = useState(false)
  const discardId = useId()
  const initial = draftOf(projekt)
  const dirty = JSON.stringify({ ...initial, ...draft }) !== JSON.stringify(initial)
  useUnsaved(open && dirty)
  const notes = useProjectNotes(open && projekt ? projekt.id : null)
  // what belongs to it now: chats and images come without a word to this list
  const known = useSyncExternalStore(watchProjekte, () => cache)?.find((p) => p.id === projekt?.id) ?? projekt
  const [withNotes, setWithNotes] = useState(false)
  // picture style and folders: open where something is set, one click away otherwise
  const [more, setMore] = useState(false)
  // Esc, click beside, X, Abbrechen: typed text is never dropped silently
  const requestClose = () => {
    if (dirty && !busy) setAskDiscard(true)
    else onClose()
  }

  useEffect(() => {
    const d = ref.current
    if (!d) return
    if (open && !d.open) {
      setDraft(draftOf(projekt))
      setWithNotes(false)
      setMore(!!(projekt?.stil || projekt?.folders?.length || projekt?.knowledge))
      setError(null)
      setAskDelete(false)
      setAskDiscard(false)
      d.showModal()
      if (projekt) void reloadProjekte()
      requestAnimationFrame(() => nameRef.current?.focus())
    }
    if (!open && d.open) d.close()
  }, [open, projekt])

  const save = async () => {
    if (!draft.name.trim() || busy) return
    setBusy(true)
    setError(null)
    try {
      const saved = projekt ? await api.patchProjekt(projekt.id, draft) : await api.createProjekt(draft)
      onSaved(saved, !projekt)
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }

  const remove = async () => {
    if (!projekt) return
    setBusy(true)
    setError(null)
    try {
      await sourcesApi.deleteProjekt(projekt.id, withNotes && notes > 0)
      onDeleted()
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <dialog
      ref={ref}
      className="confirm pj-dialog"
      aria-labelledby={ids.title}
      onCancel={(e) => {
        e.preventDefault()
        if (askDelete) setAskDelete(false)
        else if (askDiscard) setAskDiscard(false)
        else requestClose()
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') e.stopPropagation()
      }}
      onClick={(e) => {
        if (e.target === ref.current) requestClose()
      }}
    >
      <form
        className="pj-form"
        onSubmit={(e) => {
          e.preventDefault()
          void save()
        }}
      >
        <header className="pj-form__head">
          <h2 id={ids.title} className="confirm__title">
            {projekt ? t('image.projects.dialog.editTitle') : t('image.projects.dialog.newTitle')}
          </h2>
          <IconButton label={t('image.projects.dialog.close')} size="sm" onClick={requestClose}>
            <X width={16} height={16} aria-hidden />
          </IconButton>
        </header>
        {askDiscard && (
          <div className="cs-discard" role="group" aria-labelledby={discardId}>
            <p id={discardId} className="cs-discard__text">
              {t('image.projects.dialog.discardQuestion')}
            </p>
            <button type="button" className="btn btn--ghost btn--sm" autoFocus onClick={() => setAskDiscard(false)}>
              {t('image.projects.dialog.keepEditing')}
            </button>
            <button
              type="button"
              className="btn btn--danger btn--sm"
              onClick={() => {
                setAskDiscard(false)
                onClose()
              }}
            >
              {t('image.projects.dialog.discard')}
            </button>
          </div>
        )}
        <p className="pj-form__lead">
          {t('image.projects.dialog.lead')}
        </p>
        <label className="cs-field">
          <span className="field__label">{t('image.projects.dialog.name')}</span>
          <input
            ref={nameRef}
            className="input"
            value={draft.name}
            maxLength={60}
            required
            placeholder={t('image.projects.dialog.namePlaceholder')}
            onChange={(e) => setDraft({ ...draft, name: e.target.value })}
          />
        </label>
        <div className="cs-field">
          <label className="field__label" htmlFor={ids.kontext}>
            {t('image.projects.dialog.context')} <span className="field__opt">{t('image.projects.dialog.optional')}</span>
          </label>
          <textarea
            id={ids.kontext}
            className="input cs-textarea"
            value={draft.kontext}
            maxLength={4000}
            rows={6}
            aria-describedby={ids.kontextHint}
            placeholder={t('image.projects.dialog.contextPlaceholder')}
            onChange={(e) => setDraft({ ...draft, kontext: e.target.value })}
          />
          <p className="sb-hint" id={ids.kontextHint}>
            <span>{t('image.projects.dialog.contextHint')}</span>
            <span className="sb-hint__count">
              {integer(draft.kontext.length)} / {integer(4000)}
            </span>
          </p>
        </div>
        <details className="pj-more" open={more} onToggle={(e) => setMore(e.currentTarget.open)}>
          <summary>{t('image.projects.dialog.more')}</summary>
          <div className="cs-field">
            <label className="field__label" htmlFor={ids.stil}>
              {t('image.projects.dialog.style')} <span className="field__opt">{t('image.projects.dialog.styleOptional')}</span>
            </label>
            <input
              id={ids.stil}
              className="input"
              lang="en"
              value={draft.stil}
              maxLength={300}
              aria-describedby={ids.stilHint}
              placeholder={t('image.projects.dialog.stylePlaceholder')}
              onChange={(e) => setDraft({ ...draft, stil: e.target.value })}
            />
            <p className="sb-hint" id={ids.stilHint}>
              {t('image.projects.dialog.styleHint')}
            </p>
          </div>
          {open && (
            <ProjectFolders folders={draft.folders ?? []} knowledge={!!draft.knowledge} onChange={(next) => setDraft({ ...draft, ...next })}
              onLeave={dirty ? undefined : onClose} />
          )}
        </details>
        {error && <ErrorNote>{error}</ErrorNote>}
        {askDelete && projekt ? (
          // the key: otherwise "No" would be the button "Cancel" again and not take the focus
          <div key="delete" className="cs-discard" role="group" aria-label={t('image.projects.dialog.deleteGroup')}>
            <p className="cs-discard__text">
              {known && (known.chats || known.bilder)
                ? t('image.projects.dialog.deleteWithItems', { name: projekt.name, counts: counts(known), count: known.chats + known.bilder })
                : t('image.projects.dialog.deleteEmpty', { name: projekt.name })}
            </p>
            {notes > 0 && (
              <label className="project-notes">
                <input type="checkbox" checked={withNotes} onChange={(e) => setWithNotes(e.target.checked)} />
                <span>{t('sources.project.deleteNotes', { count: notes })}</span>
              </label>
            )}
            <button type="button" className="btn btn--ghost btn--sm" autoFocus onClick={() => setAskDelete(false)}>
              {t('image.projects.dialog.no')}
            </button>
            <button type="button" className="btn btn--danger btn--sm" disabled={busy} onClick={() => void remove()}>
              {t('image.projects.dialog.delete')}
            </button>
          </div>
        ) : (
          <div className="pj-form__actions">
            {projekt && (
              <button type="button" className="btn btn--ghost-danger btn--sm pj-form__delete" onClick={() => setAskDelete(true)}>
                <Trash2 width={15} height={15} strokeWidth={1.75} aria-hidden />
                {t('image.projects.dialog.deleteButton')}
              </button>
            )}
            {known && <span className="pj-form__counts">{counts(known)}</span>}
            <button type="button" className="btn btn--secondary" onClick={requestClose}>
              {t('image.projects.dialog.cancel')}
            </button>
            <button type="submit" className="btn btn--primary" disabled={busy || !draft.name.trim()}>
              {busy && <Spinner size={14} />}
              {projekt ? t('image.projects.dialog.save') : t('image.projects.dialog.create')}
            </button>
          </div>
        )}
      </form>
    </dialog>
  )
}

/* ---------- move chats or images into a project ---------- */

/** So many at once: the server takes 500, but each picture is a live event, and a page gets at most 256 in one go. */
const MOVE_LIMIT = 200

export function ProjektPicker({
  open,
  title,
  current,
  chatIds,
  imageIds,
  onClose,
  onMoved,
  onDone,
  next,
}: {
  open: boolean
  title: string
  /** The project the items are in now (null: none, undefined: mixed). */
  current: string | null | undefined
  chatIds?: string[]
  imageIds?: string[]
  onClose: () => void
  /** Each time some pictures have moved; a large selection goes in several steps. */
  onMoved?: (imageIds: string[], projektId: string | null) => void
  onDone?: (projektId: string | null) => void
  /** Where the focus goes when the button that opened the dialog is gone after the move. */
  next?: () => HTMLElement | null
}) {
  const t = useT()
  const ref = useRef<HTMLDialogElement>(null)
  useToastHost(ref, open)
  const titleId = useId()
  const name = useId()
  const { list } = useProjekte()
  const toast = useToast()
  // null: nothing chosen yet (a mixed selection has no common project)
  const [choice, setChoice] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [creating, setCreating] = useState(false)
  /** Closed while it still moves: what has not gone yet stays. */
  const left = useRef(false)
  const leave = () => {
    left.current = true
    onClose()
  }

  useEffect(() => {
    const d = ref.current
    if (!d) return
    if (open && !d.open) {
      setChoice(current === undefined ? null : (current ?? ''))
      setCreating(false)
      setError(null)
      d.showModal()
    }
    if (!open && d.open) d.close()
  }, [open, current])

  const unchanged = choice === null || (current !== undefined && choice === (current ?? ''))
  const save = async () => {
    if (unchanged) return
    const back = keepFocus(() => next?.())
    setBusy(true)
    setError(null)
    left.current = false
    const target = choice || null
    const total = Math.max(chatIds?.length ?? 0, imageIds?.length ?? 0)
    let done = 0
    try {
      while (done < total && !left.current) {
        const upTo = Math.min(total, done + MOVE_LIMIT)
        const { images } = await api.assignProjekt(target, { chat_ids: chatIds?.slice(done, upTo), image_ids: imageIds?.slice(done, upTo) })
        done = upTo
        onMoved?.(images, target)
      }
      if (done < total) return
      const p = list?.find((x) => x.id === target)
      toast(
        p
          ? t('image.projects.picker.movedTo', { name: p.name })
          : target
            ? t('image.projects.picker.moved')
            : t('image.projects.picker.removed'),
      )
      projekteChanged()
      onDone?.(target)
      // left while the last ones were on their way: by now it may be open for other pictures
      if (!left.current) onClose()
    } catch (err) {
      setError(errorText(err))
    } finally {
      if (done && done < total) {
        toast(t('image.projects.picker.some', { count: done, total }))
        projekteChanged()
      }
      setBusy(false)
      back()
    }
  }

  const options = [{ id: '', name: t('image.projects.picker.none') }, ...(list ?? [])]
  return (
    <>
      <dialog
        ref={ref}
        className="confirm pj-pick"
        aria-labelledby={titleId}
        onCancel={(e) => {
          e.preventDefault()
          leave()
        }}
        onKeyDown={(e) => {
          if (e.key === 'Escape') e.stopPropagation()
        }}
        onClick={(e) => {
          if (e.target === ref.current) leave()
        }}
      >
        <form
          className="confirm__box"
          onSubmit={(e) => {
            e.preventDefault()
            void save()
          }}
        >
          <h2 id={titleId} className="confirm__title">
            {title}
          </h2>
          {list && list.length === 0 ? (
            <div className="pj-pick__empty">
              <p className="confirm__text">{t('image.projects.picker.noProjects')}</p>
              <button type="button" className="btn btn--secondary btn--sm" onClick={() => setCreating(true)}>
                <FolderPlus width={15} height={15} strokeWidth={1.75} aria-hidden />
                {t('image.projects.picker.newProject')}
              </button>
            </div>
          ) : (
            <fieldset className="pj-pick__list">
              <legend className="sr-only">{t('image.projects.picker.legend')}</legend>
              {options.map((p) => (
                <label key={p.id || 'none'} className={cx('pj-pick__row', choice === p.id && 'is-on')}>
                  <input type="radio" name={name} value={p.id} checked={choice === p.id} onChange={() => setChoice(p.id)} />
                  <span className="pj-pick__name">{p.name}</span>
                  {'chats' in p && <span className="pj-pick__meta">{counts(p as Projekt)}</span>}
                </label>
              ))}
            </fieldset>
          )}
          {error && <ErrorNote>{error}</ErrorNote>}
          <div className="confirm__actions">
            <button type="button" className="btn btn--secondary" onClick={leave}>
              {t('image.projects.picker.cancel')}
            </button>
            <button type="submit" className="btn btn--primary" disabled={busy || !list || list.length === 0 || unchanged}>
              {busy && <Spinner size={14} />}
              {t('image.projects.picker.move')}
            </button>
          </div>
        </form>
      </dialog>
      <ProjektDialog
        open={creating}
        projekt={null}
        onClose={() => setCreating(false)}
        onSaved={(p) => {
          setCreating(false)
          addProjekt(p)
          projekteChanged()
          // the new project is the choice; "Verschieben" moves the selection there
          setChoice(p.id)
        }}
        onDeleted={() => setCreating(false)}
      />
    </>
  )
}
