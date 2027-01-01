import { useCallback, useEffect, useId, useRef, useState, type CSSProperties } from 'react'
import { Dices, ImageOff, ImageUp, Pencil, RotateCcw, Search, Star, Trash2, UserRound, X } from 'lucide-react'
import { api } from '../api/client'
import type { Figur, StudioImage, TrashItem } from '../api/types'
import { errorText, useStudio, type Draft, type DraftVorlage } from '../state/studio'
import { VORLAGE, approx, chatDate, nearestSize, shownPart, strengthText, integer, randomSeed, shortPrompt } from '../lib/format'
import { MenuButton, type MenuEntry } from './ChatExtras'
import { FileField } from './FileField'
import { EditModel } from './ViewerTools'
import { ConfirmDialog, ErrorNote, IconButton, Segmented, Spinner, cx, useToast, useToastHost } from './ui'
import { useT } from '../i18n'
import { binName, fixableOnModelsPage, imageAbilities } from '../lib/platform'
import { useUnsaved } from '../lib/unsaved'
import { openSettingsAt } from '../state/more'
import { formatBytes } from '../lib/models'

/* ---------- search over the whole gallery (header of the Image pane) ---------- */

/** Searches prompts, sheet numbers and figures on the server; 250 ms after the last key. */
export function GallerySearch() {
  const t = useT()
  const { view, setView, gallery } = useStudio()
  const [text, setText] = useState(view.q)
  const inputRef = useRef<HTMLInputElement>(null)
  // screen readers hear the result once the server answered ("5 images found")
  const q = view.q.trim()
  const result = !q || gallery.loading || gallery.total == null
    ? null
    : gallery.total === 0
      ? t('image.extras.search.nothing', { query: q })
      : t('image.extras.search.found', { count: gallery.total })
  const [announce, setAnnounce] = useState('')
  useEffect(() => {
    if (!q) setAnnounce('')
    else if (result) setAnnounce(result)
  }, [q, result])
  // a reset from elsewhere (e.g. "In progress" jumps to All images) clears the field too
  useEffect(() => {
    setText(view.q)
  }, [view.q])
  useEffect(() => {
    if (text === view.q) return
    const timer = window.setTimeout(() => setView({ q: text.trim() ? text : '' }), 250)
    return () => window.clearTimeout(timer)
  }, [text, view.q, setView])
  if (view.filter === 'papierkorb') return null
  return (
    <div className={cx('side-search gallery-search', text && 'has-value')} role="search">
      <Search width={15} height={15} strokeWidth={1.75} aria-hidden className="side-search__icon" />
      <label htmlFor="gallery-search" className="sr-only">
        {t('image.extras.search.label')}
      </label>
      <input
        ref={inputRef}
        id="gallery-search"
        type="search"
        className="side-search__input"
        placeholder={t('image.extras.search.label')}
        title={t('image.extras.search.title')}
        autoComplete="off"
        spellCheck={false}
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Escape' && text) {
            e.preventDefault()
            e.stopPropagation()
            setText('')
            setView({ q: '' })
          }
        }}
      />
      {text && (
        <button
          type="button"
          className="side-search__clear"
          aria-label={t('image.extras.search.clear')}
          onClick={() => {
            setText('')
            setView({ q: '' })
            inputRef.current?.focus()
          }}
        >
          <X width={14} height={14} aria-hidden />
        </button>
      )}
      <span className="sr-only" role="status">
        {announce}
      </span>
    </div>
  )
}

/* ---------- stars (0–5) ---------- */

export function StarRating({ img }: { img: StudioImage }) {
  const t = useT()
  const { setStars } = useStudio()
  const toast = useToast()
  const [hover, setHover] = useState<number | null>(null)
  const value = img.sterne ?? 0
  const shown = hover ?? value
  const set = async (n: number) => {
    try {
      // the same star again clears the rating
      await setStars(img, n === value ? 0 : n)
    } catch (err) {
      toast(t('image.extras.stars.saveFailed', { error: errorText(err) }), 'error')
    }
  }
  return (
    <div className="stars" role="radiogroup" aria-label={t('image.extras.stars.label')} onPointerLeave={() => setHover(null)}>
      {[1, 2, 3, 4, 5].map((n) => (
        <button
          key={n}
          type="button"
          role="radio"
          aria-checked={value === n}
          aria-label={t('image.extras.stars.star', { count: n })}
          tabIndex={value === n || (value === 0 && n === 1) ? 0 : -1}
          className={cx('stars__star', n <= shown && 'is-on')}
          onPointerEnter={() => setHover(n)}
          onClick={() => set(n)}
          onKeyDown={(e) => {
            const d = e.key === 'ArrowRight' || e.key === 'ArrowUp' ? 1 : e.key === 'ArrowLeft' || e.key === 'ArrowDown' ? -1 : 0
            if (!d) return
            e.preventDefault()
            const next = Math.min(5, Math.max(1, (value || 1) + (value ? d : 0)))
            void set(next)
            ;(e.currentTarget.parentElement?.children[next - 1] as HTMLElement | undefined)?.focus()
          }}
        >
          <Star width={16} height={16} strokeWidth={1.75} aria-hidden />
        </button>
      ))}
    </div>
  )
}

/** Only the pictures with this many stars or more. Not there while no picture has one. */
export function StarFilter() {
  const t = useT()
  const { view, setView, gallery } = useStudio()
  if (!view.sterne && !gallery.counts?.sterne) return null
  const from = (n: number) => t(n === 5 ? 'image.extras.stars.five' : 'image.extras.stars.from', { count: n })
  return (
    <MenuButton
      label={view.sterne ? t('image.extras.stars.filterOn', { what: from(view.sterne) }) : t('image.extras.stars.filter')}
      title={t('image.extras.stars.filter')}
      className={cx('icon-btn star-filter', view.sterne > 0 && 'is-on')}
      items={[0, 3, 4, 5].map((n) => ({
        key: String(n),
        label: n ? from(n) : t('image.extras.stars.all'),
        checked: view.sterne === n,
        onSelect: () => setView({ sterne: n }),
      }))}
    >
      <Star width={18} height={18} strokeWidth={1.75} aria-hidden />
      {view.sterne > 0 && <span className="star-filter__count">{view.sterne === 5 ? '5' : `${view.sterne}+`}</span>}
    </MenuButton>
  )
}

/* ---------- trash view: back into the gallery, or into the trash of the computer ---------- */

export function TrashView() {
  const t = useT()
  const { trash, reloadTrash, restoreImage, connection, status } = useStudio()
  const toast = useToast()
  const [busy, setBusy] = useState<string | null>(null)
  /** The question what leaves Studio: one picture, or all that are here. */
  const [asked, setAsked] = useState<TrashItem[] | null>(null)
  const [failed, setFailed] = useState<string | null>(null)
  const emptyHeading = useRef<HTMLHeadingElement>(null)
  const loading = !trash.loaded && !trash.error && connection !== 'offline'
  const bin = binName(status?.features)
  /** The picture leaves with its buttons: focus moves to the next one, or to the empty state. */
  const focusNext = (gone: TrashItem) => {
    const at = trash.items.findIndex((x) => x.id === gone.id)
    const neighbour = trash.items.length > 1 ? (trash.items[at + 1] ?? trash.items[at - 1]) : null
    return () =>
      requestAnimationFrame(() =>
        requestAnimationFrame(() =>
          (neighbour ? document.querySelector<HTMLButtonElement>(`[data-restore="${CSS.escape(neighbour.id)}"]`) : emptyHeading.current)?.focus(),
        ),
      )
  }
  const close = () => {
    setAsked(null)
    setFailed(null)
  }
  const remove = async (items: TrashItem[]) => {
    setBusy('remove')
    setFailed(null)
    const focus = items.length === 1 ? focusNext(items[0]) : () => requestAnimationFrame(() => requestAnimationFrame(() => emptyHeading.current?.focus()))
    try {
      const { count, folder } = await api.emptyTrash(items.map((i) => i.id))
      await reloadTrash()
      close()
      if (folder) toast(t('image.extras.trash.noBin', { folder }), 'error')
      else toast(t('image.extras.trash.removed', { count, bin }))
      focus()
    } catch (err) {
      setFailed(errorText(err))
    } finally {
      setBusy(null)
    }
  }
  const restore = async (item: TrashItem) => {
    setBusy(item.id)
    const focus = focusNext(item)
    try {
      const img = await restoreImage(item.id)
      toast(t('image.extras.trash.restored', { sheet: img.sheet ?? t('image.extras.trash.image') }))
      focus()
    } catch (err) {
      toast(t('image.extras.trash.restoreFailed', { error: errorText(err) }), 'error')
      void reloadTrash()
    } finally {
      setBusy(null)
    }
  }
  return (
    <div className="feed-scroll">
      <div className="feed trash">
        {loading && (
          <div className="feed__state">
            <Spinner size={18} label={t('image.extras.trash.loading')} />
          </div>
        )}
        {trash.error && (
          <div className="feed__state">
            <ErrorNote onRetry={reloadTrash}>{t('image.extras.trash.loadFailed', { error: trash.error })}</ErrorNote>
          </div>
        )}
        {trash.loaded && trash.items.length === 0 && (
          <div className="feed-empty feed-empty--small">
            <h2 className="feed-empty__title" ref={emptyHeading} tabIndex={-1}>
              {t('image.extras.trash.emptyTitle')}
            </h2>
            <p className="feed-empty__text">{t('image.extras.trash.emptyText')}</p>
          </div>
        )}
        {trash.items.length > 0 && (
          <>
            <div className="video-trash__head">
              <p className="trash__note">
                {t('image.extras.trash.note')}{' '}
                <button type="button" className="link-btn" onClick={() => openSettingsAt(t('shell.settings.trash.title'))}>
                  {t('image.extras.trash.deadline')}
                </button>
              </p>
              <button type="button" className="btn btn--secondary btn--sm" disabled={!!busy} onClick={() => setAsked(trash.items)}>
                <Trash2 width={14} height={14} strokeWidth={1.75} aria-hidden />
                {t('image.extras.trash.emptyAll')}
              </button>
            </div>
            <ul className="feed__grid trash__grid">
              {trash.items.map((item) => (
                <li
                  key={item.id}
                  className="feed__item feed__item--image"
                  style={{ '--ar': item.width > 0 && item.height > 0 ? item.width / item.height : 1216 / 896 } as CSSProperties}
                >
                  <TrashTile item={item} busy={busy === item.id} onRestore={() => restore(item)} onRemove={() => setAsked([item])} />
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
      <ConfirmDialog
        open={!!asked}
        title={asked?.length === 1 ? t('image.extras.trash.removeTitle', { sheet: asked[0].sheet ?? t('image.extras.trash.image') }) : t('image.extras.trash.emptyAllTitle')}
        confirmLabel={t(asked?.length === 1 ? 'image.extras.trash.remove' : 'image.extras.trash.emptyAll')}
        danger
        busy={busy === 'remove'}
        error={failed}
        onConfirm={() => void remove(asked!)}
        onCancel={close}
      >
        {t('image.extras.trash.removeText', { count: asked?.length ?? 0, size: formatBytes(asked?.reduce((sum, i) => sum + (i.bytes ?? 0), 0) ?? 0), bin })}
      </ConfirmDialog>
    </div>
  )
}

function TrashTile({ item, busy, onRestore, onRemove }: { item: TrashItem; busy: boolean; onRestore: () => void; onRemove: () => void }) {
  const t = useT()
  const [missing, setMissing] = useState(false)
  const sheet = item.sheet ?? t('image.extras.trash.image')
  return (
    <div className="tile tile--image tile--trash is-loaded" role="group" aria-label={t('image.extras.trash.tile', { sheet })}>
      {missing ? (
        <span className="tile__missing" aria-hidden>
          <ImageOff width={18} height={18} strokeWidth={1.75} />
          {t('image.extras.trash.fileMissing')}
        </span>
      ) : (
        <img src={item.thumb_url} alt="" loading="lazy" decoding="async" width={item.width} height={item.height} onError={() => setMissing(true)} />
      )}
      <button type="button" className="trash__remove" disabled={busy} onClick={onRemove} title={t('image.extras.trash.remove')} aria-label={t('image.extras.trash.removeOne', { sheet })}>
        <Trash2 width={15} height={15} strokeWidth={1.75} aria-hidden />
      </button>
      <span className="trash__foot">
        <span className="trash__meta">
          <span className="trash__sheet">{sheet}</span>
          <span
            className="trash__when"
            title={item.trashed_at ? t('image.extras.trash.trashedAt', { date: chatDate(item.trashed_at) }) : undefined}
          >
            {item.trashed_at ? chatDate(item.trashed_at) : `${item.width} × ${item.height}`}
          </span>
        </span>
        <button type="button" className="btn btn--secondary btn--xs" onClick={onRestore} disabled={busy} data-restore={item.id}>
          {busy ? <Spinner size={13} /> : <RotateCcw width={13} height={13} aria-hidden />}
          {t('image.extras.trash.restore')}
        </button>
      </span>
      <span className="sr-only">{shortPrompt(item.prompt, 80)}</span>
    </div>
  )
}

/* ---------- own photo in the composer ---------- */

export const PHOTO_ACCEPT = 'image/png,image/jpeg,image/webp,image/heic,image/heif,.heic,.heif'

/** A picture that starts from a photo gets its shape, else head and feet of a person would fall away. */
function sizeFor(photo: { width: number; height: number }, { width, height, sizeBefore }: Draft) {
  const { w, h } = nearestSize(photo.width, photo.height)
  return { width: w, height: h, sizeBefore: sizeBefore ?? { width, height } }
}

/** The shape goes with the photo. */
const sizeWithout = ({ sizeBefore }: Draft) => sizeBefore && { ...sizeBefore, sizeBefore: null }

/** Upload a photo (cleaned on the server: no EXIF, no GPS) and put it into the draft. */
export function usePhotoUpload() {
  const { setDraft, draft } = useStudio()
  const now = useRef(draft) // the format and the role can change while the photo is on its way
  now.current = draft
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const abort = useRef<AbortController | null>(null)
  const upload = useCallback(
    async (file: File) => {
      abort.current?.abort()
      const ctrl = new AbortController()
      abort.current = ctrl
      setBusy(file.name)
      setError(null)
      try {
        const v = await api.uploadVorlage(file, file.name, 'foto', ctrl.signal)
        const draft = now.current
        setDraft({
          ...(draft.vorlage?.rolle !== 'referenz' && sizeFor(v, draft)),
          vorlage: {
            id: v.id,
            name: v.name,
            url: v.url,
            width: v.width,
            height: v.height,
            rolle: draft.vorlage?.rolle ?? 'ausgang',
            staerke: draft.vorlage?.staerke ?? VORLAGE.strength,
          },
        })
      } catch (err) {
        if (!(err instanceof DOMException && err.name === 'AbortError')) setError(errorText(err))
      } finally {
        if (abort.current === ctrl) {
          abort.current = null
          setBusy(null)
        }
      }
    },
    [setDraft],
  )
  const cancel = () => {
    abort.current?.abort()
    abort.current = null
    setBusy(null)
  }
  return { upload, busy, error, clearError: () => setError(null), fail: (msg: string) => setError(msg), cancel }
}

/** The attached photo above the prompt: picture, name, role and (as starting picture) the strength. */
export function VorlageCard({
  vorlage,
  busyName,
  error,
  onCancel,
  onDismissError,
}: {
  vorlage: DraftVorlage | null
  busyName: string | null
  error: string | null
  onCancel: () => void
  onDismissError: () => void
}) {
  const t = useT()
  const { setDraft, draft, status } = useStudio()
  const sliderId = useId()
  if (busyName)
    return (
      <div className="vorlage vorlage--busy" role="status">
        <Spinner size={15} />
        <span className="vorlage__text">
          <span className="vorlage__name">{busyName}</span>
          <span className="vorlage__meta">{t('image.extras.photo.reading')}</span>
        </span>
        <IconButton label={t('image.extras.photo.cancelUpload')} size="sm" onClick={onCancel}>
          <X width={14} height={14} aria-hidden />
        </IconButton>
      </div>
    )
  if (error)
    return (
      <div className="vorlage vorlage--error" role="alert">
        <ImageOff width={16} height={16} strokeWidth={1.75} aria-hidden className="vorlage__icon" />
        <span className="vorlage__text">
          <span className="vorlage__name">{t('image.extras.photo.notTaken')}</span>
          <span className="vorlage__meta">{error}</span>
        </span>
        <IconButton label={t('image.extras.photo.dismiss')} size="sm" onClick={onDismissError}>
          <X width={14} height={14} aria-hidden />
        </IconButton>
      </div>
    )
  if (!vorlage) return null
  const set = (patch: Partial<DraftVorlage>) => setDraft({ vorlage: { ...vorlage, ...patch } })
  const start = vorlage.rolle === 'ausgang'
  const part = shownPart(vorlage, draft.width, draft.height)
  // less than this at the edges is nothing anybody would miss
  const cut = !start || Math.min(part.width, part.height) > 0.97 ? null : part.width < 1 ? 'cutSides' : 'cutTop'
  const fitting = nearestSize(vorlage.width, vorlage.height)
  return (
    <div className="vorlage" role="group" aria-label={t('image.extras.photo.group')}>
      <span className="vorlage__thumb">
        <img src={vorlage.url} alt="" width={vorlage.width} height={vorlage.height} />
        {cut && <span className="vorlage__part" style={{ width: `${part.width * 100}%`, height: `${part.height * 100}%` }} />}
      </span>
      <div className="vorlage__body">
        <div className="vorlage__row">
          <span className="vorlage__name" title={vorlage.name}>
            {vorlage.name}
          </span>
          <Segmented
            name="vorlage-rolle"
            label={t('image.extras.photo.useAs')}
            size="sm"
            value={vorlage.rolle}
            onChange={(v) => setDraft({ vorlage: { ...vorlage, rolle: v }, ...(v === 'ausgang' ? sizeFor(vorlage, draft) : sizeWithout(draft)) })}
            options={[
              { value: 'ausgang', label: t('image.extras.photo.start') },
              { value: 'referenz', label: t('image.extras.photo.reference') },
            ]}
          />
          <IconButton label={t('image.extras.photo.remove')} size="sm" onClick={() => setDraft({ vorlage: null, ...sizeWithout(draft) })} className="vorlage__remove">
            <X width={14} height={14} aria-hidden />
          </IconButton>
        </div>
        {start ? (
          <div className="vorlage__strength">
            <label htmlFor={sliderId} className="vorlage__label">
              {t('image.extras.photo.strength')} <span className="vorlage__value">{strengthText(vorlage.staerke)}</span>
            </label>
            <span className="range-ends" aria-hidden>
              {t('image.extras.photo.closeToPhoto')}
            </span>
            <input
              id={sliderId}
              type="range"
              className="range"
              min={VORLAGE.min}
              max={VORLAGE.max}
              step={0.05}
              value={vorlage.staerke}
              aria-valuetext={t(
                vorlage.staerke < 0.6
                  ? 'image.extras.photo.valueClose'
                  : vorlage.staerke > 0.9
                    ? 'image.extras.photo.valueFree'
                    : 'image.extras.photo.valueBetween',
                { value: strengthText(vorlage.staerke) },
              )}
              onChange={(e) => set({ staerke: Number(e.target.value) })}
            />
            <span className="range-ends" aria-hidden>
              {t('image.extras.photo.free')}
            </span>
          </div>
        ) : (
          <>
            {imageAbilities(status?.features).references && <p className="vorlage__hint">{t('image.extras.photo.referenceHint')}</p>}
            <PhotoModel missingOnly />
          </>
        )}
        {start && (
          <p className="vorlage__hint">
            {t(cut ? `image.extras.photo.${cut}` : 'image.extras.photo.whole')}
            {cut && (fitting.w !== draft.width || fitting.h !== draft.height) && <>
              {' '}
              <button type="button" className="link-btn" onClick={() => setDraft(sizeFor(vorlage, draft))}>
                {t('image.extras.photo.fitSize', { size: fitting.label })}
              </button>
            </>}
          </p>
        )}
      </div>
    </div>
  )
}

/* ---------- figures ("@Mia") ---------- */

/** Who makes a picture that goes by a photo when the chosen model cannot: another installed one, or one to get. */
export function PhotoModel({ missingOnly }: { /** The model that does it is named close by. */ missingOnly?: boolean }) {
  const t = useT()
  const { status } = useStudio()
  const images = status?.features?.images
  const other = images?.changes?.referenz
  if (other && missingOnly) return null
  if (other) return <p className="photo-model">{t('image.extras.photo.otherModel', { name: other.name, time: approx(other.seconds) })}</p>
  if (imageAbilities(status?.features).references || fixableOnModelsPage(images)) return null
  return (
    <div className="photo-model" role="status">
      <p>{t('image.extras.photo.noModel')}</p>
      <EditModel>{t('image.extras.photo.getModel')}</EditModel>
    </div>
  )
}

export function useFiguren(open: boolean) {
  const [list, setList] = useState<Figur[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const reload = useCallback(async () => {
    try {
      setList(await api.figuren())
      setError(null)
    } catch (err) {
      setError(errorText(err))
    }
  }, [])
  useEffect(() => {
    if (open) void reload()
  }, [open, reload])
  return { list, error, reload }
}

/** The figures as entries of the composer's + menu, with the way to create or change them. */
export function useFigureItems(list: Figur[] | null, onInsert: (name: string) => void, onEdit: () => void): MenuEntry[] {
  const t = useT()
  return [
    ...(list ?? []).map((f) => ({
      key: f.id,
      label: `@${f.name}`,
      icon: <UserRound width={15} height={15} strokeWidth={1.75} aria-hidden />,
      hint: f.vorlage_id ? t('image.extras.figures.withPhoto') : undefined,
      onSelect: () => onInsert(f.name),
    })),
    {
      key: 'edit',
      label: list && list.length ? t('image.extras.figures.edit') : t('image.extras.figures.create'),
      icon: <Pencil width={15} height={15} strokeWidth={1.75} aria-hidden />,
      separated: !!list?.length,
      onSelect: onEdit,
    },
  ]
}

type FigurDraft = {
  id: string | null
  name: string
  beschreibung: string
  vorlage_id: string | null
  bild_url: string | null
  /** Fixed seed as typed (digits); empty = Studio rolls one. */
  seed: string
  fester_seed: boolean
}

export function FigurenDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const t = useT()
  const ref = useRef<HTMLDialogElement>(null)
  useToastHost(ref, open)
  const titleId = useId()
  const { list, error, reload } = useFiguren(open)
  const [edit, setEdit] = useState<FigurDraft | null>(null)
  const [busy, setBusy] = useState(false)
  const [formError, setFormError] = useState<string | null>(null)
  const [askDelete, setAskDelete] = useState<string | null>(null)
  const [deleteError, setDeleteError] = useState<string | null>(null)
  const toast = useToast()
  useEffect(() => {
    const d = ref.current
    if (!d) return
    if (open && !d.open) d.showModal()
    if (!open && d.open) d.close()
    if (!open) {
      setEdit(null)
      setFormError(null)
      setAskDelete(null)
    }
  }, [open])

  const save = async () => {
    if (!edit) return
    setBusy(true)
    setFormError(null)
    try {
      const seed = edit.seed.trim() === '' ? undefined : Number(edit.seed)
      if (seed !== undefined && (!Number.isInteger(seed) || seed < 0 || seed > 4294967295)) {
        setFormError(t('image.extras.figures.seedRange'))
        return
      }
      const data = {
        name: edit.name.trim().replace(/^@/, ''),
        beschreibung: edit.beschreibung.trim(),
        vorlage_id: edit.vorlage_id,
        fester_seed: edit.fester_seed,
        ...(seed !== undefined ? { seed } : {}),
      }
      if (edit.id) await api.updateFigur(edit.id, data)
      else await api.createFigur(data)
      toast(t('image.extras.figures.saved', { name: data.name }))
      setEdit(null)
      await reload()
    } catch (err) {
      setFormError(errorText(err))
    } finally {
      setBusy(false)
    }
  }
  const photo = async (f: File) => {
    if (!edit) return
    setBusy(true)
    setFormError(null)
    try {
      const v = await api.uploadVorlage(f, f.name, 'foto')
      setEdit((e) => (e ? { ...e, vorlage_id: v.id, bild_url: v.url } : e))
    } catch (err) {
      setFormError(errorText(err))
    } finally {
      setBusy(false)
    }
  }
  // the intro wraps "@Name" in <code>: split the sentence at its placeholder
  const [introBefore, introAfter = ''] = t('image.extras.figures.intro', { code: '\u0000' }).split('\u0000')
  const remove = async (id: string) => {
    try {
      await api.deleteFigur(id)
      setAskDelete(null)
      setDeleteError(null)
      await reload()
    } catch (err) {
      setDeleteError(errorText(err))
    }
  }

  return (
    <dialog
      ref={ref}
      className="confirm bt-dialog cs-dialog fig-dialog"
      aria-labelledby={titleId}
      onCancel={(e) => {
        e.preventDefault()
        if (edit) setEdit(null)
        else onClose()
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') e.stopPropagation()
      }}
      onClick={(e) => {
        if (e.target === ref.current) onClose()
      }}
    >
      <div className="bt">
        <header className="bt__head">
          <h2 id={titleId} className="confirm__title">
            {t('image.extras.figures.title')}
          </h2>
          <IconButton label={t('image.extras.figures.close')} onClick={onClose} size="sm">
            <X width={16} height={16} aria-hidden />
          </IconButton>
        </header>
        <div className="bt__body cs-body">
          <div className="cs-sec">
            <p className="cs-intro">
              {introBefore}
              <code>@Name</code>
              {introAfter}
            </p>
            {error && <ErrorNote onRetry={reload}>{error}</ErrorNote>}
            {deleteError && <ErrorNote>{deleteError}</ErrorNote>}
            {list === null && !error && (
              <p className="cs-loading">
                <Spinner size={14} /> {t('image.extras.figures.loading')}
              </p>
            )}
            {list && (
              <ul className="cs-list">
                {list.map((f) =>
                  edit?.id === f.id ? (
                    <li key={f.id} className="cs-row cs-row--edit">
                      <FigurForm
                        value={edit}
                        busy={busy}
                        error={formError}
                        onChange={setEdit}
                        onPhoto={(file) => void photo(file)}
                        onSave={save}
                        onCancel={() => setEdit(null)}
                      />
                    </li>
                  ) : (
                    <li key={f.id} className="cs-row fig-row">
                      {f.bild_url ? (
                        <img className="fig-row__photo" src={f.bild_url} alt="" />
                      ) : (
                        <span className="fig-row__photo fig-row__photo--none" aria-hidden>
                          <UserRound width={18} height={18} strokeWidth={1.75} />
                        </span>
                      )}
                      <div className="cs-row__main">
                        <div className="cs-row__title">
                          <span className="cs-row__name">@{f.name}</span>
                          {!f.bild_url && <span className="cs-badge">{t('image.extras.figures.noPhoto')}</span>}
                          {f.fester_seed && (
                            <span className="cs-badge cs-badge--num">{t('image.extras.figures.seed', { seed: String(f.seed ?? '') })}</span>
                          )}
                        </div>
                        <p className="cs-row__text">{f.beschreibung || t('image.extras.figures.noDescription')}</p>
                      </div>
                      {askDelete === f.id ? (
                        <div className="cs-row__confirm" role="group" aria-label={t('image.extras.figures.askDelete', { name: f.name })}>
                          <span className="cs-row__ask">{t('image.extras.figures.deleteQuestion')}</span>
                          <button type="button" className="btn btn--ghost btn--xs" autoFocus onClick={() => setAskDelete(null)}>
                            {t('image.extras.figures.no')}
                          </button>
                          <button type="button" className="btn btn--danger btn--xs" onClick={() => remove(f.id)}>
                            {t('image.extras.figures.delete')}
                          </button>
                        </div>
                      ) : (
                        <div className="cs-row__actions">
                          <IconButton
                            label={t('image.extras.figures.editOne', { name: f.name })}
                            size="sm"
                            onClick={() =>
                              setEdit({
                                id: f.id,
                                name: f.name,
                                beschreibung: f.beschreibung,
                                vorlage_id: f.vorlage_id,
                                bild_url: f.bild_url,
                                seed: f.seed != null ? String(f.seed) : '',
                                fester_seed: f.fester_seed !== false,
                              })
                            }
                          >
                            <Pencil width={15} height={15} strokeWidth={1.75} aria-hidden />
                          </IconButton>
                          <IconButton label={t('image.extras.figures.deleteOne', { name: f.name })} size="sm" onClick={() => setAskDelete(f.id)}>
                            <Trash2 width={15} height={15} strokeWidth={1.75} aria-hidden />
                          </IconButton>
                        </div>
                      )}
                    </li>
                  ),
                )}
                {edit && !edit.id ? (
                  <li className="cs-row cs-row--edit">
                    <FigurForm
                      value={edit}
                      busy={busy}
                      error={formError}
                      onChange={setEdit}
                      onPhoto={(file) => void photo(file)}
                      onSave={save}
                      onCancel={() => setEdit(null)}
                    />
                  </li>
                ) : null}
              </ul>
            )}
            {list && !edit && (
              <div>
                <button
                  type="button"
                  className="btn btn--secondary btn--sm"
                  onClick={() => setEdit({ id: null, name: '', beschreibung: '', vorlage_id: null, bild_url: null, seed: '', fester_seed: true })}
                >
                  <UserRound width={15} height={15} strokeWidth={1.75} aria-hidden />
                  {t('image.extras.figures.new')}
                </button>
              </div>
            )}
          </div>
        </div>
      </div>
    </dialog>
  )
}

function FigurForm({
  value,
  busy,
  error,
  onChange,
  onPhoto,
  onSave,
  onCancel,
}: {
  value: FigurDraft
  busy: boolean
  error: string | null
  onChange: (v: FigurDraft) => void
  onPhoto: (file: File) => void
  onSave: () => void
  onCancel: () => void
}) {
  const t = useT()
  const [before] = useState(value)
  useUnsaved(value.name !== before.name || value.beschreibung !== before.beschreibung)
  const name = value.name.trim()
  const nameOk = /^@?[A-Za-zÄÖÜäöüß][A-Za-zÄÖÜäöüß0-9_-]{0,31}$/.test(name)
  const seedId = useId()
  const nameId = useId()
  const nameErrId = useId()
  const nameRef = useRef<HTMLInputElement>(null)
  /** Speichern was pressed: an empty name now says so too. */
  const [tried, setTried] = useState(false)
  // say why, not only a red border: Speichern stays pressable and leads back here
  const nameWhy = nameOk
    ? null
    : !name
      ? tried
        ? t('image.extras.form.nameMissing')
        : null
      : /\s/.test(name)
        ? t('image.extras.form.nameSpaces')
        : !/^@?[A-Za-zÄÖÜäöüß]/.test(name)
          ? t('image.extras.form.nameLetter')
          : t('image.extras.form.nameChars')
  return (
    <form
      className="cs-form"
      onSubmit={(e) => {
        e.preventDefault()
        if (nameOk) onSave()
        else {
          setTried(true)
          nameRef.current?.focus()
        }
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          e.preventDefault()
          e.stopPropagation()
          onCancel()
        }
      }}
    >
      <div className="fig-form">
        <FileField className="fig-form__photo" label={t('image.extras.form.photo')} accept={PHOTO_ACCEPT} disabled={busy}
          name={value.bild_url ? t('image.extras.form.otherPhoto') : t('image.extras.form.choosePhoto')} onFiles={([file]) => onPhoto(file)}>
          {value.bild_url ? <img src={value.bild_url} alt="" /> : <ImageUp width={20} height={20} strokeWidth={1.75} aria-hidden />}
          <span className="fig-form__photo-label">
            {value.bild_url ? t('image.extras.form.changePhoto') : t('image.extras.form.photo')}
          </span>
        </FileField>
        <div className="fig-form__fields">
          <div className="cs-field">
            <label className="field__label" htmlFor={nameId}>
              {t('image.extras.form.name')}
            </label>
            <input
              id={nameId}
              ref={nameRef}
              className={cx('input', nameWhy && 'is-invalid')}
              value={value.name}
              maxLength={33}
              autoFocus
              spellCheck={false}
              autoComplete="off"
              placeholder="Mia"
              aria-required
              aria-invalid={!!nameWhy || undefined}
              aria-describedby={nameWhy ? nameErrId : undefined}
              onChange={(e) => onChange({ ...value, name: e.target.value })}
            />
            {nameWhy && (
              <p className="cs-field__hint">
                <span className="cs-field__error" id={nameErrId}>
                  {nameWhy}
                </span>
              </p>
            )}
          </div>
          <label className="cs-field">
            <span className="field__label">{t('image.extras.form.description')}</span>
            <textarea
              className="input cs-textarea fig-form__desc"
              lang="en"
              spellCheck={false}
              autoCorrect="off"
              autoCapitalize="off"
              value={value.beschreibung}
              maxLength={600}
              rows={3}
              placeholder="a woman in her thirties with red curly hair, green eyes, freckles"
              onChange={(e) => onChange({ ...value, beschreibung: e.target.value })}
            />
          </label>
          <div className="fig-seed">
            <label className="fig-seed__check">
              <input
                type="checkbox"
                checked={value.fester_seed}
                onChange={(e) => onChange({ ...value, fester_seed: e.target.checked })}
              />
              <span>{t('image.extras.form.sameSeed')}</span>
            </label>
            <span className="fig-seed__field">
              <label className="sr-only" htmlFor={seedId}>
                {t('image.extras.form.seedLabel')}
              </label>
              <input
                id={seedId}
                className="input fig-seed__input"
                inputMode="numeric"
                value={value.seed}
                placeholder={t('image.extras.form.seedPlaceholder')}
                disabled={!value.fester_seed}
                onChange={(e) => onChange({ ...value, seed: e.target.value.replace(/[^\d]/g, '').slice(0, 10) })}
              />
              <IconButton
                label={t('image.extras.form.rollSeed')}
                size="sm"
                disabled={!value.fester_seed}
                onClick={() => onChange({ ...value, seed: String(randomSeed()) })}
              >
                <Dices width={15} height={15} strokeWidth={1.75} aria-hidden />
              </IconButton>
            </span>
          </div>
        </div>
      </div>
      {value.vorlage_id && <PhotoModel />}
      {error && <ErrorNote>{error}</ErrorNote>}
      <div className="cs-form__actions">
        <button type="button" className="btn btn--ghost btn--sm" onClick={onCancel}>
          {t('image.extras.form.cancel')}
        </button>
        <button type="submit" className="btn btn--primary btn--sm" disabled={busy}>
          {busy && <Spinner size={13} />}
          {t('image.extras.form.save')}
        </button>
      </div>
    </form>
  )
}

/** "2/4" for an image of a variant group. */
export function variantLabel(img: Pick<StudioImage, 'group_index' | 'group_size'>): string | null {
  return img.group_index && img.group_size ? `${integer(img.group_index)}/${integer(img.group_size)}` : null
}
