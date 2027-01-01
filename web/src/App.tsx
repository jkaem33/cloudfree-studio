import { useCallback, useEffect, useEffectEvent, useMemo, useRef, useState } from 'react'
import { clearView } from './lib/underlap'
import { dockProgress } from './lib/dock'
import { addFailure, type Failures } from './lib/failures'
import { ChevronLeft, Clapperboard, ImagePlus, MessageSquare } from 'lucide-react'
import { api } from './api/client'
import type { ChatImage, Job, StudioImage } from './api/types'
import { IdleLock } from './components/IdleLock'
import { NACHTSCHICHT_EVENT, StudioProvider, errorText, useStudio } from './state/studio'
import { AkkuDialog } from './components/Operations'
import { useChats } from './state/chats'
import { SIZES, basePrompt, isActive, jobProgress, queueCompare, type GalleryFilter } from './lib/format'
import { Sidebar, type Mode } from './components/Sidebar'
import { ChatView } from './components/ChatView'
import { ImageMode } from './components/ImageMode'
import { VideoMode } from './components/VideoMode'
import { VIDEO_NEW_EVENT, VIDEO_OPEN_EVENT, isWorking, showShelf, useVideos, type VideoShelf, type VideoStart } from './state/videos'
import { Viewer } from './components/Viewer'
import { ENGINE_SETTINGS_EVENT, PALETTE_EVENT, PHONE_QUERY, SETTINGS_EVENT, ToastProvider, cx, useAnnounce, useMediaQuery, useNow, useToast } from './components/ui'
import { CommandPalette, ShortcutsDialog, modalOpen } from './components/Controls'
import { pressed } from './lib/shortcuts'
import { SettingsPage } from './components/Settings'
import { OPEN_IMAGE_EVENT, StoryboardPage, openImage as showImage, useStoryboards } from './components/BigIdeas'
import { NachtschichtPage } from './components/NightShift'
import { ModelsPage } from './components/Models'
import { Onboarding } from './components/Onboarding'
import { useFirstLanguage } from './components/FirstLanguage'
import { PersistNotice } from './components/PersistNotice'
import { MoreDialogs } from './components/MoreDialogs'
import { BookmarksDialog } from './components/BookmarksDialog'
import { ChatImport } from './components/ChatImport'
import { useChatNotice } from './state/chatNotice'
import { useVideoNotice } from './state/videoNotice'
import { MODELS_PAGE_EVENT, MODELS_PATH } from './state/models'
import { useOpenedFiles } from './lib/openedFiles'
import { useSavedFiles } from './lib/savedFiles'
import { inAddress, renamePage, useWorkspacePlace } from './lib/workspaceAddress'
import { keepShelf, shelfIn } from './lib/shelfAddress'
import { CHAT_WITH_EVENT } from './state/area'
import { quoted } from './components/useChatFlow'
import { chatDraft, setDraft } from './lib/drafts'
import { notifyMac, studioInBackground, useNotifyPrefs } from './lib/notify'
import { t, useT } from './i18n'

/** Studio runs only on this Mac (127.0.0.1/::1): no login, the app starts right away. */
export default function App() {
  return (
    <ToastProvider>
      <StudioProvider enabled>
        <Shell />
        <AkkuDialog />
        <PersistNotice />
        <MoreDialogs />
      </StudioProvider>
    </ToastProvider>
  )
}

/* ---------- routing: /chat, /chat/:id, /bild, /bild/:imageId, /video, /video/:id, /storyboard(/:id), /nachtschicht(/:id), /einstellungen, /models ---------- */

type Route =
  | { mode: 'chat'; /** undefined: "/" (last chat), null: new chat */ chatId: string | null | undefined }
  | { mode: 'bild'; imageId: string | null }
  | { mode: 'video'; videoId: string | null }
  | { mode: 'einstellungen' }
  /** The model manager, a sub-page of the settings (the sidebar keeps the last mode). */
  | { mode: 'models' }
  /** A storyboard page (null: new storyboard); the sidebar stays in Image mode. */
  | { mode: 'storyboard'; id: string | null }
  /** The night shift page (null: plan a new one); the sidebar stays in Image mode. */
  | { mode: 'nachtschicht'; id: string | null }

const SETTINGS_PATH = '/einstellungen'

function parseRoute(path: string): Route {
  const [first, second] = path.split('/').filter(Boolean)
  const id = second ? safeDecode(second) : null
  if (first === 'einstellungen') return { mode: 'einstellungen' }
  if (first === 'models' || first === 'modelle') return { mode: 'models' }
  if (first === 'storyboard') return { mode: 'storyboard', id }
  if (first === 'nachtschicht') return { mode: 'nachtschicht', id }
  if (first === 'bild') return { mode: 'bild', imageId: id }
  if (first === 'video') return { mode: 'video', videoId: id }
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
const storyboardPath = (id: string | null) => (id ? `/storyboard/${encodeURIComponent(id)}` : '/storyboard')
const nachtschichtPath = (id: string | null) => (id ? `/nachtschicht/${encodeURIComponent(id)}` : '/nachtschicht')
const imagePath = (id: string) => `/bild/${encodeURIComponent(id)}`
const videoPath = (id: string | null) => (id ? `/video/${encodeURIComponent(id)}` : '/video')

/** The input field of each mode, for the skip link. */
const INPUT_OF: Record<Mode, string> = { chat: 'composer-input', bild: 'image-prompt', video: 'video-prompt' }

/** history.state marker: this entry was pushed by opening the viewer, so closing it can go back. */
interface HistoryMark {
  viewer?: boolean
  /** The step back leads into the workspace, not to a page. */
  fromWorkspace?: boolean
  /** Where the Models page was opened: the step back leads there. */
  modelsFrom?: 'settings' | 'page'
}

/** The names of the shelves in the address, the same for images and videos. */
const VIDEO_SHELF: Record<GalleryFilter, VideoShelf> = { alle: 'all', favoriten: 'favorites', papierkorb: 'trash' }
const SHELF_OF: Record<VideoShelf, GalleryFilter> = { all: 'alle', favorites: 'favoriten', trash: 'papierkorb' }

function Shell() {
  const studio = useStudio()
  useFirstLanguage()
  const tr = useT()
  const [initialRoute] = useState(() => {
    showShelf(VIDEO_SHELF[shelfIn('/video')])
    return parseRoute(window.location.pathname)
  })
  const chats = useChats(true, initialRoute.mode === 'chat' ? initialRoute.chatId : undefined)
  const toast = useToast()
  useSavedFiles()
  const [collapsed, setCollapsed] = useState(false)
  const mobile = useMediaQuery(PHONE_QUERY)
  const [route, setRoute] = useState<Route>(initialRoute)
  const [drawerOpen, setDrawerOpen] = useState(false)
  /** ⌘1/⌘2 jump the switch thumb; a click slides it. */
  const [instantSwitch, setInstantSwitch] = useState(false)
  const [viewerFrom, setViewerFrom] = useState<DOMRect | null>(null)
  const announce = useAnnounce()
  /** ⌘K command palette and the "?" shortcut overview. */
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [keysOpen, setKeysOpen] = useState(false)
  /** The drawer was opened by keyboard: focus its first action (a tap focuses the panel itself). */
  const drawerByKey = useRef(false)
  // gallery view (All images, Favorites, Trash) lives in the studio state: the server filters
  const filter = studio.view.filter
  const setFilter = useCallback((f: GalleryFilter) => studio.setView({ filter: f }), [studio])
  const [composerFocus, setComposerFocus] = useState(0)
  const [videoFocus, setVideoFocus] = useState(0)
  const videosWorking = useVideos((s) => s.videos.filter(isWorking).length)
  const drawerOpener = useRef<HTMLElement | null>(null)
  /** Element to focus when the drawer opens for a specific reason (e.g. the engine popover). */
  const drawerFocus = useRef<string | null>(null)
  const sidebarSlot = useRef<HTMLDivElement>(null)
  // the settings page keeps the sidebar of the mode it was opened from
  const lastMode = useRef<Mode>(
    route.mode === 'einstellungen' || route.mode === 'models' ? 'chat' : route.mode === 'storyboard' || route.mode === 'nachtschicht' ? 'bild' : route.mode,
  )
  if (route.mode === 'chat' || route.mode === 'bild' || route.mode === 'video') lastMode.current = route.mode
  else if (route.mode === 'storyboard' || route.mode === 'nachtschicht') lastMode.current = 'bild'
  const settingsOpen = route.mode === 'einstellungen'
  const modelsOpen = route.mode === 'models'
  const storyboardOpen = route.mode === 'storyboard'
  const storyboardId = route.mode === 'storyboard' ? route.id : null
  const nachtschichtOpen = route.mode === 'nachtschicht'
  const nachtschichtId = route.mode === 'nachtschicht' ? route.id : null
  const mode: Mode =
    route.mode === 'einstellungen' || route.mode === 'models' ? lastMode.current : route.mode === 'storyboard' || route.mode === 'nachtschicht' ? 'bild' : route.mode
  const settingsRef = useRef(settingsOpen || modelsOpen || storyboardOpen || nachtschichtOpen)
  settingsRef.current = settingsOpen || modelsOpen || storyboardOpen || nachtschichtOpen
  const modeRef = useRef(mode)
  modeRef.current = mode
  const activeIdRef = useRef(chats.activeId)
  activeIdRef.current = chats.activeId

  const navigate = useCallback((path: string, opts: { replace?: boolean; mark?: HistoryMark } = {}) => {
    const state = opts.mark ?? null
    if (opts.replace) renamePage(path, state)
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
      if (e.type === 'drop' && !handled && modeRef.current === 'bild') toast(t('shell.app.dropOnComposer'))
    }
    window.addEventListener('dragover', guard)
    window.addEventListener('drop', guard)
    return () => {
      window.removeEventListener('dragover', guard)
      window.removeEventListener('drop', guard)
    }
  }, [toast])

  // back / forward: the URL drives mode, chat and viewer
  const onPop = useEffectEvent(() => {
    const r = parseRoute(window.location.pathname)
    if (r.mode === 'bild') setFilter(shelfIn('/bild'))
    else if (r.mode === 'video') showShelf(VIDEO_SHELF[shelfIn('/video')])
    setRoute(r)
    if (r.mode === 'chat' && r.chatId !== undefined && r.chatId !== activeIdRef.current) {
      if (r.chatId) chats.selectChat(r.chatId)
      else chats.newChat()
    }
  })
  // Listens once: a listener that is replaced while the event runs (by another one that renders) misses it
  useEffect(() => {
    const listen = () => onPop()
    window.addEventListener('popstate', listen)
    return () => window.removeEventListener('popstate', listen)
  }, [])

  // in Chat mode the URL follows the open chat (a new chat gets its id after the first message)
  useEffect(() => {
    if (route.mode !== 'chat') return
    const expected = chatPath(chats.activeId)
    if (window.location.pathname !== expected) navigate(expected, { replace: true })
  }, [route.mode, chats.activeId, navigate])

  // Favorites and Trash stand in the address: a reload or Back shows them again
  const videoShelf = useVideos((s) => s.shelf)
  const lastPath = useRef(window.location.pathname)
  useEffect(() => {
    const samePage = lastPath.current === window.location.pathname
    lastPath.current = window.location.pathname
    if (route.mode === 'bild') keepShelf(filter, samePage)
    else if (route.mode === 'video') keepShelf(SHELF_OF[videoShelf], samePage)
  }, [route, filter, videoShelf])

  const showChat = (id: string) => {
    chats.selectChat(id)
    navigate(chatPath(id))
    setDrawerOpen(false)
  }
  const openVideo = useCallback((id: string | null, replace?: boolean) => {
    setDrawerOpen(false)
    navigate(videoPath(id), { replace })
  }, [navigate])
  useVideoNotice(() => mode === 'video' && !settingsOpen && !modelsOpen && document.visibilityState === 'visible', openVideo)
  useChatNotice((id) => route.mode === 'chat' && (id === chats.activeId || id === chats.besideId), showChat)

  const switchMode = useCallback(
    (m: Mode, viaKeyboard = false) => {
      setInstantSwitch(viaKeyboard)
      setDrawerOpen(false)
      const intoField = () => {
        if (m === 'chat') setComposerFocus((n) => n + 1)
        else if (m === 'video') setVideoFocus((n) => n + 1)
        else studio.requestPromptFocus()
      }
      const viewing = (route.mode === 'bild' && !!route.imageId) || (route.mode === 'video' && !!route.videoId)
      if (m === modeRef.current && !settingsRef.current && !viewing) {
        // ⌘1 / ⌘2 / ⌘3 in the mode already shown: still a jump into its input field
        if (viaKeyboard) intoField()
        return
      }
      navigate(m === 'chat' ? chatPath(activeIdRef.current) : m === 'video' ? '/video' : '/bild')
      intoField()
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

  /** From the workspace: a result goes into a new chat, as a quote above the question. It is not cut like a marked passage. */
  const discussText = useEffectEvent((text: string) => {
    document.querySelectorAll<HTMLDialogElement>('dialog.workspace[open]').forEach((dialog) => dialog.close())
    newChat()
    chats.setDraftTemporary(false)
    setDraft(chatDraft(null), (now) => `${now.trim() ? `${now.trimEnd()}\n\n` : ''}${quoted(text, 90_000)}`)
    toast(t('flow.topic.started'))
    requestAnimationFrame(() => {
      const field = document.getElementById(INPUT_OF.chat) as HTMLTextAreaElement | null
      field?.focus()
      field?.setSelectionRange(field.value.length, field.value.length)
    })
  })
  useEffect(() => {
    const on = (e: Event) => discussText((e as CustomEvent<string>).detail)
    window.addEventListener(CHAT_WITH_EVENT, on)
    return () => window.removeEventListener(CHAT_WITH_EVENT, on)
  }, [])

  /** From the viewer: the image goes into a new chat (critique: with the question, sent at once). */
  const [incoming, setIncoming] = useState<{ seq: number; images: ChatImage[]; text?: string | null } | null>(null)
  const discussImage = useCallback(
    async (img: StudioImage, kritik: boolean) => {
      try {
        const res = await api.discussImage(img.id, kritik)
        chats.newChat()
        navigate(chatPath(null))
        setDrawerOpen(false)
        setIncoming({ seq: Date.now(), images: [res.bild], text: kritik ? res.frage : null })
        if (!kritik) setComposerFocus((n) => n + 1)
      } catch (err) {
        toast(errorText(err), 'error')
      }
    },
    [chats, navigate, toast],
  )

  // files given to the Mac app wait in a new chat like dropped ones, and only the person sends them
  const openedFiles = useOpenedFiles((count) => {
    newChat()
    if (document.querySelector('dialog[open]')) toast(t('shell.app.fileOpened', { count }))
  })

  const newImage = useCallback(() => {
    const before = studio.draft
    setDrawerOpen(false)
    if (modeRef.current !== 'bild' || route.mode !== 'bild' || route.imageId) navigate('/bild')
    // a new image starts in the default format from the settings
    const size = studio.defaultSize
    const sizeChanged = before.width !== size.width || before.height !== size.height
    if (before.prompt.trim() || before.seed || before.vorlage || sizeChanged) {
      studio.setDraft({ prompt: '', seed: '', vorlage: null, width: size.width, height: size.height })
      if (before.prompt.trim() || before.seed || before.vorlage)
        toast(t('shell.app.promptCleared'), 'neutral', {
          label: t('common.action.undo'),
          onClick: () =>
            studio.setDraft({ prompt: before.prompt, seed: before.seed, vorlage: before.vorlage, width: before.width, height: before.height, sizeBefore: before.sizeBefore }),
        })
    }
    studio.requestPromptFocus()
  }, [studio, navigate, route, toast])

  /** The video area, with what the next clip starts from (a picture of the gallery, a prompt). */
  const [videoStart, setVideoStart] = useState<{ seq: number; start: VideoStart } | null>(null)
  const newVideo = useCallback(
    (start?: VideoStart) => {
      setDrawerOpen(false)
      setPaletteOpen(false)
      if (start) setVideoStart({ seq: Date.now(), start })
      navigate('/video')
      setVideoFocus((n) => n + 1)
    },
    [navigate],
  )
  useEffect(() => {
    const on = (e: Event) => newVideo((e as CustomEvent<VideoStart | undefined>).detail ?? undefined)
    window.addEventListener(VIDEO_NEW_EVENT, on)
    return () => window.removeEventListener(VIDEO_NEW_EVENT, on)
  }, [newVideo])
  useEffect(() => {
    const on = (e: Event) => openVideo((e as CustomEvent<string>).detail)
    window.addEventListener(VIDEO_OPEN_EVENT, on)
    return () => window.removeEventListener(VIDEO_OPEN_EVENT, on)
  }, [openVideo])

  /** Storyboard page (null: new storyboard). `replace`: no extra history entry (after create or delete). */
  const openStoryboard = useCallback(
    (id: string | null, replace = false) => {
      setDrawerOpen(false)
      navigate(storyboardPath(id), { replace })
    },
    [navigate],
  )

  /** Night shift page (null: plan a new one). */
  const openNachtschicht = useCallback(
    (id: string | null, replace = false) => {
      setDrawerOpen(false)
      navigate(nachtschichtPath(id), { replace })
    },
    [navigate],
  )

  // the night shift is done (often while nobody looks): a toast, and a Mac notification when away
  useEffect(() => {
    const on = (e: Event) => {
      const d = (e as CustomEvent).detail as { id?: string; phase?: string; gesehen?: boolean; zahlen?: { auswahl?: number } } | undefined
      if (!d?.id || d.phase !== 'fertig' || d.gesehen) return
      const id = d.id
      if (parseRoute(window.location.pathname).mode === 'nachtschicht') return
      const best = d.zahlen?.auswahl ?? 0
      const text = best ? t('shell.app.nightShiftDoneBest', { count: best }) : t('shell.app.nightShiftDone')
      if (studioInBackground()) notifyMac(text, t('shell.app.nightShiftNotifyBody'), { tag: `ns-${id}`, onOpen: () => openNachtschicht(id) })
      toast(text, 'neutral', { label: t('shell.app.overview'), onClick: () => openNachtschicht(id) })
    }
    window.addEventListener(NACHTSCHICHT_EVENT, on)
    return () => window.removeEventListener(NACHTSCHICHT_EVENT, on)
  }, [openNachtschicht, toast])

  // a job card in the chat, a contact sheet tile or a notice opens the image in the viewer
  useEffect(() => {
    const on = (e: Event) => {
      const id = (e as CustomEvent).detail?.id
      if (typeof id !== 'string') return
      setDrawerOpen(false)
      navigate(imagePath(id), { mark: { viewer: true, fromWorkspace: !!inAddress() } })
    }
    window.addEventListener(OPEN_IMAGE_EVENT, on)
    return () => window.removeEventListener(OPEN_IMAGE_EVENT, on)
  }, [navigate])

  const openSettingsPage = useCallback(() => {
    setDrawerOpen(false)
    setPaletteOpen(false)
    setKeysOpen(false)
    if (parseRoute(window.location.pathname).mode !== 'einstellungen') navigate(SETTINGS_PATH)
  }, [navigate])

  // The shortcuts for everywhere (lib/shortcuts.ts); Esc closes the drawer
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (pressed(e, 'app.palette')) {
        e.preventDefault()
        // ⌘K again closes it; above the viewer it opens too (the viewer is no confirm dialog)
        const palette = document.querySelector('dialog[open].palette')
        if (palette) {
          ;(palette as HTMLDialogElement).dispatchEvent(new Event('cancel', { cancelable: true }))
          return
        }
        // another modal (e.g. "Move to the Trash?") keeps the keyboard
        if (modalOpen()) return
        setKeysOpen(false)
        setPaletteOpen(true)
        return
      }
      if (pressed(e, 'app.newChat')) {
        // always keep the key from the browser (Chrome: bookmark manager), even under a dialog
        e.preventDefault()
        // an open modal would stay in the top layer of the hidden pane and leave the app inert
        if (document.querySelector('dialog[open]')) return
        newChat()
        return
      }
      if (pressed(e, 'app.keys') && !e.defaultPrevented) {
        if (modalOpen()) return
        e.preventDefault()
        setKeysOpen(true)
        return
      }
      if (pressed(e, 'app.settings')) {
        // always keep the key from the browser (Chrome: opens its settings), even under a dialog
        e.preventDefault()
        if (document.querySelector('dialog[open]')) return
        openSettingsPage()
        return
      }
      const to: Mode | null = pressed(e, 'app.chat') ? 'chat' : pressed(e, 'app.image') ? 'bild' : pressed(e, 'app.video') ? 'video' : null
      if (to) {
        if (document.querySelector('dialog[open]')) return
        e.preventDefault()
        switchMode(to, true)
        return
      }
      if (e.key === 'Escape' && drawerOpen) setDrawerOpen(false)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [newChat, switchMode, drawerOpen, openSettingsPage])

  // the Models page: from the palette, the model pill, the settings and the onboarding
  const openModels = useCallback(() => {
    setDrawerOpen(false)
    setPaletteOpen(false)
    setKeysOpen(false)
    const here = parseRoute(window.location.pathname).mode
    if (here !== 'models') navigate(MODELS_PATH, { mark: { modelsFrom: here === 'einstellungen' ? 'settings' : 'page' } })
  }, [navigate])
  const modelsFrom = modelsOpen ? (window.history.state as HistoryMark | null)?.modelsFrom : undefined
  useEffect(() => {
    window.addEventListener(MODELS_PAGE_EVENT, openModels)
    return () => window.removeEventListener(MODELS_PAGE_EVENT, openModels)
  }, [openModels])

  // the sidebar's gear button
  useEffect(() => {
    window.addEventListener(SETTINGS_EVENT, openSettingsPage)
    return () => window.removeEventListener(SETTINGS_EVENT, openSettingsPage)
  }, [openSettingsPage])

  // the sidebar's ⌘ button
  useEffect(() => {
    const on = () => {
      if (modalOpen()) return
      setKeysOpen(false)
      setPaletteOpen(true)
    }
    window.addEventListener(PALETTE_EVENT, on)
    return () => window.removeEventListener(PALETTE_EVENT, on)
  }, [])

  const activeJobs = studio.jobs.filter((t) => isActive(t.job)).length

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
      toast(t('shell.app.imageGone'))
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
    // A picture from the image editor: an empty prompt must not replace the one being written
    if (!prompt.trim()) return toast(t('shell.app.noPrompt'))
    const fromOriginal = (img.art === 'bearbeiten' || img.art === 'retusche') && prompt !== img.prompt
    studio.setDraft({
      prompt,
      negative: '',
      ...(offered ? { width: img.width, height: img.height } : {}),
      ...(Number.isInteger(img.seed) ? { seed: String(img.seed) } : {}),
    })
    toast(
      offered
        ? t(fromOriginal ? 'shell.app.takenAllOriginal' : 'shell.app.takenAll')
        : t(fromOriginal ? 'shell.app.takenKeepSizeOriginal' : 'shell.app.takenKeepSize'),
    )
    const mark = window.history.state as HistoryMark | null
    if (mark?.viewer && !mark.fromWorkspace) {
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

  /** A prompt from the palette (history) goes into the image composer, with undo. */
  const insertPrompt = (prompt: string) => {
    const before = studio.draft.prompt
    studio.setDraft({ prompt })
    navigate('/bild')
    studio.requestPromptFocus()
    if (before.trim() && before !== prompt) {
      toast(t('shell.app.promptReplaced'), 'neutral', {
        label: t('common.action.undo'),
        onClick: () => studio.setDraft({ prompt: before }),
      })
    }
  }

  const helperPrompt = useRef<(prompt: string) => void>(() => {})
  helperPrompt.current = (prompt) => {
    const before = studio.draft.prompt
    studio.setDraft({ prompt })
    studio.dismissHelperResult()
    navigate('/bild')
    studio.requestPromptFocus()
    if (before.trim() && before !== prompt) {
      toast(t('shell.app.promptReplaced'), 'neutral', {
        label: t('common.action.undo'),
        onClick: () => studio.setDraft({ prompt: before }),
      })
    }
  }
  // Always the same function: the Markdown of every answer depends on it and would render again with each token
  const applyHelperPrompt = useCallback((prompt: string) => helperPrompt.current(prompt), [])

  /* ---------- drawer (phone) ---------- */

  // the pressed button disappears with its side of the window: its counterpart gets the focus
  const collapseSidebar = useCallback((next: boolean) => {
    setCollapsed(next)
    setDrawerOpen(false)
    requestAnimationFrame(() => {
      const buttons = document.querySelectorAll<HTMLElement>(next ? '.pane-head__menu' : '.sidebar-collapse')
      Array.from(buttons).find((el) => el.getClientRects().length)?.focus()
    })
  }, [])

  const openDrawer = useCallback((e?: React.MouseEvent) => {
    if (!mobile) return collapseSidebar(false)
    drawerOpener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
    // click events from the keyboard (Enter/Space) carry detail 0
    drawerByKey.current = !!e && e.detail === 0
    setDrawerOpen(true)
  }, [mobile, collapseSidebar])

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

  // the engine popover lives in the sidebar: "Details" brings a collapsed sidebar back, on the
  // phone it opens the drawer
  useEffect(() => {
    const onOpen = () => {
      if (!mobile) return setCollapsed(false)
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
      // the job's tile sits in "Alle": leave favourites, trash, stars and search
      if (job && (filter !== 'alle' || studio.view.q || studio.view.sterne)) studio.setView({ filter: 'alle', q: '', sterne: 0 })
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

  // a job finished or failed: say so where the owner is looking. A Mac notification when
  // Studio is not in front (opt-in), a toast otherwise; in Image mode only when its tile is not
  // in sight (viewer open, scrolled away, another view), since the image takes its tile's place.
  const { subscribeJobTransitions } = studio
  const viewerOpenRef = useRef(false)
  /** Pictures that fail one after another for the same reason: one message that counts them. */
  const failedRef = useRef<Failures | null>(null)
  const jobsRef = useRef(studio.jobs)
  jobsRef.current = studio.jobs
  useEffect(
    () =>
      subscribeJobTransitions(({ job }) => {
        const away = studioInBackground()
        if (job.state === 'fehler') {
          const { key, ids } = (failedRef.current = addFailure(failedRef.current, job, jobsRef.current.map((x) => x.job), Date.now()))
          const count = ids.length
          // neutral text: macOS keeps notifications in its history and may show them on the lock screen
          const title = count > 1 ? t('shell.app.jobsFailed', { count }) : t('shell.app.jobFailed', { sheet: job.sheet })
          if (away) notifyMac(title, t('shell.app.jobFailedNotifyBody'), { tag: key })
          toast(
            !job.error ? title
              : count > 1 ? t('shell.app.jobsFailedWith', { count, error: job.error })
              : t('shell.app.jobFailedWith', { sheet: job.sheet, error: job.error }),
            'error', undefined, `failed-${key}`)
          return
        }
        if (job.state !== 'fertig') return
        // spoken once: by this status line, or by the toast below (not both)
        if (!job.image_id) {
          announce(t('shell.app.jobDone', { sheet: job.sheet }))
          return
        }
        const imageId = job.image_id
        if (away) {
          // no prompt and no thumbnail: they would stay in the Mac's notification history
          notifyMac(t('shell.app.jobDoneNotify', { sheet: job.sheet }), t('shell.app.jobDoneNotifyBody'), {
            tag: job.id,
            onOpen: () => showImage(imageId),
          })
        }
        // its own page is open: the image appears there, a message for each one would only cover it
        const here = parseRoute(window.location.pathname)
        const onItsPage =
          (here.mode === 'storyboard' && !!here.id && here.id === job.storyboard_id) ||
          (here.mode === 'nachtschicht' && !!here.id && here.id === job.nachtschicht_id)
        if (onItsPage || (modeRef.current === 'bild' && !settingsRef.current && !viewerOpenRef.current && tileInSight(job))) {
          announce(t('shell.app.jobDone', { sheet: job.sheet }))
          return
        }
        toast(t('shell.app.jobDone', { sheet: job.sheet }), 'neutral', { label: t('shell.app.view'), onClick: () => showImage(imageId) })
      }),
    [subscribeJobTransitions, announce, toast],
  )

  viewerOpenRef.current = !!viewerId

  // the tab title names the view: "My chat · Chat · Studio", "Favorites · Image · Studio"
  const activeChatTitle = chats.chats.find((c) => c.id === chats.activeId)?.title
  const viewTitle = settingsOpen
    ? tr('shell.word.settings')
    : modelsOpen
      ? tr('models.page.title')
    : storyboardOpen
      ? { storyboard: storyboardId }
      : nachtschichtOpen
        ? nachtschichtId
          ? tr('shell.title.nightShift')
          : tr('shell.title.planNightShift')
        : mode === 'chat'
          ? tr('shell.title.chat', { title: activeChatTitle || tr('shell.word.newChat') })
          : mode === 'video'
            ? tr('video.title')
          : viewer
            ? (viewer.list[viewer.index]?.sheet ?? tr('shell.word.image'))
            : tr('shell.title.gallery', { view: tr(`shell.view.${filter}`) })

  const [sidebarWidth, setSidebarWidth] = useState(260)
  const drawerMode = mobile || collapsed
  const behindDrawer = drawerMode && drawerOpen ? true : undefined

  return (
    <div style={drawerMode ? undefined : { gridTemplateColumns: `min(${sidebarWidth}px, 36vw) minmax(0, 1fr)` }}
      className={cx('app', !mobile && collapsed && 'is-collapsed', `app--${mode}`, drawerMode && 'app--drawer', drawerOpen && 'drawer-open')}>
      <IdleLock state={studio.status?.protection} />
      {/* first Tab stop: past the sidebar's rows straight into the input field */}
      {!settingsOpen && !modelsOpen && !storyboardOpen && !nachtschichtOpen && !behindDrawer && (
        <a
          className="skip-link"
          href={`#${mode === 'video' ? 'video-main' : INPUT_OF[mode]}`}
          onClick={(e) => {
            e.preventDefault()
            // the video page has no text field for a film from pictures, without a model and in its trash
            const to = document.getElementById(INPUT_OF[mode]) ?? document.querySelector<HTMLElement>('.video-dock:not([hidden]) button:not(:disabled)') ?? document.getElementById('video-main')
            to?.focus()
          }}
        >
          {tr('shell.app.skipToInput')}
        </a>
      )}
      <TabTitle view={viewTitle} />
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
          settingsOpen={settingsOpen || modelsOpen}
          modelsOpen={modelsOpen}
          chats={chats}
          drawer={drawerMode}
          edge={!drawerMode && <>
            <div className="sidebar-resize" role="separator" aria-orientation="vertical"
              aria-label={tr('models.library.width')} tabIndex={0} aria-valuenow={sidebarWidth} aria-valuemin={240} aria-valuemax={420}
              onPointerDown={e => e.currentTarget.setPointerCapture(e.pointerId)}
              onPointerMove={e => {
                if (e.currentTarget.hasPointerCapture(e.pointerId)) setSidebarWidth(Math.min(420, Math.max(240, e.clientX)))
              }}
              onKeyDown={e => {
                if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
                  e.preventDefault()
                  setSidebarWidth(Math.min(420, Math.max(240, sidebarWidth + (e.key === 'ArrowLeft' ? -10 : 10))))
                }
              }} />
            <button type="button" className="sidebar-collapse" aria-label={tr('look.sidebar.collapse')} title={tr('look.sidebar.collapse')}
              onClick={() => collapseSidebar(true)}><ChevronLeft width={14} height={14} strokeWidth={2} aria-hidden /></button>
          </>}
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
          onNewVideo={newVideo}
          videoId={route.mode === 'video' ? route.videoId : null}
          onOpenVideo={openVideo}
          storyboardOpen={storyboardOpen}
          storyboardId={storyboardId}
          onOpenStoryboard={openStoryboard}
          nachtschichtOpen={nachtschichtOpen}
          nachtschichtId={nachtschichtId}
          onOpenNachtschicht={openNachtschicht}
          filter={filter}
          onFilter={(f) => {
            setFilter(f)
            setDrawerOpen(false)
            // a gallery view leaves a storyboard (or the settings) for the gallery itself
            if (route.mode === 'storyboard' || route.mode === 'nachtschicht' || route.mode === 'einstellungen' || route.mode === 'models') navigate('/bild')
          }}
        />
      </div>

      <div className="main-slot" inert={behindDrawer}>
        <SettingsPage active={settingsOpen} showMenuButton={drawerMode} onOpenDrawer={openDrawer} drawerOpen={drawerOpen} />
        <ModelsPage active={modelsOpen} showMenuButton={drawerMode} onOpenDrawer={openDrawer} drawerOpen={drawerOpen}
          from={modelsFrom} onBack={() => (modelsFrom ? window.history.back() : navigate(chatPath(activeIdRef.current)))} />
        <StoryboardPage active={storyboardOpen} id={storyboardId} showMenuButton={drawerMode} onOpenDrawer={openDrawer} drawerOpen={drawerOpen} onOpen={openStoryboard} />
        <NachtschichtPage
          active={nachtschichtOpen}
          id={nachtschichtId}
          showMenuButton={drawerMode}
          onOpenDrawer={openDrawer} drawerOpen={drawerOpen}
          onOpen={openNachtschicht}
        />
        <ChatView
          chats={chats}
          active={mode === 'chat' && !settingsOpen && !modelsOpen}
          showMenuButton={drawerMode}
          onOpenDrawer={openDrawer} drawerOpen={drawerOpen}
          onUsePrompt={applyHelperPrompt}
          onImageMode={() => switchMode('bild')}
          onNewChat={newChat}
          composerFocus={composerFocus}
          incoming={incoming}
          openedFiles={openedFiles}
        />
        <ImageMode
          active={mode === 'bild' && !settingsOpen && !modelsOpen && !storyboardOpen && !nachtschichtOpen}
          filter={filter}
          stream={chats.stream}
          onOpenImage={openImage}
          showMenuButton={drawerMode}
          onOpenDrawer={openDrawer} drawerOpen={drawerOpen}
          onNewImage={newImage}
          onUsePrompt={takePrompt}
        />
        <VideoMode
          active={mode === 'video' && !settingsOpen && !modelsOpen}
          videoId={route.mode === 'video' ? route.videoId : null}
          onOpen={openVideo}
          showMenuButton={drawerMode}
          onOpenDrawer={openDrawer}
          drawerOpen={drawerOpen}
          focus={videoFocus}
          start={videoStart}
        />
      </div>

      {mobile && (
        <nav className="tabbar" aria-label={tr('shell.app.modeNav')} inert={behindDrawer}>
          <TabButton label={tr('shell.word.chat')} on={mode === 'chat'} onClick={() => switchMode('chat')}>
            <MessageSquare width={22} height={22} strokeWidth={1.75} aria-hidden />
          </TabButton>
          <TabButton label={tr('shell.word.image')} on={mode === 'bild'} onClick={() => switchMode('bild')} badge={mode !== 'bild' && activeJobs ? activeJobs : undefined}>
            <ImagePlus width={22} height={22} strokeWidth={1.75} aria-hidden />
          </TabButton>
          <TabButton label={tr('video.word')} on={mode === 'video'} onClick={() => switchMode('video')} badge={mode !== 'video' && videosWorking ? videosWorking : undefined}>
            <Clapperboard width={22} height={22} strokeWidth={1.75} aria-hidden />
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
          onDiscuss={discussImage}
        />
      )}

      {paletteOpen && (
        <CommandPalette
          onClose={() => setPaletteOpen(false)}
          mode={mode}
          chats={chats}
          onNewChat={newChat}
          onNewImage={newImage}
          onMode={(m) => switchMode(m, true)}
          onSelectChat={(id) => {
            chats.selectChat(id)
            navigate(chatPath(id))
            setDrawerOpen(false)
          }}
          onOpenImage={(img) =>
            viewerId ? navigate(imagePath(img.id), { replace: true, mark: window.history.state }) : openImage(img, undefined)
          }
          onFilter={(f) => {
            setFilter(f)
            if (route.mode !== 'bild' || route.imageId) navigate('/bild')
          }}
          onShortcuts={() => setKeysOpen(true)}
          onInsertPrompt={insertPrompt}
          onSettings={openSettingsPage}
          onStoryboard={(id) => openStoryboard(id ?? null)}
          onNightShift={(id) => openNachtschicht(id ?? null)}
          onSidebar={() => (mobile ? openDrawer() : setCollapsed(false))}
        />
      )}
      {keysOpen && <ShortcutsDialog onClose={() => setKeysOpen(false)} />}
      <BookmarksDialog onOpenChat={showChat} />
      <ChatImport onOpenChat={showChat} />
      <Onboarding
        suppressed={modelsOpen}
        onFinish={() => {
          navigate(chatPath(activeIdRef.current))
          setComposerFocus((n) => n + 1)
        }}
      />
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
  const tr = useT()
  return (
    <button type="button" className={cx('tab', on && 'is-on')} aria-current={on ? 'page' : undefined} onClick={onClick}>
      <span className="tab__icon">
        {children}
        {badge ? (
          <span className="tab__badge" aria-label={tr('shell.word.jobsActive', { count: badge })}>
            {badge}
          </span>
        ) : null}
      </span>
      <span className="tab__label">{label}</span>
    </button>
  )
}

/** Is the job's tile (now its image) on screen in the feed? */
function tileInSight(job: Job): boolean {
  if (document.visibilityState !== 'visible') return false
  const el = document.querySelector<HTMLElement>(`li[data-key="${CSS.escape(job.id)}"]`)
  if (!el) return false
  const r = el.getBoundingClientRect()
  const scroller = el.closest('.feed-scroll')
  const { top, bottom } = scroller ? clearView(scroller) : { top: 0, bottom: window.innerHeight }
  return r.bottom > top + 24 && r.top < bottom - 24
}

/**
 * The tab title carries the progress ("62 % · B-0004 · Studio", "+2" for the queue), so
 * another tab shows how far the image is. A result that arrived while the tab was in the
 * background stays in the title ("Fertig: B-0004") until Studio is looked at again.
 */
function TabTitle({ view }: { view: string | { storyboard: string | null } }) {
  const { jobs, subscribeJobTransitions } = useStudio()
  const tr = useT()
  // a storyboard's title comes from the list the sidebar loads as well
  const sbId = typeof view === 'string' ? null : view.storyboard
  const { list: storyboards } = useStoryboards(typeof view !== 'string')
  const viewText =
    typeof view === 'string'
      ? view
      : sbId
        ? tr('shell.title.storyboardNamed', { title: storyboards?.find((b) => b.id === sbId)?.titel || tr('shell.title.storyboard') })
        : tr('shell.title.storyboard')
  const work = useWorkspacePlace()
  const [prefs] = useNotifyPrefs()
  const active = jobs.filter((t) => isActive(t.job))
  const running = active.find((t) => t.job.state !== 'wartet') ?? null
  const waiting = active.filter((t) => t.job.state === 'wartet').sort((a, b) => queueCompare(a.job, b.job)).length
  const now = useNow(!!running, 1000)
  const [doneWhileAway, setDoneWhileAway] = useState<string | null>(null)

  useEffect(
    () =>
      subscribeJobTransitions(({ job }) => {
        if (job.state === 'fertig' && document.visibilityState !== 'visible') setDoneWhileAway(job.sheet)
      }),
    [subscribeJobTransitions],
  )
  useEffect(() => {
    const back = () => {
      if (document.visibilityState === 'visible') setDoneWhileAway(null)
    }
    document.addEventListener('visibilitychange', back)
    window.addEventListener('focus', back)
    return () => {
      document.removeEventListener('visibilitychange', back)
      window.removeEventListener('focus', back)
    }
  }, [])

  // the same progress on the Dock icon of the Mac app
  const dock = running ? jobProgress(running.job, running.at, now) : null
  const onDock = dock ? (dock.kind === 'loading-model' ? 0 : dock.progress) : null
  useEffect(() => dockProgress(onDock), [onDock])

  // the job progress stays in front, then the view, then "Studio"
  const workspace = tr('models.workspace.title')
  const base = `${!work ? viewText : work === 'overview' ? workspace : `${tr(`work.tool.${work}.name`)} · ${workspace}`} · Cloudfree Studio`
  let title = base
  if (!prefs.titel) {
    title = active.length > 0 ? `(${active.length}) ${base}` : base
  } else if (running) {
    const p = jobProgress(running.job, running.at, now)
    const head =
      running.job.state === 'laedt_modell' || p.kind === 'loading-model'
        ? tr('shell.title.loading')
        : tr('common.unit.percent', { n: Math.round(Math.min(1, p.progress) * 100) })
    title = `${head} · ${running.job.sheet}${waiting ? ` (+${waiting})` : ''} · ${base}`
  } else if (doneWhileAway) {
    title = `${tr('shell.title.doneAway', { sheet: doneWhileAway })} · ${base}`
  } else if (waiting) {
    title = `(${waiting}) ${base}`
  }
  useEffect(() => {
    document.title = title
  }, [title])
  return null
}
