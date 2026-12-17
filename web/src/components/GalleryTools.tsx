/**
 * Gallery context menu (right click, or ⇧F10 on a focused tile) and the multi-select bar
 * (⌘-click, ⇧-click). Bulk actions go to the server in one request (POST /api/images/sammel);
 * the trash keeps everything, and the toast offers "Undo" like in the viewer.
 */
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { CircleCheck, FolderInput, Grid2x2, ImageIcon, Maximize2, PencilLine, Sparkles, Star, StarOff, Trash2, X } from 'lucide-react'
import { api } from '../api/client'
import type { StudioImage } from '../api/types'
import { FinalDeclined, errorText, useStudio } from '../state/studio'
import { REFINE, SIZES, approx, expectedKind, isActive } from '../lib/format'
import { IconButton, Kbd, Spinner, cx, modKey, undoHint, useToast } from './ui'
import { useT } from '../i18n'
import { ProjektPicker } from './Projects'

const ICON = { width: 15, height: 15, strokeWidth: 1.75, 'aria-hidden': true } as const

export interface MenuTarget {
  img: StudioImage
  x: number
  y: number
  /** Focus goes back here when the menu closes without an action that moves it. */
  from: HTMLElement | null
}

/** Trash several images at once, with one "Undo" for all of them. */
export function useBulkActions() {
  const t = useT()
  const { bulkImages } = useStudio()
  const toast = useToast()
  const trash = async (ids: string[]) => {
    try {
      const r = await bulkImages(ids, 'papierkorb')
      const n = r.ok.length
      toast(t('image.gallery.trashed', { count: n, hint: undoHint() }), 'neutral', {
        label: t('common.action.undo'),
        undo: true,
        onClick: async () => {
          try {
            const back = await bulkImages(r.ok, 'wiederherstellen')
            toast(t('image.gallery.restored', { count: back.images.length }))
          } catch (err) {
            toast(t('image.gallery.restoreFailed', { error: errorText(err) }), 'error')
          }
        },
      })
      return r.ok
    } catch (err) {
      toast(t('image.gallery.trashFailed', { error: errorText(err) }), 'error')
      return []
    }
  }
  const favorite = async (ids: string[], on: boolean) => {
    try {
      const r = await bulkImages(ids, on ? 'favorit' : 'kein_favorit')
      const n = r.ok.length
      toast(on ? t('image.gallery.favorited', { count: n }) : t('image.gallery.unfavorited', { count: n }))
    } catch (err) {
      toast(t('image.gallery.favoritesFailed', { error: errorText(err) }), 'error')
    }
  }
  return { trash, favorite }
}

interface Entry {
  key: string
  label: ReactNode
  icon: ReactNode
  hint?: ReactNode
  danger?: boolean
  separated?: boolean
  disabled?: boolean
  run: () => unknown
}

/**
 * The menu of one tile, or of the whole selection when the right-clicked tile is part of it.
 * It lives in the browser's top layer (popover), so no scroller clips it.
 */
export function TileMenu({
  target,
  selection,
  selected,
  onClose,
  onOpen,
  onUsePrompt,
  onToggleSelect,
  onClearSelection,
  onTrashed,
}: {
  target: MenuTarget
  /** The selection, when the menu acts on it (the right-clicked tile is one of several selected). */
  selection: string[] | null
  /** This tile is selected (single menu: "Deselect"). */
  selected: boolean
  onClose: (restoreFocus: boolean) => void
  onOpen: (img: StudioImage) => void
  onUsePrompt: (img: StudioImage) => void
  onToggleSelect: (img: StudioImage) => void
  onClearSelection: () => void
  /** Images left the gallery: the feed moves focus to a neighbour. */
  onTrashed: (ids: string[]) => void
}) {
  const t = useT()
  const studio = useStudio()
  const { deleteImage, restoreImage, toggleFavorite, finalFromImage, variantsFromImage, jobs, status, gallery } = studio
  const toast = useToast()
  const bulk = useBulkActions()
  const pop = useRef<HTMLDivElement>(null)
  const [place, setPlace] = useState<{ left: number; top: number } | null>(null)
  const { img } = target

  const offered = SIZES.some((x) => x.w === img.width && x.h === img.height)
  const edited = img.art === 'bearbeiten' || img.art === 'retusche'
  const finalId = img.final_id ?? (img.job_id ? gallery.images.find((i) => i.parent_id === img.job_id && i.preset === 'final')?.id : undefined)
  const runningFinal = img.job_id
    ? jobs.find((t) => t.job.parent_id === img.job_id && t.job.preset === 'final' && isActive(t.job))?.job
    : undefined

  const entries: Entry[] = []
  if (selection) {
    const favs = selection.filter((id) => gallery.images.find((i) => i.id === id)?.favorit).length
    entries.push(
      {
        key: 'fav',
        label: t('image.gallery.markFavorite'),
        icon: <Star {...ICON} />,
        disabled: favs === selection.length,
        run: () => bulk.favorite(selection, true),
      },
      {
        key: 'unfav',
        label: t('image.gallery.unmarkFavorite'),
        icon: <StarOff {...ICON} />,
        disabled: favs === 0,
        run: () => bulk.favorite(selection, false),
      },
      {
        key: 'clear',
        label: t('image.gallery.clearSelection'),
        icon: <X {...ICON} />,
        hint: <Kbd>esc</Kbd>,
        run: onClearSelection,
      },
      {
        key: 'trash',
        label: t('image.gallery.trashSelection', { count: selection.length }),
        icon: <Trash2 {...ICON} />,
        danger: true,
        separated: true,
        run: async () => {
          const gone = await bulk.trash(selection)
          if (gone.length) {
            onClearSelection()
            onTrashed(gone)
          }
        },
      },
    )
  } else {
    entries.push({ key: 'open', label: t('image.gallery.open'), icon: <ImageIcon {...ICON} />, hint: <Kbd>↵</Kbd>, run: () => onOpen(img) })
    if (img.preset === 'entwurf' && offered) {
      if (finalId)
        entries.push({
          key: 'final',
          label: t('image.gallery.viewFinal'),
          icon: <Maximize2 {...ICON} />,
          run: async () => onOpen(gallery.images.find((i) => i.id === finalId) ?? (await api.image(finalId))),
        })
      else
        entries.push({
          key: 'final',
          label: t('image.gallery.refine'),
          icon: <Sparkles {...ICON} />,
          // disabled with a reason: the reason stays readable (ink-3), not faded like the label
          hint: runningFinal ? (
            <span className="menu__reason">{t('image.gallery.finalRunning', { sheet: runningFinal.sheet })}</span>
          ) : (
            <span className="menu__hint-text">~{approx(expectedKind('final-verfeinern', img.width, img.height, status))}</span>
          ),
          disabled: !!runningFinal,
          run: async () => {
            try {
              const job = await finalFromImage(img, { art: 'verfeinern', strength: REFINE.strength })
              toast(job.spaeter ? t('image.gallery.finalLater', { sheet: job.sheet }) : t('image.gallery.finalQueued', { sheet: job.sheet }))
            } catch (err) {
              if (!(err instanceof FinalDeclined)) toast(t('image.gallery.finalFailed', { error: errorText(err) }), 'error')
            }
          },
        })
    }
    if (img.preset === 'entwurf' && offered && !edited)
      entries.push({
        key: 'varianten',
        label: t('image.gallery.variants'),
        icon: <Grid2x2 {...ICON} />,
        run: async () => {
          try {
            const made = await variantsFromImage(img)
            toast(t('image.gallery.variantsQueued', { first: made[0]?.sheet ?? '', last: made[made.length - 1]?.sheet ?? '' }))
          } catch (err) {
            toast(t('image.gallery.variantsFailed', { error: errorText(err) }), 'error')
          }
        },
      })
    entries.push(
      { key: 'prompt', label: t('image.gallery.usePrompt'), icon: <PencilLine {...ICON} />, run: () => onUsePrompt(img) },
      {
        key: 'fav',
        label: img.favorit ? t('image.gallery.unmarkFavorite') : t('image.gallery.markFavorite'),
        icon: img.favorit ? <StarOff {...ICON} /> : <Star {...ICON} />,
        run: async () => {
          try {
            const next = await toggleFavorite(img)
            const sheet = img.sheet ?? t('image.gallery.image')
            toast(next.favorit ? t('image.gallery.isFavorite', { sheet }) : t('image.gallery.notFavorite', { sheet }))
          } catch (err) {
            toast(t('image.gallery.favoriteFailed', { error: errorText(err) }), 'error')
          }
        },
      },
      {
        key: 'select',
        label: selected ? t('image.gallery.deselect') : t('image.gallery.select'),
        icon: <CircleCheck {...ICON} />,
        hint: (
          <span className="menu__hint-text">
            {t('image.gallery.modClick', { key: modKey() })}
          </span>
        ),
        run: () => onToggleSelect(img),
      },
      {
        key: 'trash',
        label: t('image.gallery.toTrash'),
        icon: <Trash2 {...ICON} />,
        danger: true,
        separated: true,
        run: async () => {
          const id = img.id
          const sheet = img.sheet ?? t('image.gallery.image')
          try {
            await deleteImage(id)
            onTrashed([id])
            toast(t('image.gallery.inTrash', { sheet, hint: undoHint() }), 'neutral', {
              label: t('common.action.undo'),
              undo: true,
              onClick: async () => {
                try {
                  await restoreImage(id)
                  toast(t('image.gallery.isBack', { sheet }))
                } catch (err) {
                  toast(t('image.gallery.restoreFailed', { error: errorText(err) }), 'error')
                }
              },
            })
          } catch (err) {
            toast(t('image.gallery.trashFailed', { error: errorText(err) }), 'error')
          }
        },
      },
    )
  }

  // place it at the pointer, flipped so it stays on screen; then into the top layer
  useLayoutEffect(() => {
    const el = pop.current
    if (!el) return
    try {
      if (!el.matches(':popover-open')) el.showPopover()
    } catch {
      /* no popover API: it still renders fixed */
    }
    const w = el.offsetWidth
    const h = el.offsetHeight
    const left = Math.max(8, Math.min(target.x, window.innerWidth - w - 8))
    const top = target.y + h > window.innerHeight - 8 ? Math.max(8, target.y - h) : target.y
    setPlace({ left, top })
  }, [target])

  const closeRef = useRef(onClose)
  closeRef.current = onClose
  useEffect(() => {
    requestAnimationFrame(() => pop.current?.querySelector<HTMLButtonElement>('[role="menuitem"]:not(:disabled)')?.focus())
    const onDown = (e: PointerEvent) => {
      if (!pop.current?.contains(e.target as Node)) closeRef.current(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        e.stopPropagation()
        closeRef.current(true)
        return
      }
      if (e.key === 'Tab') {
        e.preventDefault()
        closeRef.current(true)
        return
      }
      if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) {
        const items = [...(pop.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]:not(:disabled)') ?? [])]
        if (!items.length) return
        e.preventDefault()
        e.stopPropagation()
        const i = items.indexOf(document.activeElement as HTMLButtonElement)
        const next =
          e.key === 'Home' ? 0 : e.key === 'End' ? items.length - 1 : (i + (e.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length
        items[next]?.focus()
      }
    }
    // only the owner's own scrolling closes it: a feed that shifts by itself (a job finished,
    // scroll anchoring) fires scroll events too, and the menu must stay open then
    const onScroll = (e: Event) => {
      if (!pop.current?.contains(e.target as Node)) closeRef.current(false)
    }
    document.addEventListener('pointerdown', onDown, true)
    document.addEventListener('keydown', onKey, true)
    window.addEventListener('resize', onScroll)
    document.addEventListener('wheel', onScroll, { capture: true, passive: true })
    document.addEventListener('touchmove', onScroll, { capture: true, passive: true })
    return () => {
      document.removeEventListener('pointerdown', onDown, true)
      document.removeEventListener('keydown', onKey, true)
      window.removeEventListener('resize', onScroll)
      document.removeEventListener('wheel', onScroll, true)
      document.removeEventListener('touchmove', onScroll, true)
    }
  }, [])

  const label = selection ? t('image.gallery.selectedImages', { count: selection.length }) : `${img.sheet ?? t('image.gallery.image')}`
  return (
    <div
      ref={pop}
      role="menu"
      aria-label={label}
      popover="manual"
      className="pop menu menu--float tile-menu"
      style={place ? { left: place.left, top: place.top } : { left: target.x, top: target.y, visibility: 'hidden' }}
      onContextMenu={(e) => e.preventDefault()}
    >
      <div className="tile-menu__head" aria-hidden>
        {label}
      </div>
      {entries.map((it) => (
        <button
          key={it.key}
          type="button"
          role="menuitem"
          className={cx('menu__item', it.danger && 'menu__item--danger', it.separated && 'menu__item--sep')}
          disabled={it.disabled}
          onClick={() => {
            // the action decides where focus goes (viewer, composer); otherwise back to the tile
            onClose(!['open', 'prompt', 'trash'].includes(it.key))
            void Promise.resolve(it.run()).catch((err) => toast(errorText(err), 'error'))
          }}
        >
          {it.icon}
          <span className="menu__label">{it.label}</span>
          {it.hint && <span className="menu__hint">{it.hint}</span>}
        </button>
      ))}
    </div>
  )
}

/** Floating bar above the composer while images are selected. */
export function SelectionBar({
  ids,
  allCount,
  onSelectAll,
  onClear,
  onTrashed,
}: {
  ids: string[]
  /** How many images are loaded (for "Select all"). */
  allCount: number
  onSelectAll: () => void
  onClear: () => void
  onTrashed: (ids: string[]) => void
}) {
  const t = useT()
  const { gallery } = useStudio()
  const bulk = useBulkActions()
  const [busy, setBusy] = useState<'fav' | 'unfav' | 'trash' | null>(null)
  const [moving, setMoving] = useState(false)
  const favs = ids.filter((id) => gallery.images.find((i) => i.id === id)?.favorit).length
  // the project the selection is in now (undefined: mixed)
  const projekte = new Set(ids.map((id) => gallery.images.find((i) => i.id === id)?.projekt_id ?? null))
  const current = projekte.size === 1 ? [...projekte][0] : undefined
  const run = async (what: 'fav' | 'unfav' | 'trash') => {
    setBusy(what)
    try {
      if (what === 'trash') {
        const gone = await bulk.trash(ids)
        if (gone.length) {
          onClear()
          onTrashed(gone)
        }
      } else await bulk.favorite(ids, what === 'fav')
    } finally {
      setBusy(null)
    }
  }
  return (
    <div className="select-dock">
      <div className="select-bar" role="toolbar" aria-label={t('image.gallery.bar')}>
        <span className="select-bar__count">{t('image.gallery.selectedCount', { count: ids.length })}</span>
        {ids.length < allCount && (
          <button
            type="button"
            className="link-btn select-bar__all"
            onClick={onSelectAll}
            title={t('image.gallery.selectAllTitle', { keys: `${modKey()}A` })}
          >
            {t('image.gallery.selectAll')}
          </button>
        )}
        <span className="select-bar__sep" aria-hidden />
        <button type="button" className="btn btn--ghost btn--sm" disabled={!!busy || favs === ids.length} onClick={() => run('fav')}>
          {busy === 'fav' ? <Spinner size={14} /> : <Star {...ICON} />}
          {t('image.gallery.favorite')}
        </button>
        <button type="button" className="btn btn--ghost btn--sm" disabled={!!busy || favs === 0} onClick={() => run('unfav')}>
          {busy === 'unfav' ? <Spinner size={14} /> : <StarOff {...ICON} />}
          {t('image.gallery.noFavorite')}
        </button>
        <button type="button" className="btn btn--ghost btn--sm" disabled={!!busy} onClick={() => setMoving(true)}>
          <FolderInput {...ICON} />
          {t('image.gallery.toProject')}
        </button>
        <button type="button" className="btn btn--ghost-danger btn--sm" disabled={!!busy} onClick={() => run('trash')}>
          {busy === 'trash' ? <Spinner size={14} /> : <Trash2 {...ICON} />}
          {t('image.gallery.toTrash')}
        </button>
        <span className="select-bar__sep" aria-hidden />
        <IconButton label={t('image.gallery.clearSelectionEsc')} size="sm" onClick={onClear}>
          <X width={16} height={16} aria-hidden />
        </IconButton>
      </div>
      <ProjektPicker
        open={moving}
        title={t('image.gallery.moveTitle', { count: ids.length })}
        current={current}
        imageIds={ids}
        onClose={() => setMoving(false)}
        onDone={() => onClear()}
      />
    </div>
  )
}
