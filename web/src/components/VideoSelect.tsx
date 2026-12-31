import { useEffect, useMemo, useRef, useState } from 'react'
import { Scissors, Search, Star, StarOff, Trash2, X } from 'lucide-react'
import type { Video } from '../api/videos'
import { useT } from '../i18n'
import { nextSelection } from '../lib/palette'
import { isTypingTarget, pressed } from '../lib/shortcuts'
import { isWorking } from '../state/videos'
import { cardFocus, type VideoActions } from './videoActions'
import { IconButton, cx } from './ui'

const ICON = { width: 15, height: 15, strokeWidth: 1.75, 'aria-hidden': true } as const

/** The search of the video page, in the head of the page like the one of the pictures, or above the list on a narrow page. */
export function VideoSearch({ query, found, onQuery }: { query: string; found: number; onQuery: (query: string) => void }) {
  const t = useT()
  const input = useRef<HTMLInputElement>(null)
  return (
    <div className={cx('side-search gallery-search', query && 'has-value')} role="search">
      <Search width={15} height={15} strokeWidth={1.75} aria-hidden className="side-search__icon" />
      <input
        ref={input}
        type="search"
        className="side-search__input"
        placeholder={t('video.list.search')}
        aria-label={t('video.list.search')}
        autoComplete="off"
        spellCheck={false}
        value={query}
        onChange={(e) => onQuery(e.target.value)}
        onKeyDown={(e) => {
          if (e.key !== 'Escape' || !query) return
          e.preventDefault()
          e.stopPropagation()
          onQuery('')
        }}
      />
      {query && (
        <button type="button" className="side-search__clear" aria-label={t('image.extras.search.clear')} onClick={() => { onQuery(''); input.current?.focus() }}>
          <X width={14} height={14} aria-hidden />
        </button>
      )}
      <span className="sr-only" role="status">{query.trim() ? t('video.list.found', { count: found }) : ''}</span>
    </div>
  )
}

export interface VideoSelection {
  /** In the order they were picked: that is the order they are put together in. */
  videos: Video[]
  has: (id: string) => boolean
  /** Takes the click if it is about choosing; false: the video is to be opened. */
  pick: (id: string, keys: { toggle?: boolean; range?: boolean }) => boolean
  all: () => void
  clear: () => void
  /** All of them into the trash. */
  remove: () => Promise<void>
}

/** Several videos at once, with the keys the pictures have: Ctrl or ⇧ and a click, Ctrl A, Delete, Esc. */
export function useVideoSelection(videos: Video[], active: boolean, does: VideoActions): VideoSelection {
  const [ids, setIds] = useState<ReadonlySet<string>>(() => new Set())
  const anchor = useRef<string | null>(null)
  const choice = useMemo(() => videos.filter((v) => !isWorking(v)), [videos])
  const selected = useMemo(() => [...ids].map((id) => choice.find((v) => v.id === id)).filter((v) => v != null), [ids, choice])
  const none = () => { anchor.current = null; setIds((all) => (all.size ? new Set() : all)) }
  const clear = () => {
    // the buttons that choose and the bar are gone in a moment
    const from = selected.length ? document.activeElement?.closest<HTMLElement>('[data-card], .select-dock') : null
    if (from) cardFocus(from.dataset.card ?? selected[0].id)()
    none()
  }
  const removing = useRef(false)
  const remove = async () => {
    if (removing.current) return // the key is still held
    removing.current = true
    await does.remove(...selected)
    removing.current = false
    clear()
  }
  const all = () => setIds(new Set(choice.map((v) => v.id)))

  useEffect(() => { if (!active) none() }, [active])
  useEffect(() => {
    if (!active) return
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || isTypingTarget(e.target) || document.querySelector('dialog[open]')) return
      const act = pressed(e, 'image.selectAll') ? choice.length > 0 && all
        : !selected.length || e.metaKey || e.ctrlKey || e.altKey ? null
          : ({ Escape: clear, Backspace: remove, Delete: remove } as Record<string, () => void>)[e.key]
      if (!act) return
      e.preventDefault()
      act()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [active, choice, selected, does]) // eslint-disable-line react-hooks/exhaustive-deps

  return {
    videos: selected, all, clear, remove,
    has: (id) => ids.has(id),
    pick: (id, { toggle = false, range = false }) => {
      const next = nextSelection(new Set(selected.map((v) => v.id)), choice.map((v) => v.id), anchor.current, id, { toggle, range })
      if (!next) return false
      if (!selected.length || !next.size) cardFocus(id)()
      if (!range || !anchor.current) anchor.current = id
      setIds(next)
      return true
    },
  }
}

/** What can be done with the chosen videos, above the field. */
export function VideoSelectionBar({ selection, total, does }: { selection: VideoSelection; total: number; does: VideoActions }) {
  const t = useT()
  const [busy, setBusy] = useState(false)
  const { videos, all, clear } = selection
  const films = videos.filter((v) => v.state === 'done' && v.url)
  const starred = films.length > 0 && films.every((v) => v.favorite)
  const run = async (work: () => Promise<unknown>) => {
    setBusy(true)
    await work()
    setBusy(false)
  }
  return (
    <div className="select-dock">
      <div className="select-bar" role="toolbar" aria-label={t('video.select.bar')}>
        <span className="select-bar__count" role="status">{t('image.gallery.selectedCount', { count: videos.length })}</span>
        {videos.length < total && <button type="button" className="link-btn select-bar__all" onClick={all}>{t('image.gallery.selectAll')}</button>}
        <span className="select-bar__sep" aria-hidden />
        <button type="button" className="btn btn--secondary btn--sm" disabled={busy || !films.length} onClick={() => void run(() => does.cut(...films)).then(clear)}>
          <Scissors {...ICON} />
          {t(films.length > 1 ? 'video.select.cut' : 'video.act.cut')}
        </button>
        <button type="button" className="btn btn--ghost btn--sm" disabled={busy || !films.length} onClick={() => void run(async () => { for (const v of films) if (v.favorite === starred) await does.change(v, { favorite: !starred }) })}>
          {starred ? <StarOff {...ICON} /> : <Star {...ICON} />}
          {t(starred ? 'image.gallery.noFavorite' : 'image.gallery.favorite')}
        </button>
        <button type="button" className="btn btn--ghost-danger btn--sm" disabled={busy} onClick={() => void run(selection.remove)}>
          <Trash2 {...ICON} />
          {t('image.gallery.toTrash')}
        </button>
        <span className="select-bar__sep" aria-hidden />
        <IconButton label={t('image.gallery.clearSelectionEsc')} size="sm" onClick={clear}>
          <X width={16} height={16} aria-hidden />
        </IconButton>
      </div>
    </div>
  )
}
