/**
 * Bedienung (16.12.2026): the command palette (⌘K) and the keyboard shortcut overview (?).
 *
 * The palette searches actions, chats (titles at once, full text from the server), images
 * (prompts and sheet numbers) and the prompt history of this browser. "B-0012" (or "12")
 * jumps straight to that sheet. Everything runs on this Mac; nothing leaves it.
 */
import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import {
  ArrowRightLeft,
  Clapperboard,
  Gauge,
  Hash,
  History,
  ImageIcon,
  ImagePlus,
  Images,
  Keyboard,
  MemoryStick,
  MessageSquare,
  Package,
  PanelsTopLeft,
  Pause,
  Play,
  Search,
  Settings as SettingsIcon,
  ShieldCheck,
  SquarePen,
  Star,
  SunMoon,
  Trash2,
  X,
} from 'lucide-react'
import { ApiError, api, imageThumbUrl } from '../api/client'
import type { SearchResponse, StudioImage } from '../api/types'
import { errorText, useStudio } from '../state/studio'
import type { ChatsApi } from '../state/chats'
import { focusChatMessage } from '../lib/chatSearch'
import { shortPrompt, type GalleryFilter } from '../lib/format'
import { promptSnippet, rank, sheetQuery } from '../lib/palette'
import { setTheme } from '../lib/theme'
import { SHORTCUTS, isTypingTarget, ownShortcuts, pressed, shortcut, type ShortcutId, type ShortcutScope } from '../lib/shortcuts'
import { Keys, useOwnShortcuts } from './ShortcutKeys'
import { ShortcutEditor } from './ShortcutEditor'
import type { Mode } from './Sidebar'
import { openModelsPage } from '../state/models'
import { moreCommands } from './moreCommands'
import { startCommands } from './startCommands'
import { videoCommands } from './videoCommands'
import { findVideos } from '../lib/videoSearch'
import { openVideo, useVideos } from '../state/videos'
import { workspaceCommands } from './workspaceCommands'
import { openMore } from '../state/more'
import { agentCommands } from './agentCommands'
import { chatCommands } from './chatCommands'
import { shareCommands } from './shareCommands'
import { IconButton, Kbd, PHONE_QUERY, Spinner, cx, isMac, modKey, openBetrieb, openEngineSettings, useMediaQuery, useToast, useToastHost } from './ui'
import { t, useLang, useT } from '../i18n'

const HISTORY_KEY = 'studio.promptHistory.v1'
const DEBOUNCE_MS = 160

function promptHistory(): string[] {
  try {
    const raw = JSON.parse(localStorage.getItem(HISTORY_KEY) ?? '[]')
    return Array.isArray(raw) ? raw.filter((x): x is string => typeof x === 'string') : []
  } catch {
    return []
  }
}

export { isTypingTarget }

/** A modal of Studio's own (confirm, Operations, Personas …) is open: global shortcuts wait. */
export function modalOpen(except?: Element | null): boolean {
  return [...document.querySelectorAll('dialog[open].confirm')].some((d) => d !== except)
}

/* ---------- command palette ---------- */

type Group = 'blatt' | 'aktionen' | 'chats' | 'bilder' | 'videos' | 'prompts'

export interface Cmd {
  id: string
  group: Group
  icon: ReactNode
  /** Thumbnail instead of the icon (images). */
  thumb?: string
  label: ReactNode
  /** What the query matches against. */
  text: string
  sub?: ReactNode
  /** Right side: keys or a short note ("~71 s"). */
  hint?: ReactNode
  /** Why it cannot run right now (shown instead of running). */
  disabled?: string | null
  /** Shown with an empty query. */
  primary?: boolean
  run?: () => unknown
}

export interface PaletteProps {
  onClose: () => void
  mode: Mode
  chats: ChatsApi
  onNewChat: () => void
  onNewImage: () => void
  onMode: (m: Mode) => void
  onSelectChat: (id: string) => void
  onOpenImage: (img: StudioImage) => void
  onFilter: (f: GalleryFilter) => void
  onShortcuts: () => void
  onInsertPrompt: (prompt: string) => void
  onSettings: () => void
}

const ICON = { width: 16, height: 16, strokeWidth: 1.75, 'aria-hidden': true } as const

function hintFor(id: ShortcutId) {
  return (
    <span className="palette__keys" aria-hidden>
      <Keys id={id} />
    </span>
  )
}

type Remote<T> = { q: string; data: T | null; error: string | null; loading: boolean }
const idle = <T,>(): Remote<T> => ({ q: '', data: null, error: null, loading: false })

/** One debounced request per query; older answers never overwrite newer ones. */
function useRemote<T>(q: string, enabled: boolean, load: (q: string, signal: AbortSignal) => Promise<T>): Remote<T> {
  const [state, setState] = useState<Remote<T>>(idle)
  const loadRef = useRef(load)
  loadRef.current = load
  useEffect(() => {
    if (!enabled) {
      setState(idle())
      return
    }
    const ctrl = new AbortController()
    setState((s) => ({ ...s, q, loading: true, error: null }))
    const t = window.setTimeout(async () => {
      try {
        const data = await loadRef.current(q, ctrl.signal)
        if (!ctrl.signal.aborted) setState({ q, data, error: null, loading: false })
      } catch (err) {
        if (!ctrl.signal.aborted) setState({ q, data: null, error: errorText(err), loading: false })
      }
    }, DEBOUNCE_MS)
    return () => {
      window.clearTimeout(t)
      ctrl.abort()
    }
  }, [q, enabled])
  return state
}

export function CommandPalette(props: PaletteProps) {
  const { onClose, mode, chats } = props
  const studio = useStudio()
  const tr = useT()
  const lang = useLang()
  const phone = useMediaQuery(PHONE_QUERY)
  const toast = useToast()
  const ref = useRef<HTMLDialogElement>(null)
  useToastHost(ref)
  const input = useRef<HTMLInputElement>(null)
  const list = useRef<HTMLDivElement>(null)
  const prev = useRef<HTMLElement | null>(null)
  const listId = useId()
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(0)
  const q = query.trim()
  const sheet = sheetQuery(q)
  const slow = q

  // open as a modal above everything (the viewer included); give focus back on close
  useLayoutEffect(() => {
    prev.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const d = ref.current
    if (d && !d.open) d.showModal()
    input.current?.focus()
  }, [])

  const close = useCallback(
    (restore = true) => {
      ref.current?.close()
      onClose()
      const back = prev.current
      if (!back) return
      // the opener may be gone after a mode switch (hidden sidebar): then the visible input field
      const fallback = () =>
        document.querySelector<HTMLElement>('main:not([hidden]) .composer textarea')
      const give = () => {
        const ok = back.isConnected && !back.closest('[hidden], [inert]')
        ;(ok ? back : fallback())?.focus({ preventScroll: true })
      }
      if (restore) give()
      // an action that moved focus somewhere (composer, viewer) keeps it; otherwise back to the opener
      else
        requestAnimationFrame(() =>
          requestAnimationFrame(() => {
            if (!document.activeElement || document.activeElement === document.body) give()
          }),
        )
    },
    [onClose],
  )

  /* ---------- what the server finds ---------- */

  const sheetHit = useRemote<StudioImage | { missing: string }>(sheet ?? '', !!sheet, async (s, signal) => {
    try {
      return await api.imageBySheet(s, signal)
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) return { missing: err.message }
      throw err
    }
  })
  const chatHits = useRemote<SearchResponse>(slow, slow.length >= 2 && !sheet, (s, signal) => api.searchChats(s, signal))
  const imageHits = useRemote<StudioImage[]>(slow, slow.length >= 2 && !sheet, async (s, signal) => (await api.images(null, 6, { q: s }, signal)).images)
  const loading = sheetHit.loading || chatHits.loading || imageHits.loading

  /* ---------- actions ---------- */

  const { status, unloadLlm, setQueuePaused } = studio
  const queuePaused = !!status?.queue?.paused
  const llm = status?.llm
  const actions = useMemo<Cmd[]>(() => {
    const goBild = (f: GalleryFilter) => () => props.onFilter(f)
    const unloadReason = !llm
      ? t('shell.word.serverOffline')
      : llm.state === 'ready'
        ? null
        : llm.state === 'unloaded'
          ? t('shell.palette.qwenNotLoaded')
          : llm.state === 'loading'
            ? t('shell.palette.qwenLoading')
            : t('shell.palette.qwenAnswering')
    const all: Cmd[] = [
      {
        id: 'neuer-chat',
        group: 'aktionen',
        icon: <SquarePen {...ICON} />,
        label: t('shell.word.newChat'),
        text: t('shell.palette.kw.newChat'),
        hint: hintFor('app.newChat'),
        primary: true,
        run: props.onNewChat,
      },
      {
        id: 'neues-bild',
        group: 'aktionen',
        icon: <ImagePlus {...ICON} />,
        label: t('shell.word.newImage'),
        text: t('shell.palette.kw.newImage'),
        primary: true,
        run: props.onNewImage,
      },
      ...startCommands(status),
      ...videoCommands(status, () => props.onMode('video')),
      {
        id: 'qwen-entladen',
        group: 'aktionen',
        icon: <MemoryStick {...ICON} />,
        label: t('shell.palette.unload'),
        sub: unloadReason ? undefined : t('shell.palette.unloadSub'),
        text: t('shell.palette.kw.unload'),
        disabled: unloadReason,
        run: async () => {
          try {
            await unloadLlm()
            toast(t('shell.palette.unloaded'))
          } catch (err) {
            toast(t('shell.palette.unloadFailed', { error: errorText(err) }), 'error')
          }
        },
      },
      mode === 'chat'
        ? {
            id: 'zu-bild',
            group: 'aktionen',
            icon: <ArrowRightLeft {...ICON} />,
            label: t('shell.palette.toImage'),
            text: t('shell.palette.kw.toImage'),
            hint: hintFor('app.image'),
            run: () => props.onMode('bild'),
          }
        : {
            id: 'zu-chat',
            group: 'aktionen',
            icon: <ArrowRightLeft {...ICON} />,
            label: t('shell.palette.toChat'),
            text: t('shell.palette.kw.toChat'),
            hint: hintFor('app.chat'),
            run: () => props.onMode('chat'),
          },
      { id: 'v-alle', group: 'aktionen', icon: <Images {...ICON} />, label: t('shell.palette.showAll'), text: t('shell.palette.kw.all'), run: goBild('alle') },
      { id: 'v-fav', group: 'aktionen', icon: <Star {...ICON} />, label: t('shell.palette.showFavorites'), text: t('shell.palette.kw.favorites'), run: goBild('favoriten') },
      { id: 'v-trash', group: 'aktionen', icon: <Trash2 {...ICON} />, label: t('shell.palette.openTrash'), text: t('shell.palette.kw.trash'), run: goBild('papierkorb') },
      {
        id: 'kuerzel',
        group: 'aktionen',
        icon: <Keyboard {...ICON} />,
        label: t('shell.palette.shortcuts'),
        text: t('shell.palette.kw.shortcuts'),
        hint: hintFor('app.keys'),
        run: props.onShortcuts,
      },
      {
        id: 'engine',
        group: 'aktionen',
        icon: <ImageIcon {...ICON} />,
        label: t('shell.palette.engine'),
        text: t('shell.palette.kw.engine'),
        run: () => {
          if (mode !== 'bild') props.onMode('bild')
          requestAnimationFrame(() => openEngineSettings())
        },
      },
      {
        id: 'betrieb',
        group: 'aktionen',
        icon: <Gauge {...ICON} />,
        label: t('shell.palette.operations'),
        text: t('shell.palette.kw.operations'),
        run: () => requestAnimationFrame(() => openBetrieb()),
      },
      {
        id: 'einstellungen',
        group: 'aktionen',
        icon: <SettingsIcon {...ICON} />,
        label: t('shell.word.settings'),
        text: t('shell.palette.kw.settings'),
        hint: hintFor('app.settings'),
        run: props.onSettings,
      },
      {
        id: 'modelle',
        group: 'aktionen',
        icon: <Package {...ICON} />,
        label: t('models.palette.open'),
        sub: t('models.palette.sub'),
        text: t('models.palette.keywords'),
        run: () => openModelsPage(),
      },
      {
        id: 'arbeitsbereich',
        group: 'aktionen',
        icon: <PanelsTopLeft {...ICON} />,
        label: t('look.palette.workspace'),
        text: t('look.palette.workspaceWords'),
        primary: true,
        run: () => requestAnimationFrame(() => window.dispatchEvent(new CustomEvent('studio:workspace'))),
      },
      ...moreCommands(props, studio.settings?.usage_overview !== false),
      ...agentCommands(),
      ...workspaceCommands(status),
      ...chatCommands({ chat: !!chats.activeId, phone }),
      ...shareCommands(status),
      ...(['light', 'dark', 'system'] as const).map((theme): Cmd => ({
        id: `darstellung-${theme}`,
        group: 'aktionen',
        icon: <SunMoon {...ICON} />,
        label: t(`look.palette.${theme}`),
        text: t('look.palette.themeWords'),
        run: () => setTheme(theme),
      })),
      ...(status?.protection?.switchable
        ? [{
            id: 'sicherheit',
            group: 'aktionen',
            icon: <ShieldCheck {...ICON} />,
            label: t('look.palette.security'),
            text: t('look.palette.securityWords'),
            // the section stands at the top of the settings page
            run: props.onSettings,
          } satisfies Cmd]
        : []),
      {
        id: 'warteschlange',
        group: 'aktionen',
        icon: queuePaused ? <Play {...ICON} /> : <Pause {...ICON} />,
        label: queuePaused ? t('shell.palette.queueResume') : t('shell.palette.queuePause'),
        sub: queuePaused || !status?.queue?.running ? undefined : t('shell.palette.queuePauseSub'),
        text: t('shell.palette.kw.queue'),
        primary: queuePaused,
        run: async () => {
          try {
            await setQueuePaused(!queuePaused)
            toast(queuePaused ? t('shell.palette.queueResumed') : status?.queue?.running ? t('shell.palette.queuePaused') : t('image.jobs.side.queuePaused'))
          } catch (err) {
            toast(errorText(err), 'error')
          }
        },
      },
    ]
    return all
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode, llm, status, unloadLlm, toast, queuePaused, lang])

  /* ---------- the list ---------- */

  const history = useMemo(promptHistory, [])
  const videos = useVideos((s) => s.videos)
  const items = useMemo<Cmd[]>(() => {
    const out: Cmd[] = []
    if (sheet) {
      const d = sheetHit.q === sheet ? sheetHit.data : null
      if (d && 'id' in d) {
        out.push({
          id: `blatt-${d.id}`,
          group: 'blatt',
          icon: <Hash {...ICON} />,
          thumb: imageThumbUrl(d),
          label: t('shell.palette.openSheet', { sheet: d.sheet ?? sheet }),
          sub: shortPrompt(d.prompt, 70),
          text: sheet,
          run: () => props.onOpenImage(d),
        })
      } else if (d && 'missing' in d) {
        // the server's 404 text names the trash (English or German)
        const trashed = /papierkorb|trash/i.test(d.missing)
        out.push({
          id: 'blatt-fehlt',
          group: 'blatt',
          icon: <Hash {...ICON} />,
          label: trashed ? t('shell.palette.openTrash') : t('shell.palette.openSheet', { sheet }),
          sub: d.missing,
          text: sheet,
          disabled: trashed ? null : d.missing,
          run: trashed ? () => props.onFilter('papierkorb') : undefined,
        })
      } else {
        out.push({
          id: 'blatt-laedt',
          group: 'blatt',
          icon: <Hash {...ICON} />,
          label: t('shell.palette.openSheet', { sheet }),
          sub: sheetHit.error ?? t('shell.palette.searching'),
          text: sheet,
          disabled: sheetHit.error ?? t('shell.palette.searching'),
        })
      }
    }

    const shownActions = q ? rank(actions, q, (a) => `${typeof a.label === 'string' ? a.label : ''} ${a.text}`) : actions.filter((a) => a.primary)
    out.push(...shownActions.slice(0, q ? 6 : 8))

    // chats: titles right away, then full-text hits from the server that are not already listed
    const titled = q ? rank(chats.chats, q, (c) => c.title || t('shell.word.newChat')).slice(0, 5) : [...chats.chats].slice(0, 5)
    for (const c of titled)
      out.push({
        id: `chat-${c.id}`,
        group: 'chats',
        icon: <MessageSquare {...ICON} />,
        label: c.title || t('shell.word.newChat'),
        text: c.title,
        run: () => props.onSelectChat(c.id),
      })
    if (q && !sheet && chatHits.data && chatHits.q === slow) {
      const seen = new Set(titled.map((c) => c.id))
      const terms = chatHits.data.terms
      for (const r of chatHits.data.results.filter((r) => !seen.has(r.id)).slice(0, 5)) {
        const hit = r.hits[0] ?? null
        out.push({
          id: `chat-${r.id}`,
          group: 'chats',
          icon: <MessageSquare {...ICON} />,
          label: r.title || t('shell.word.newChat'),
          sub: hit ? (hit.document ? `${hit.document.name}: ${hit.snippet}` : hit.snippet) : undefined,
          text: r.title,
          run: () => {
            props.onSelectChat(r.id)
            focusChatMessage({
              chatId: r.id,
              messageId: hit?.message_id ?? null,
              terms,
              document: hit?.document ? { id: hit.document.id, page: hit.document.page } : null,
            })
          },
        })
      }
    }

    if (q && !sheet && imageHits.data && imageHits.q === slow)
      for (const img of imageHits.data)
        out.push({
          id: `bild-${img.id}`,
          group: 'bilder',
          icon: <ImageIcon {...ICON} />,
          thumb: imageThumbUrl(img),
          label: img.sheet ?? t('shell.word.image'),
          // the part of the prompt that matched, not always its start (six watchmakers look alike)
          sub: promptSnippet(img.prompt, q, 80),
          text: img.prompt,
          run: () => props.onOpenImage(img),
        })

    if (q && !sheet)
      for (const v of findVideos(videos, q).filter((v) => v.url).slice(0, 5))
        out.push({
          id: `video-${v.id}`,
          group: 'videos',
          icon: <Clapperboard {...ICON} />,
          thumb: v.poster ?? undefined,
          label: v.title,
          sub: v.prompt ? promptSnippet(v.prompt, q, 80) : undefined,
          text: v.title,
          run: () => openVideo(v.id),
        })

    if (q && !sheet)
      for (const p of rank(history, q, (x) => x).slice(0, 4))
        out.push({
          id: `prompt-${p}`,
          group: 'prompts',
          icon: <History {...ICON} />,
          label: shortPrompt(p, 90),
          text: p,
          hint: <span className="palette__note">{t('shell.palette.insert')}</span>,
          run: () => props.onInsertPrompt(p),
        })
    return out
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q, slow, sheet, sheetHit, chatHits, imageHits, videos, actions, chats.chats, history, lang])

  // the first runnable entry is active after every new query; when late server hits arrive
  // for the same query, the entry the owner moved to stays active (Enter runs what they chose)
  const chosen = useRef<string | null>(null)
  const lastQ = useRef<string | null>(null)
  useEffect(() => {
    const sameQ = lastQ.current === q
    lastQ.current = q
    if (!sameQ) chosen.current = null
    if (chosen.current) {
      const kept = items.findIndex((i) => i.id === chosen.current)
      if (kept >= 0) {
        setActive(kept)
        return
      }
    }
    const first = items.findIndex((i) => !i.disabled)
    setActive(first >= 0 ? first : 0)
  }, [q, items])
  const choose = (i: number) => {
    chosen.current = items[i]?.id ?? null
    setActive(i)
  }

  useEffect(() => {
    list.current?.querySelector<HTMLElement>(`[data-index="${active}"]`)?.scrollIntoView({ block: 'nearest' })
  }, [active])

  const runCmd = (c: Cmd | undefined) => {
    if (!c || c.disabled || !c.run) return
    close(false)
    try {
      const r = c.run()
      if (r instanceof Promise) r.catch((err) => toast(errorText(err), 'error'))
    } catch (err) {
      toast(errorText(err), 'error')
    }
  }

  const onKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.nativeEvent.isComposing) return
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault()
      if (!items.length) return
      const d = e.key === 'ArrowDown' ? 1 : -1
      choose((active + d + items.length) % items.length)
    } else if (e.key === 'Enter') {
      e.preventDefault()
      runCmd(items[active])
    }
  }

  const groupLabel = (g: Group) =>
    g === 'blatt'
      ? tr('shell.palette.group.sheet')
      : g === 'aktionen'
        ? tr('shell.palette.group.actions')
        : g === 'chats'
          ? q
            ? tr('shell.palette.group.chats')
            : tr('shell.palette.group.recentChats')
          : g === 'bilder'
            ? tr('shell.palette.group.images')
            : g === 'videos'
              ? tr('shell.palette.group.videos')
            : tr('shell.palette.group.prompts')
  const groups: { g: Group; entries: { c: Cmd; i: number }[] }[] = []
  items.forEach((c, i) => {
    const last = groups[groups.length - 1]
    if (last && last.g === c.group) last.entries.push({ c, i })
    else groups.push({ g: c.group, entries: [{ c, i }] })
  })
  const activeItem = items[active]
  const searching = q.length >= 2 && !sheet && (chatHits.loading || imageHits.loading || chatHits.q !== slow || imageHits.q !== slow)
  const announce = !q ? '' : searching ? '' : items.length ? tr('shell.palette.found', { count: items.length }) : tr('shell.palette.nothingFor', { q })

  return (
    <dialog
      ref={ref}
      className="confirm palette"
      aria-label={tr('shell.palette.label')}
      onCancel={(e) => {
        e.preventDefault()
        e.stopPropagation()
        close()
      }}
      onClick={(e) => {
        if (e.target === ref.current) close()
      }}
    >
      <div className="palette__field">
        <Search width={18} height={18} strokeWidth={1.75} aria-hidden className="palette__icon" />
        <input
          ref={input}
          className="palette__input"
          type="text"
          role="combobox"
          aria-expanded="true"
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={activeItem ? `${listId}-${active}` : undefined}
          aria-label={tr('shell.palette.input')}
          placeholder={tr(phone ? 'shell.palette.placeholderShort' : 'shell.palette.placeholder')}
          autoComplete="off"
          autoCorrect="off"
          spellCheck={false}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={onKeyDown}
        />
        {loading && <Spinner size={14} />}
        <IconButton label={tr('shell.palette.close')} size="sm" onClick={() => close()} className="palette__close">
          <X width={16} height={16} aria-hidden />
        </IconButton>
      </div>

      {/* a listbox needs options: while nothing is found, the list is a plain region with the note */}
      <div
        ref={list}
        className="palette__list"
        role={items.length ? 'listbox' : undefined}
        id={listId}
        aria-label={items.length ? tr('shell.palette.results') : undefined}
      >
        {groups.map(({ g, entries }) => (
          <div key={g} role="group" aria-labelledby={`${listId}-g-${g}`} className="palette__group">
            <div className="palette__group-label" id={`${listId}-g-${g}`} role="presentation">
              {groupLabel(g)}
            </div>
            {entries.map(({ c, i }) => (
              <div
                key={c.id}
                id={`${listId}-${i}`}
                data-index={i}
                role="option"
                aria-selected={i === active}
                aria-disabled={c.disabled ? true : undefined}
                className={cx('palette__item', i === active && 'is-active', c.disabled && 'is-disabled')}
                onMouseMove={() => i !== active && choose(i)}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => runCmd(c)}
              >
                {c.thumb ? (
                  <img className="palette__thumb" src={c.thumb} alt="" aria-hidden decoding="async" />
                ) : (
                  <span className="palette__item-icon">{c.icon}</span>
                )}
                <span className="palette__text">
                  <span className="palette__label" title={typeof c.label === 'string' ? c.label : undefined}>
                    {c.label}
                  </span>
                  {(c.disabled || c.sub) && <span className="palette__sub">{c.disabled ?? c.sub}</span>}
                </span>
                {c.hint}
              </div>
            ))}
          </div>
        ))}
        {q && !items.length && !searching && (
          <div className="palette__empty">
            <p className="palette__empty-title">{tr('shell.palette.nothingFor', { q })}</p>
            <p className="palette__empty-text">{tr('shell.palette.emptyText')}</p>
          </div>
        )}
      </div>

      <div className="palette__foot">
        <span>
          <Kbd>↑</Kbd>
          <Kbd>↓</Kbd> {tr('shell.palette.footSelect')}
        </span>
        <span>
          <Kbd>↵</Kbd> {tr('shell.palette.footRun')}
        </span>
        <span>
          <Kbd>esc</Kbd> {tr('shell.palette.footClose')}
        </span>
        <button
          type="button"
          className="link-btn link-btn--muted palette__all"
          onClick={() => {
            close(false)
            props.onShortcuts()
          }}
        >
          {tr('shell.palette.allShortcuts')}
        </button>
      </div>
      <p className="sr-only" role="status">
        {announce}
      </p>
    </dialog>
  )
}

/* ---------- keyboard shortcut overview ("?") ---------- */

type Row = { keys: ReactNode; text: string }

function K({ children }: { children: string }) {
  return <Kbd>{children}</Kbd>
}

/** Two columns on wide windows: Everywhere, Chat, Image left; Viewer and Edit right. Built at render time (language). */
function sections(): { title: string; col: 1 | 2; rows: Row[] }[] {
  const MOD = modKey()
  const or = <span className="keys__or">{t('shell.keys.word.or')}</span>
  const word = (k: 'click' | 'rightClick' | 'doubleClick' | 'dragPinch') => <span className="keys__word">{t(`shell.keys.word.${k}`)}</span>
  const space = t('shell.keys.word.space')
  // the changeable ones stand in lib/shortcuts.ts; the others mean the same everywhere and stay as they are
  const shown = (id: ShortcutId) => shortcut(id) ? <Keys id={id} />
    : <span className="keys__word">{t(ownShortcuts().keys[id] === '' ? 'appMore.keys.none' : 'appMore.keys.off')}</span>
  const own = (scope: ShortcutScope, without: readonly ShortcutId[] = []): Row[] =>
    SHORTCUTS.filter((s) => s.scope === scope && !without.includes(s.id)).map((s) => ({ keys: shown(s.id), text: t(s.text) }))
  return [
    {
      title: t('shell.keys.sec.everywhere'),
      col: 1,
      rows: [
        ...own('everywhere'),
      ],
    },
    {
      title: t('shell.keys.sec.chat'),
      col: 1,
      rows: [
        { keys: <K>↵</K>, text: t('shell.keys.row.send') },
        { keys: <><K>⇧</K><K>↵</K></>, text: t('shell.keys.row.newLine') },
        ...own('chat'),
      ],
    },
    {
      title: t('shell.keys.sec.image'),
      col: 1,
      rows: [
        { keys: <><K>{MOD}</K><K>↵</K></>, text: t('shell.keys.row.generate') },
        { keys: <K>↑</K>, text: t('shell.keys.row.earlierPrompt') },
        { keys: <><K>{MOD}</K>{word('click')}{or}<K>⇧</K><K>{space}</K></>, text: t('shell.keys.row.selectToggle') },
        { keys: <><K>↵</K>{or}<K>{space}</K></>, text: t('shell.keys.row.selectMore') },
        { keys: <><K>⇧</K>{word('click')}</>, text: t('shell.keys.row.selectRange') },
        ...own('image'),
        { keys: <>{word('rightClick')}{or}<K>⇧</K><K>F10</K></>, text: t('shell.keys.row.imageMenu') },
        { keys: <K>⌫</K>, text: t('shell.keys.row.selectionTrash') },
        { keys: <><K>{MOD}</K><K>Z</K></>, text: t('shell.keys.row.undoTrash') },
        { keys: <K>esc</K>, text: t('shell.keys.row.clearSelection') },
      ],
    },
    {
      title: t('shell.keys.sec.viewer'),
      col: 2,
      rows: [
        { keys: <><K>←</K><K>→</K></>, text: t('shell.keys.row.prevNext') },
        ...own('viewer', ['viewer.actualSize', 'viewer.zoomIn', 'viewer.zoomOut', 'viewer.fit']),
        { keys: <>{shown('viewer.actualSize')}{or}{word('doubleClick')}</>, text: t('shell.keys.row.actualSize') },
        { keys: <>{shown('viewer.zoomIn')}{shown('viewer.zoomOut')}{shown('viewer.fit')}</>, text: t('shell.keys.row.zoom') },
        { keys: word('dragPinch'), text: t('shell.keys.row.pan') },
        { keys: <K>⌫</K>, text: t('shell.keys.row.trash') },
        { keys: <K>esc</K>, text: t('shell.keys.row.fitThenClose') },
      ],
    },
    {
      title: t('shell.keys.sec.edit'),
      col: 2,
      rows: [
        { keys: <><K>{MOD}</K><K>↵</K></>, text: t('shell.keys.row.editStart') },
        { keys: <><K>{MOD}</K><K>Z</K>{or}<K>⌫</K></>, text: t('shell.keys.row.undoStroke') },
        { keys: <K>esc</K>, text: t('shell.keys.row.editClose') },
      ],
    },
    {
      title: t('look.keys.title'),
      col: 2,
      rows: [
        ...own('workspace'),
        { keys: <><K>{isMac ? '⌥' : 'Alt'}</K><K>1</K>–<K>7</K></>, text: t('look.keys.tabs') },
        { keys: <><K>{MOD}</K><K>Z</K></>, text: t('look.keys.undo') },
        { keys: <><K>{MOD}</K><K>⇧</K><K>Z</K></>, text: t('look.keys.redo') },
        { keys: <><K>←</K><K>→</K><K>↑</K><K>↓</K></>, text: t('look.keys.move') },
        { keys: <><K>⇧</K><K>←</K><K>→</K><K>↑</K><K>↓</K></>, text: t('look.keys.far') },
      ],
    },
  ]
}

export function ShortcutsDialog({ onClose, edit = false }: { onClose: () => void; /** Opens where the keys can be changed. */ edit?: boolean }) {
  const tr = useT()
  useOwnShortcuts()
  const SECTIONS = sections()
  const [editing, setEditing] = useState(edit)
  const recording = useRef(false)
  const ref = useRef<HTMLDialogElement>(null)
  useToastHost(ref)
  const titleId = useId()
  const prev = useRef<HTMLElement | null>(null)
  useLayoutEffect(() => {
    prev.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const d = ref.current
    if (d && !d.open) d.showModal()
    d?.focus()
  }, [])
  const close = () => {
    ref.current?.close()
    onClose()
    const back = prev.current
    if (back && back.isConnected && !back.closest('[hidden], [inert]')) back.focus({ preventScroll: true })
  }
  return (
    <dialog
      ref={ref}
      className="confirm keys-dialog"
      aria-labelledby={titleId}
      tabIndex={-1}
      onCancel={(e) => {
        e.preventDefault()
        e.stopPropagation()
        // Esc ends the recording of new keys first
        if (!recording.current) close()
      }}
      onKeyDown={(e) => {
        if (!editing && pressed(e, 'app.keys')) {
          e.preventDefault()
          e.stopPropagation()
          close()
        }
      }}
      onClick={(e) => {
        if (e.target === ref.current) close()
      }}
    >
      <header className="keys-dialog__head">
        <h2 id={titleId} className="confirm__title">
          {tr(editing ? 'appMore.keys.editTitle' : 'shell.keys.title')}
        </h2>
        <IconButton label={tr('shell.palette.close')} onClick={close} size="sm">
          <X width={16} height={16} aria-hidden />
        </IconButton>
      </header>
      <div className="keys-dialog__body" tabIndex={0} aria-label={tr('shell.keys.title')}>
        {editing ? <ShortcutEditor onRecording={(on) => { recording.current = on }} /> : ([1, 2] as const).map((col) => (
          <div key={col} className="keys-col">
        {SECTIONS.map((s, i) => ({ s, i })).filter(({ s }) => s.col === col).map(({ s, i }) => (
          // the index, not the title, in the id: "Edit …" has a space and would split the IDREF
          <section key={s.title} className="keys-sec" aria-labelledby={`${titleId}-s${i}`}>
            <h3 className="keys-sec__title" id={`${titleId}-s${i}`}>
              {s.title}
            </h3>
            <dl className="keys-list">
              {s.rows.map((r) => (
                <div key={r.text} className="keys-row">
                  <dt className="keys-row__text">{r.text}</dt>
                  <dd className="keys-row__keys">{r.keys}</dd>
                </div>
              ))}
            </dl>
          </section>
        ))}
          </div>
        ))}
      </div>
      <div className="keys-dialog__foot keys-dialog__foot--edit">
        <span>{tr('shell.keys.foot', { mod: modKey() })}</span>
        <button type="button" className="btn btn--ghost btn--sm" onClick={() => { close(); openMore('tour') }}>{tr('appMore.tour.start')}</button>
        <button type="button" className="btn btn--secondary btn--sm" onClick={() => setEditing(!editing)}>
          {tr(editing ? 'appMore.keys.done' : 'appMore.keys.edit')}
        </button>
      </div>
    </dialog>
  )
}
