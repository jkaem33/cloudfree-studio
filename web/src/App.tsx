import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ImagePlus, MessageSquare } from 'lucide-react'
import { api } from './api/client'
import type { StudioImage } from './api/types'
import { StudioProvider, useStudio } from './state/studio'
import { AkkuFinalDialog } from './components/Betrieb'
import { useChats } from './state/chats'
import { SIZES, basePrompt, isActive, type GalleryFilter } from './lib/format'
import { Sidebar, type Mode } from './components/Sidebar'
import { ChatView } from './components/ChatView'
import { ImageMode } from './components/ImageMode'
import { Viewer } from './components/Viewer'
import { ENGINE_SETTINGS_EVENT, PHONE_QUERY, ToastProvider, cx, useMediaQuery, useToast } from './components/ui'

/** Studio runs only on this Mac (127.0.0.1/::1): no login, the app starts right away. */
export default function App() {
  return (
    <ToastProvider>
      <StudioProvider enabled>
        <Shell />
        <AkkuFinalDialog />
      </StudioProvider>
    </ToastProvider>
  )
}

/* ---------- routing: /chat, /chat/:id, /bild, /bild/:imageId ---------- */

type Route =
  | { mode: 'chat'; /** undefined: "/" (last chat), null: new chat */ chatId: string | null | undefined }
  | { mode: 'bild'; imageId: string | null }

function parseRoute(path: string): Route {
  const [first, second] = path.split('/').filter(Boolean)
  const id = second ? safeDecode(second) : null
  if (first === 'bild') return { mode: 'bild', imageId: id }
  if (first === 'chat') return { mode: 'chat', chatId: id }
  return { mode: 'chat', chatId: undefined }
}

function safeDecode(s: string) {
  try {
    return decodeURIComponent(s)
  } catch {
    return s
  }
}

const chatPath = (id: string | null) => (id ? `/chat/${encodeURIComponent(id)}` : '/chat')
const imagePath = (id: string) => `/bild/${encodeURIComponent(id)}`

/** history.state marker: this entry was pushed by opening the viewer, so closing it can go back. */
interface HistoryMark {
  viewer?: boolean
}

function Shell() {
  const studio = useStudio()
  const [initialRoute] = useState(() => parseRoute(window.location.pathname))
  const chats = useChats(true, initialRoute.mode === 'chat' ? initialRoute.chatId : undefined)
  const toast = useToast()
  const mobile = useMediaQuery(PHONE_QUERY)
  const [route, setRoute] = useState<Route>(initialRoute)
  const [drawerOpen, setDrawerOpen] = useState(false)
  /** ⌘1/⌘2 jump the switch thumb; a click slides it. */
  const [instantSwitch, setInstantSwitch] = useState(false)
  const [viewerFrom, setViewerFrom] = useState<DOMRect | null>(null)
  const [announce, setAnnounce] = useState('')
  /** The drawer was opened by keyboard: focus its first action (a tap focuses the panel itself). */
  const drawerByKey = useRef(false)
  // gallery view (Alle, Entwürfe, Finals, Favoriten, Papierkorb) lives in the studio state: the server filters
  const filter = studio.view.filter
  const setFilter = useCallback((f: GalleryFilter) => studio.setView({ filter: f }), [studio])
  const [composerFocus, setComposerFocus] = useState(0)
  const drawerOpener = useRef<HTMLElement | null>(null)
  /** Element to focus when the drawer opens for a specific reason (e.g. the engine popover). */
  const drawerFocus = useRef<string | null>(null)
  const sidebarSlot = useRef<HTMLDivElement>(null)
  const mode: Mode = route.mode
  const modeRef = useRef(mode)
  modeRef.current = mode
  const activeIdRef = useRef(chats.activeId)
  activeIdRef.current = chats.activeId

  const navigate = useCallback((path: string, opts: { replace?: boolean; mark?: HistoryMark } = {}) => {
    const state = opts.mark ?? null
    if (opts.replace) window.history.replaceState(state, '', path)
    else if (window.location.pathname !== path) window.history.pushState(state, '', path)
    setRoute(parseRoute(path))
  }, [])

  // a file dropped anywhere but a drop zone (gallery, sidebar, header) must not replace Studio
  // in the tab, in both modes. Drop zones (chat composer, image composer) handle it first.
  useEffect(() => {
    const guard = (e: DragEvent) => {
      if (!e.dataTransfer?.types.includes('Files')) return
      const handled = e.defaultPrevented
      e.preventDefault()
      if (e.type === 'drop' && !handled && modeRef.current === 'bild') toast('Fotos zieh bitte aufs Eingabefeld unten.')
    }
    window.addEventListener('dragover', guard)
    window.addEventListener('drop', guard)
    return () => {
      window.removeEventListener('dragover', guard)
      window.removeEventListener('drop', guard)
    }
  }, [toast])

  // back / forward: the URL drives mode, chat and viewer
  useEffect(() => {
    const onPop = () => {
      const r = parseRoute(window.location.pathname)
      setRoute(r)
      if (r.mode === 'chat' && r.chatId !== undefined && r.chatId !== activeIdRef.current) {
        if (r.chatId) chats.selectChat(r.chatId)
        else chats.newChat()
      }
    }
    window.addEventListener('popstate', onPop)
    return () => window.removeEventListener('popstate', onPop)
  }, [chats])

  // in Chat mode the URL follows the open chat (a new chat gets its id after the first message)
  useEffect(() => {
    if (route.mode !== 'chat') return
    const expected = chatPath(chats.activeId)
    if (window.location.pathname !== expected) navigate(expected, { replace: true })
  }, [route.mode, chats.activeId, navigate])

  const switchMode = useCallback(
    (m: Mode, viaKeyboard = false) => {
      setInstantSwitch(viaKeyboard)
      setDrawerOpen(false)
      if (m === modeRef.current && !(m === 'bild' && route.mode === 'bild' && route.imageId)) return
      navigate(m === 'chat' ? chatPath(activeIdRef.current) : '/bild')
      if (m === 'chat') setComposerFocus((n) => n + 1)
      else studio.requestPromptFocus()
    },
    [navigate, route, studio],
  )

  // the drawer only exists on the phone; iPad and Mac keep the sidebar
  useEffect(() => {
    if (!mobile) setDrawerOpen(false)
  }, [mobile])

  const newChat = useCallback(() => {
    chats.newChat()
    navigate(chatPath(null))
    setDrawerOpen(false)
    setComposerFocus((n) => n + 1)
  }, [chats, navigate])

  const newImage = useCallback(() => {
    const before = studio.draft
    setDrawerOpen(false)
    if (modeRef.current !== 'bild' || route.mode !== 'bild' || route.imageId) navigate('/bild')
    if (before.prompt.trim() || before.seed || before.vorlage) {
      studio.setDraft({ prompt: '', seed: '', vorlage: null })
      toast('Prompt geleert', 'neutral', {
        label: 'Rückgängig',
        onClick: () => studio.setDraft({ prompt: before.prompt, seed: before.seed, vorlage: before.vorlage }),
      })
    }
    studio.requestPromptFocus()
  }, [studio, navigate, route, toast])

  // ⌘K new chat · ⌘1 Chat · ⌘2 Bild · Esc closes the drawer
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const mod = (e.metaKey || e.ctrlKey) && !e.shiftKey && !e.altKey
      if (mod && e.key.toLowerCase() === 'k') {
        // an open modal (e.g. "Final abbrechen?") would stay in the top layer of the hidden pane
        // and leave the whole app inert behind an invisible dialog
        if (document.querySelector('dialog[open]')) return
        e.preventDefault()
        newChat()
        return
      }
      if (mod && (e.key === '1' || e.key === '2')) {
        if (document.querySelector('dialog[open]')) return
        e.preventDefault()
        switchMode(e.key === '1' ? 'chat' : 'bild', true)
        return
      }
      if (e.key === 'Escape' && drawerOpen) setDrawerOpen(false)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [newChat, switchMode, drawerOpen])

  const activeJobs = studio.jobs.filter((t) => isActive(t.job)).length
  useEffect(() => {
    document.title = activeJobs > 0 ? `(${activeJobs}) Studio` : 'Studio'
  }, [activeJobs])

  /* ---------- viewer: lives in the URL (/bild/:imageId) ---------- */

  const viewerId = route.mode === 'bild' ? route.imageId : null
  useEffect(() => {
    if (!viewerId) setViewerFrom(null)
  }, [viewerId])
  // the server already filtered and searched: the loaded list is the viewer's list
  const filtered = studio.gallery.images
  const lastIndex = useRef(0)

  const openImage = useCallback(
    (img: StudioImage, from?: DOMRect) => {
      setDrawerOpen(false)
      setViewerFrom(from ?? null)
      navigate(imagePath(img.id), { mark: { viewer: true } })
    },
    [navigate],
  )

  const closeViewer = useCallback(() => {
    const mark = window.history.state as HistoryMark | null
    if (mark?.viewer) window.history.back()
    else navigate('/bild', { replace: true })
  }, [navigate])

  const viewer = useMemo(() => {
    if (!viewerId) return null
    const i = filtered.findIndex((x) => x.id === viewerId)
    if (i >= 0) return { list: filtered, index: i }
    const one = studio.imageById.get(viewerId)
    if (one) return { list: [one], index: 0 }
    // the open image was deleted: stay at the same place in the list
    if (studio.missingImages.has(viewerId) && filtered.length > 0)
      return { list: filtered, index: Math.min(lastIndex.current, filtered.length - 1) }
    return null
  }, [viewerId, filtered, studio.imageById, studio.missingImages])

  const { ensureImage, missingImages } = studio
  useEffect(() => {
    if (!viewerId) return
    if (viewer) {
      const shown = viewer.list[viewer.index]
      if (viewer.list === filtered) lastIndex.current = viewer.index
      if (shown && shown.id !== viewerId) navigate(imagePath(shown.id), { replace: true, mark: window.history.state })
      return
    }
    if (missingImages.has(viewerId)) {
      navigate('/bild', { replace: true })
      toast('Dieses Bild gibt es nicht mehr.')
    } else if (studio.gallery.loaded) ensureImage(viewerId)
  }, [viewerId, viewer, filtered, missingImages, ensureImage, navigate, toast, studio.gallery.loaded])

  // pull the next page when the viewer reaches the end of what is loaded
  useEffect(() => {
    if (viewer && viewer.list === filtered && viewer.index >= filtered.length - 2 && studio.gallery.nextCursor) {
      studio.loadMoreImages()
    }
  }, [viewer, filtered, studio])

  const takePrompt = (img: StudioImage) => {
    // an upscaled image has no size Studio offers: keep the composer's size then
    const offered = SIZES.some((x) => x.w === img.width && x.h === img.height)
    // edits: the original's scene, not the wrapped instruction; figures stay "@Name"
    const prompt = basePrompt(img)
    const fromOriginal = (img.art === 'bearbeiten' || img.art === 'retusche') && prompt !== img.prompt
    studio.setDraft({
      prompt,
      negative: '',
      ...(offered ? { width: img.width, height: img.height } : {}),
      seed: String(img.seed),
    })
    const what = fromOriginal ? 'Prompt des Originals' : 'Prompt'
    toast(
      offered
        ? `${what}, Größe und Seed übernommen`
        : `${what} und Seed übernommen, die Größe bleibt (hochskaliertes Bild)`,
    )
    const mark = window.history.state as HistoryMark | null
    if (mark?.viewer) {
      // the viewer pushed its own entry: step back instead of stacking a second /bild
      const after = () => {
        const r = parseRoute(window.location.pathname)
        if (r.mode !== 'bild' || r.imageId) navigate('/bild', { replace: true })
        studio.requestPromptFocus()
      }
      window.addEventListener('popstate', after, { once: true })
      window.history.back()
    } else {
      navigate('/bild', { replace: true })
      studio.requestPromptFocus()
    }
  }

  const applyHelperPrompt = (prompt: string) => {
    const before = studio.draft.prompt
    studio.setDraft({ prompt })
    studio.dismissHelperResult()
    navigate('/bild')
    studio.requestPromptFocus()
    if (before.trim() && before !== prompt) {
      toast('Prompt ersetzt', 'neutral', {
        label: 'Rückgängig',
        onClick: () => studio.setDraft({ prompt: before }),
      })
    }
  }

  /* ---------- drawer (phone) ---------- */

  const openDrawer = useCallback((e?: React.MouseEvent) => {
    drawerOpener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
    // click events from the keyboard (Enter/Space) carry detail 0
    drawerByKey.current = !!e && e.detail === 0
    setDrawerOpen(true)
  }, [])

  // drawer: move focus in, keep the page behind it inert, give focus back on close
  const wasOpen = useRef(false)
  useEffect(() => {
    if (drawerOpen) {
      wasOpen.current = true
      requestAnimationFrame(() => {
        const slot = sidebarSlot.current
        const selector = drawerFocus.current ?? (drawerByKey.current ? '.new-chat' : '.sidebar')
        drawerFocus.current = null
        const target = slot?.querySelector<HTMLElement>(selector) ?? slot?.querySelector<HTMLElement>('.sidebar')
        target?.focus({ preventScroll: true })
      })
    } else if (wasOpen.current) {
      wasOpen.current = false
      const back = drawerOpener.current
      drawerOpener.current = null
      if (back && back.isConnected && !back.closest('[hidden], [inert]')) back.focus()
    }
  }, [drawerOpen])

  // drawer follows the finger: drag left to close, released past a third or flicked, it goes
  const drawerDrag = useRef<{ id: number; x: number; y: number; t: number; dx: number; axis: 'x' | 'y' | null } | null>(null)
  const onDrawerDown = (e: React.PointerEvent) => {
    if (!mobile || !drawerOpen || e.pointerType === 'mouse') return
    drawerDrag.current = { id: e.pointerId, x: e.clientX, y: e.clientY, t: e.timeStamp, dx: 0, axis: null }
  }
  const onDrawerMove = (e: React.PointerEvent) => {
    const d = drawerDrag.current
    const slot = sidebarSlot.current
    if (!d || d.id !== e.pointerId || !slot) return
    const dx = e.clientX - d.x
    const dy = e.clientY - d.y
    if (!d.axis && Math.hypot(dx, dy) > 8) d.axis = Math.abs(dx) > Math.abs(dy) ? 'x' : 'y'
    if (d.axis !== 'x') return
    d.dx = Math.min(0, dx)
    const w = slot.offsetWidth || 300
    slot.style.transition = 'none'
    slot.style.transform = `translateX(${d.dx}px)`
    document.documentElement.style.setProperty('--scrim-o', String(1 + d.dx / w))
  }
  const onDrawerUp = (e: React.PointerEvent) => {
    const d = drawerDrag.current
    drawerDrag.current = null
    const slot = sidebarSlot.current
    if (!d || d.id !== e.pointerId || !slot || d.axis !== 'x') return
    const w = slot.offsetWidth || 300
    const v = d.dx / Math.max(1, e.timeStamp - d.t)
    slot.style.transition = ''
    slot.style.transform = ''
    document.documentElement.style.removeProperty('--scrim-o')
    if (d.dx < -w / 3 || v < -0.35 || d.dx < -60) setDrawerOpen(false)
  }

  // iOS: the software keyboard does not shrink 100dvh. Follow the visual viewport instead,
  // hide the tab bar while typing and undo Safari's page pan.
  useEffect(() => {
    const vv = window.visualViewport
    if (!vv) return
    const root = document.documentElement
    const on = () => {
      const open = window.innerHeight - vv.height > 120
      root.classList.toggle('kb-open', open)
      if (open) root.style.setProperty('--app-h', `${vv.height}px`)
      else root.style.removeProperty('--app-h')
      if (open && vv.offsetTop > 0) window.scrollTo(0, 0)
    }
    vv.addEventListener('resize', on)
    vv.addEventListener('scroll', on)
    return () => {
      vv.removeEventListener('resize', on)
      vv.removeEventListener('scroll', on)
    }
  }, [])

  // the engine popover lives in the sidebar: on the phone, "Details" opens the drawer with it
  useEffect(() => {
    if (!mobile) return
    const onOpen = () => {
      // already open (footer warning inside the drawer): the popover handles focus itself
      if (wasOpen.current) return
      drawerOpener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
      drawerFocus.current = '.engine-pop'
      setDrawerOpen(true)
    }
    window.addEventListener(ENGINE_SETTINGS_EVENT, onOpen)
    return () => window.removeEventListener(ENGINE_SETTINGS_EVENT, onOpen)
  }, [mobile])

  // "In Arbeit" in the sidebar: show that job's tile in the feed
  const showJob = useCallback(
    (id: string) => {
      setDrawerOpen(false)
      const job = studio.jobs.find((t) => t.job.id === id)?.job
      // the job's tile sits in "Alle" (and in its own preset view): leave favourites, trash and search
      if (job && ((filter !== 'alle' && filter !== job.preset) || studio.view.q)) studio.setView({ filter: 'alle', q: '' })
      requestAnimationFrame(() =>
        requestAnimationFrame(() => {
          const el = document.querySelector<HTMLElement>(`li[data-job-id="${CSS.escape(id)}"]`)
          el?.scrollIntoView({
            block: 'nearest',
            behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth',
          })
        }),
      )
    },
    [studio, filter],
  )

  // a job finished or failed: say so where the owner is looking
  const { subscribeJobTransitions, imageById } = studio
  const imageByIdRef = useRef(imageById)
  imageByIdRef.current = imageById
  useEffect(
    () =>
      subscribeJobTransitions(({ job }) => {
        if (job.state === 'fehler') {
          toast(`${job.sheet} fehlgeschlagen${job.error ? `: ${job.error}` : ''}`, 'error')
          return
        }
        if (job.state === 'fertig') setAnnounce(`${job.sheet} fertig`)
        // in Bild mode the image takes its tile's place in the feed: no toast needed
        if (job.state !== 'fertig' || modeRef.current === 'bild' || !job.image_id) return
        const imageId = job.image_id
        toast(`${job.sheet} fertig`, 'neutral', {
          label: 'Öffnen',
          onClick: async () => {
            const known = imageByIdRef.current.get(imageId)
            try {
              openImage(known ?? (await api.image(imageId)))
            } catch {
              navigate('/bild')
            }
          },
        })
      }),
    [subscribeJobTransitions, toast, openImage, navigate],
  )

  const drawerMode = mobile
  const behindDrawer = drawerMode && drawerOpen ? true : undefined

  return (
    <div className={cx('app', `app--${mode}`, drawerMode && 'app--drawer', drawerOpen && 'drawer-open')}>
      <p className="sr-only" role="status">
        {announce}
      </p>
      {drawerMode && <div className="scrim" onClick={() => setDrawerOpen(false)} aria-hidden />}
      <div
        className="sidebar-slot"
        ref={sidebarSlot}
        inert={drawerMode && !drawerOpen ? true : undefined}
        onPointerDown={onDrawerDown}
        onPointerMove={onDrawerMove}
        onPointerUp={onDrawerUp}
        onPointerCancel={onDrawerUp}
      >
        <Sidebar
          mode={mode}
          chats={chats}
          drawer={drawerMode}
          showSwitch={!mobile}
          instantSwitch={instantSwitch}
          onShowJob={showJob}
          onClose={() => setDrawerOpen(false)}
          onMode={switchMode}
          onNewChat={newChat}
          onSelectChat={(id) => {
            chats.selectChat(id)
            navigate(chatPath(id))
            setDrawerOpen(false)
          }}
          onNewImage={newImage}
          filter={filter}
          onFilter={(f) => {
            setFilter(f)
            setDrawerOpen(false)
          }}
        />
      </div>

      <div className="main-slot" inert={behindDrawer}>
        <ChatView
          chats={chats}
          active={mode === 'chat'}
          showMenuButton={drawerMode}
          onOpenDrawer={openDrawer}
          onUsePrompt={applyHelperPrompt}
          onNewChat={newChat}
          composerFocus={composerFocus}
        />
        <ImageMode
          active={mode === 'bild'}
          filter={filter}
          stream={chats.stream}
          onOpenImage={openImage}
          showMenuButton={drawerMode}
          onOpenDrawer={openDrawer}
          onNewImage={newImage}
        />
      </div>

      {mobile && (
        <nav className="tabbar" aria-label="Modus" inert={behindDrawer}>
          <TabButton label="Chat" on={mode === 'chat'} onClick={() => switchMode('chat')}>
            <MessageSquare width={22} height={22} strokeWidth={1.75} aria-hidden />
          </TabButton>
          <TabButton label="Bild" on={mode === 'bild'} onClick={() => switchMode('bild')} badge={mode !== 'bild' && activeJobs ? activeJobs : undefined}>
            <ImagePlus width={22} height={22} strokeWidth={1.75} aria-hidden />
          </TabButton>
        </nav>
      )}

      {viewer && viewerId && (
        <Viewer
          list={viewer.list}
          index={viewer.index}
          onIndex={(i) => {
            const target = viewer.list[i]
            if (target) navigate(imagePath(target.id), { replace: true, mark: window.history.state })
          }}
          onClose={closeViewer}
          onUsePrompt={takePrompt}
          onOpenImage={(img) => navigate(imagePath(img.id), { replace: true, mark: window.history.state })}
          onOpenId={(id) => navigate(imagePath(id), { replace: true, mark: window.history.state })}
          from={viewerFrom}
        />
      )}
    </div>
  )
}

function TabButton({
  label,
  on,
  onClick,
  badge,
  children,
}: {
  label: string
  on: boolean
  onClick: () => void
  badge?: number
  children: React.ReactNode
}) {
  return (
    <button type="button" className={cx('tab', on && 'is-on')} aria-current={on ? 'page' : undefined} onClick={onClick}>
      <span className="tab__icon">
        {children}
        {badge ? (
          <span className="tab__badge" aria-label={`${badge} Aufträge aktiv`}>
            {badge}
          </span>
        ) : null}
      </span>
      <span className="tab__label">{label}</span>
    </button>
  )
}
