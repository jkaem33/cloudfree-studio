import { openEvents } from '../api/events'
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { api, ApiError, OfflineError, type BulkAction, type ImageQuery } from '../api/client'
import { chunkText, detailText, postStream } from '../api/sse'
import { createTextBatcher } from './chatStream'
import type { GalleryCounts, Job, JobState, LaterMode, LlmStatus, NewJob, Settings, SettingsPatch, Status, StudioImage, TrashItem } from '../api/types'
import { matchesView, sizeByKey, type GalleryFilter } from '../lib/format'
import { inChunks } from '../lib/palette'
import { shelfIn } from '../lib/shelfAddress'
import { PROJEKT_EVENT, storeProjekt, storedProjekt } from '../lib/project'
import { t } from '../i18n'
import { setCopyOff } from '../components/ui'
import { VIDEO_EVENT } from './videos'

export type Connection = 'checking' | 'online' | 'offline'

export interface TrackedJob {
  job: Job
  /** Date.now() when this version of the job arrived; anchors the progress estimate. */
  at: number
  /** Shown before the server answered (Generate is optimistic). */
  optimistic?: boolean
}

export interface Draft {
  prompt: string
  /** No effect at CFG 1 (LABOR.md a): never sent; kept so older saved drafts still parse. */
  negative: string
  width: number
  height: number
  seed: string
  /** Variants ×4: four jobs with seeds s…s+3, shown as a group. */
  variants: 1 | 4
  /** Own photo for this prompt: starting picture with a strength, or a reference. */
  vorlage: DraftVorlage | null
  /** The format from before the photo gave the picture its shape: it comes back when the photo is gone, unless another one was picked. */
  sizeBefore: { width: number; height: number } | null
}

export interface DraftVorlage {
  id: string
  name: string
  url: string
  width: number
  height: number
  rolle: 'ausgang' | 'referenz'
  staerke: number
}

export type HelperTarget = 'draft' | 'chat'

export interface HelperState {
  /** Where the prompt goes: the image composer (draft) or a card in the chat. */
  target: HelperTarget
  running: boolean
  phase: 'idle' | 'waiting' | 'loading' | 'writing'
  note: string | null
  error: string | null
  /** Date.now() when the model started loading (phase 'loading'). */
  loadingAt?: number
  /** Waiting behind an image job: the server's estimate in seconds, and when it arrived. */
  waitSeconds?: number | null
  waitAt?: number
  /** The idea before the last finished helper run, offered as undo until the prompt changes. */
  previous?: string | null
  /** Chat target: the idea that was sent and the prompt Qwen wrote (streams while running). */
  idea?: string | null
  result?: string | null
  /**
   * Set when the small helper model writes ("Qwen3.5 4B"), not Qwen3.6; parallel = it runs
   * next to an image job or an answer ("klein darf parallel", both a bit slower).
   */
  helperModel?: string | null
  parallel?: boolean
}

/** The owner closed the "Render on battery?" question without starting anything. */
export class RenderDeclined extends Error {
  constructor() {
    super(t('shell.error.renderDeclined'))
  }
}

/** Answer to "Render on battery?": start now, collect for later (on power), or nothing. */
export type AkkuChoice = 'jetzt' | 'spaeter' | null

/** A pending "Render on battery?" question; the dialog calls `answer`. */
export interface AkkuAsk {
  percent: number | null
  /** Battery pause is active (below 20 %): nothing starts now, whatever the answer. */
  paused: boolean
  answer: (choice: AkkuChoice) => void
}

/** A job left an active state (fertig = done, fehler = failed). Shell turns this into a notice. */
export interface JobTransition {
  job: Job
  from: JobState
}

interface GalleryState {
  images: StudioImage[]
  nextCursor: string | null
  /** Matches of the current view (filter and search), over the whole gallery. */
  total: number | null
  loading: boolean
  loaded: boolean
  error: string | null
  /** Counts per sidebar view (server-side). */
  counts: GalleryCounts | null
}

/** Which images the gallery shows: a sidebar view plus a search (both filtered on the server). */
export interface GalleryView {
  filter: GalleryFilter
  q: string
  /** Only images with at least this many stars; 0: all. */
  sterne: number
  /** Active project: the gallery shows only its images, new jobs belong to it (null = all). */
  projekt: string | null
}

interface TrashState {
  items: TrashItem[]
  loaded: boolean
  loading: boolean
  error: string | null
}

interface StudioValue {
  connection: Connection
  status: Status | null
  jobs: TrackedJob[]
  gallery: GalleryState
  imageById: Map<string, StudioImage>
  draft: Draft
  setDraft: (patch: Partial<Draft>) => void
  helper: HelperState
  /**
   * The chat's prompt card: the live helper state while a chat run is current, or a finished
   * chat card kept aside while the Image composer uses the helper (null = no card).
   */
  chatHelper: HelperState | null
  /** False: nothing came of it (failed, cancelled, replaced by another run). */
  runPromptHelper: (idea: string, target?: HelperTarget) => Promise<boolean>
  cancelPromptHelper: () => void
  /** Chat target: drop the finished prompt card. */
  dismissHelperResult: () => void
  /** Starts the composer's job(s); resolves with the first (variants: all four are queued). */
  submitDraft: (native?: NewJob['native']) => Promise<Job>
  createJob: (job: NewJob) => Promise<Job>
  /** Resolves with the job state the server reports (do not assume 'abgebrochen'). */
  cancelJob: (id: string) => Promise<Job | null>
  /** Cancel waiting jobs; resolves to the ids that were still waiting. */
  cancelJobs: (ids: string[]) => Promise<string[]>
  /** Undo of a cancel: the jobs go back to their places in the queue. */
  restoreJobs: (ids: string[]) => Promise<void>
  /** Moves the image to the image trash (media/trash, legacy medien/papierkorb; no confirm; the caller offers "Undo"). */
  deleteImage: (id: string) => Promise<void>
  /** Back from the trash (trash entry id or the old image id). */
  restoreImage: (id: string) => Promise<StudioImage>
  toggleFavorite: (img: StudioImage) => Promise<StudioImage>
  /** Multi-select: trash, favourite on/off or undo a trash for several images in one request. */
  bulkImages: (ids: string[], aktion: BulkAction) => Promise<{ ok: string[]; images: StudioImage[] }>
  /** These went into a project (null: out of any). The live events say so too, but of many some can get lost. */
  movedImages: (ids: string[], projekt: string | null) => void
  setStars: (img: StudioImage, sterne: number) => Promise<StudioImage>
  upscaleImage: (img: StudioImage, faktor: 2 | 4) => Promise<Job>
  /** "Change …": instruction on the picture; with a painted mask only there. */
  editImage: (img: StudioImage, anweisung: string, mask?: Blob | 'outpaint' | null) => Promise<Job>
  /** Four images with seeds s+1…s+4 from an image's prompt and size. */
  /** Four more like it. `photoKept`: false when they start from the picture because its photo is gone. */
  variantsFromImage: (img: StudioImage) => Promise<{ jobs: Job[]; photoKept: boolean }>
  /** "Erneut" for a failed job, with its kind (edit, retouch, upscale). */
  retryJob: (job: Job) => Promise<Job>
  view: GalleryView
  setView: (patch: Partial<GalleryView>) => void
  trash: TrashState
  reloadTrash: () => Promise<void>
  loadMoreImages: (count?: number) => Promise<void>
  reloadImages: () => Promise<void>
  ensureImage: (id: string) => void
  /** Image ids that no longer exist (deleted or 404). */
  missingImages: ReadonlySet<string>
  /** Put the idea from before the last prompt-helper run back. */
  restorePreviousPrompt: () => void
  subscribeJobTransitions: (fn: (t: JobTransition) => void) => () => void
  retryConnection: () => void
  /** Unload Qwen now. Rejects with ApiError 409 while Qwen is busy. */
  unloadLlm: () => Promise<LlmStatus>
  /** Focus request counter for the image prompt (sidebar "Images", "Use prompt"). */
  promptFocus: number
  requestPromptFocus: () => void
  /** Open "Render on battery?" question (null when none). */
  akkuAsk: AkkuAsk | null
  /** "Render later" on or off for a waiting job. */
  setJobLater: (id: string, spaeter: LaterMode | null) => Promise<Job>
  /** Waiting jobs in this order (drag in the queue); shown at once, undone when the server refuses. */
  reorderJobs: (ids: string[]) => Promise<void>
  /** "Next": to the front of the queue. */
  moveJobNext: (id: string) => Promise<Job>
  /** Pause or resume the queue by hand (a running job finishes). */
  setQueuePaused: (paused: boolean) => Promise<void>
  /** The settings page (null until loaded). */
  settings: Settings | null
  reloadSettings: () => Promise<Settings | null>
  patchSettings: (patch: SettingsPatch) => Promise<Settings>
  /** Width and height of the default format from the settings (Quer until loaded). */
  defaultSize: { width: number; height: number }
}

/** Server events about the night shift ({ id, phase, … }), re-sent as a window event. */
export const NACHTSCHICHT_EVENT = 'studio:nachtschicht'

/** Server events about chats (e.g. a new AI title: { id, title }), re-sent as a window event for useChats. */
export const CHAT_EVENT = 'studio:chat'
/** A model download or check moved on (SSE "models": {id, state, install, verified, job}). */
export const MODELS_EVENT = 'studio:models'
/** Text recognition is at another page of a scan (SSE "recognition": {id, page, pages}). */
export const RECOGNITION_EVENT = 'studio:recognition'

const StudioContext = createContext<StudioValue | null>(null)

export function useStudio(): StudioValue {
  const v = useContext(StudioContext)
  if (!v) throw new Error('useStudio outside provider')
  return v
}

/** Only the status, for a part that also works alone: null outside the provider and before the first answer. */
export const useStatus = () => useContext(StudioContext)?.status ?? null

function errorText(err: unknown): string {
  if (err instanceof ApiError || err instanceof OfflineError) return err.message
  // The browser words these itself, in English and for developers
  const name = err instanceof Error || err instanceof DOMException ? err.name : ''
  if (name === 'QuotaExceededError') return t('shell.error.storageFull')
  if (name === 'SyntaxError') return t('shell.error.badAnswer')
  if (err instanceof Error && err.message && !(err instanceof DOMException) && !(err instanceof TypeError)) return err.message
  return t('shell.error.generic')
}

export { errorText }

function isActiveState(state: JobState) {
  return state === 'wartet' || state === 'laedt_modell' || state === 'druckt'
}

// v2: a clean start after the switch to separate Chat and Image modes (no leftover test prompts)
const DRAFT_KEY = 'studio.draft.v2'

function loadDraft(): Draft {
  const fallback: Draft = {
    prompt: '',
    negative: '',
    width: 1216,
    height: 896,
    seed: '',
    variants: 1,
    vorlage: null,
    sizeBefore: null,
  }
  try {
    const raw = localStorage.getItem(DRAFT_KEY)
    if (!raw) return fallback
    // `preset` is the quality an earlier version stored: there is only one way to render now
    const { preset: _quality, ...d } = JSON.parse(raw)
    const side = (value: unknown, otherwise: number) => (Number.isFinite(value) && Number(value) > 0 ? Number(value) : otherwise)
    return {
      ...fallback,
      ...d,
      // It can come from a restored backup, and the image page draws it at every start
      prompt: typeof d.prompt === 'string' ? d.prompt : '',
      width: side(d.width, fallback.width),
      height: side(d.height, fallback.height),
      negative: '',
      // Earlier builds could store 'undefined' here, and nothing could be generated any more
      seed: typeof d.seed === 'string' && /^\d+$/.test(d.seed) ? d.seed : '',
      variants: d.variants === 4 ? 4 : 1,
      // an uploaded photo is pruned on the server after a day: never restore it from storage
      vorlage: null,
      sizeBefore: null,
    }
  } catch {
    return fallback
  }
}

/** Server query for a view. */
function viewQuery(v: GalleryView): ImageQuery {
  const q: ImageQuery = { q: v.q }
  if (v.filter === 'favoriten') q.favorit = true
  if (v.sterne) q.sterne = v.sterne
  if (v.projekt) q.projekt = v.projekt
  return q
}

const PAGE = 40

/** Insert keeping the gallery's order (newest id first). */
function insertSorted(list: StudioImage[], img: StudioImage): StudioImage[] {
  const i = list.findIndex((x) => x.id < img.id)
  return i < 0 ? [...list, img] : [...list.slice(0, i), img, ...list.slice(i)]
}

export function StudioProvider({ enabled, children }: { enabled: boolean; children: ReactNode }) {
  const [connection, setConnection] = useState<Connection>('checking')
  const [status, setStatus] = useState<Status | null>(null)
  const [jobMap, setJobMap] = useState<Record<string, TrackedJob>>({})
  const [gallery, setGallery] = useState<GalleryState>({
    images: [],
    nextCursor: null,
    total: null,
    loading: false,
    loaded: false,
    error: null,
    counts: null,
  })
  const [view, setViewState] = useState<GalleryView>(() => ({ filter: shelfIn('/bild'), q: '', sterne: 0, projekt: storedProjekt() }))
  const viewRef = useRef(view)
  viewRef.current = view
  /** Every reload gets a number; an answer for an older view is dropped. */
  const gallerySeq = useRef(0)
  const [trash, setTrash] = useState<TrashState>({ items: [], loaded: false, loading: false, error: null })
  /** Images opened by id that the current view does not list (an edit's source, a picture of another view). */
  const [extraImages, setExtraImages] = useState<Record<string, StudioImage>>({})
  const extraRef = useRef(extraImages)
  extraRef.current = extraImages
  /** Each picture as its last change left it, for the counts. */
  const lastChange = useRef(new Map<string, StudioImage>())
  const [draft, setDraftState] = useState<Draft>(loadDraft)
  /** No saved draft yet (first start): the default format from the settings applies once it loads. */
  const freshDraft = useRef(typeof localStorage !== 'undefined' && !localStorage.getItem(DRAFT_KEY))
  const [settings, setSettings] = useState<Settings | null>(null)
  const [helper, setHelper] = useState<HelperState>({
    target: 'draft',
    running: false,
    phase: 'idle',
    note: null,
    error: null,
    previous: null,
  })
  const helperRef = useRef(helper)
  useEffect(() => {
    helperRef.current = helper
  }, [helper])
  // a finished chat card survives a later "Improve with Qwen" run in the Image composer
  const [parkedCard, setParkedCard] = useState<Pick<HelperState, 'idea' | 'result' | 'error'> | null>(null)
  const [missingImages, setMissingImages] = useState<ReadonlySet<string>>(() => new Set())
  const jobMapRef = useRef<Record<string, TrackedJob>>({})
  const jobListeners = useRef(new Set<(t: JobTransition) => void>())
  const jobsLoading = useRef<Promise<void> | null>(null)
  const everOpened = useRef(false)
  const [promptFocus, setPromptFocus] = useState(0)
  const [retryTick, setRetryTick] = useState(0)
  const helperAbort = useRef<AbortController | null>(null)
  const pendingImages = useRef(new Set<string>())
  const esOpen = useRef(false)
  const draftRef = useRef(draft)
  draftRef.current = draft
  const optimisticSeq = useRef(0)
  const galleryRef = useRef(gallery)
  galleryRef.current = gallery

  const writeDraft = useCallback((patch: Partial<Draft>) => {
    setDraftState((d) => {
      const next = { ...d, ...patch }
      const { sizeBefore, ...stored } = next
      try {
        // the photo does not come back from there: what is kept is the format from before it
        localStorage.setItem(DRAFT_KEY, JSON.stringify({ ...stored, ...sizeBefore }))
      } catch {
        /* storage full or blocked */
      }
      return next
    })
  }, [])

  /** Public setter. The own text from before the helper stays on offer until the field is emptied or the picture is ordered. */
  const setDraft = useCallback(
    (patch: Partial<Draft>) => {
      // a format that somebody picks stays, with or without the photo
      writeDraft(patch.width ? { sizeBefore: null, ...patch } : patch)
      if (patch.prompt !== undefined && !patch.prompt.trim()) setHelper((h) => (h.previous ? { ...h, previous: null } : h))
    },
    [writeDraft],
  )

  const commitJobs = useCallback((next: Record<string, TrackedJob>) => {
    const prev = jobMapRef.current
    jobMapRef.current = next
    setJobMap(next)
    // tell listeners about jobs that just finished or failed
    for (const id of Object.keys(next)) {
      const before = prev[id]?.job
      const after = next[id].job
      if (before && before.state !== after.state && isActiveState(before.state) && (after.state === 'fertig' || after.state === 'fehler')) {
        for (const fn of jobListeners.current) fn({ job: after, from: before.state })
      }
    }
  }, [])

  const upsertJob = useCallback(
    (job: Job, requestedAt?: number) => {
      if (!job || !job.id) return
      const cur = jobMapRef.current[job.id]
      // an older response (status poll, a picture that failed right after it was ordered) must not overwrite a newer live event
      if (requestedAt !== undefined && cur && cur.at > requestedAt) return
      commitJobs({ ...jobMapRef.current, [job.id]: { job, at: Date.now() } })
    },
    [commitJobs],
  )

  /** A new (or restored) image: into the list when it fits the view, counts up either way. */
  const addImage = useCallback((img: StudioImage, opts: { count?: boolean } = {}) => {
    if (!img || !img.id) return
    const v = viewRef.current
    setGallery((g) => {
      const known = g.images.some((i) => i.id === img.id)
      let images = g.images
      let total = g.total
      if (!known && matchesView(img, v.filter, v.q, v.projekt, v.sterne)) {
        images = insertSorted(images, img)
        if (total != null) total += 1
      }
      const counts =
        g.counts && opts.count !== false && !known && (!v.projekt || img.projekt_id === v.projekt)
          ? {
              ...g.counts,
              alle: g.counts.alle + 1,
              favoriten: g.counts.favoriten + (img.favorit ? 1 : 0),
              sterne: (g.counts.sterne ?? 0) + (img.sterne ? 1 : 0),
            }
          : g.counts
      return images === g.images && counts === g.counts ? g : { ...g, images, total, counts }
    })
  }, [])

  /** Favourite, stars or project changed (here or on another tab): update the list and the counts. */
  const changeImage = useCallback((img: StudioImage) => {
    if (!img || !img.id) return
    // a picture outside the list: what it was before says whether the counts move. Every change
    // comes twice (the answer and the event), so the last one seen goes first.
    const before = lastChange.current.get(img.id) ?? extraRef.current[img.id] ?? galleryRef.current.images.find((i) => i.id === img.id)
    lastChange.current.set(img.id, img)
    setExtraImages((x) => (x[img.id] ? { ...x, [img.id]: { ...x[img.id], ...img } } : x))
    const v = viewRef.current
    setGallery((g) => {
      const old = g.images.find((i) => i.id === img.id)
      const fits = matchesView(img, v.filter, v.q, v.projekt, v.sterne)
      let images = g.images
      let total = g.total
      if (old && fits) images = images.map((i) => (i.id === img.id ? { ...i, ...img } : i))
      else if (old && !fits) {
        images = images.filter((i) => i.id !== img.id)
        if (total != null) total = Math.max(0, total - 1)
      } else if (!old && fits && (v.filter === 'favoriten' || v.sterne)) {
        images = insertSorted(images, img)
        if (total != null) total += 1
      }
      const was = old ?? before
      // in a project only its own pictures count
      const counted = (i: StudioImage, yes: unknown) => Number(!!yes && (!v.projekt || i.projekt_id === v.projekt))
      const counts = g.counts && was
        ? {
            ...g.counts,
            alle: Math.max(0, g.counts.alle + counted(img, true) - counted(was, true)),
            favoriten: Math.max(0, g.counts.favoriten + counted(img, img.favorit) - counted(was, was.favorit)),
            sterne: Math.max(0, (g.counts.sterne ?? 0) + counted(img, img.sterne) - counted(was, was.sterne)),
          }
        : g.counts
      return { ...g, images, total, counts }
    })
    // never seen on this page (changed in another window): only the server knows the new counts
    if (!before)
      void api
        .images(null, 1, viewQuery(v))
        .then(({ counts }) => counts && setGallery((g) => ({ ...g, counts })))
        .catch(() => undefined)
  }, [])

  /** An image went to the trash: out of the list, counts follow. */
  const dropImage = useCallback((id: string) => {
    setGallery((g) => {
      const old = g.images.find((i) => i.id === id)
      const counts =
        g.counts && old
          ? {
              ...g.counts,
              alle: Math.max(0, g.counts.alle - 1),
              favoriten: Math.max(0, g.counts.favoriten - (old.favorit ? 1 : 0)),
              sterne: Math.max(0, (g.counts.sterne ?? 0) - (old.sterne ? 1 : 0)),
              papierkorb: g.counts.papierkorb + 1,
            }
          : g.counts
      if (!old) return counts === g.counts ? g : { ...g, counts }
      return {
        ...g,
        images: g.images.filter((i) => i.id !== id),
        total: g.total != null ? Math.max(0, g.total - 1) : g.total,
        counts,
      }
    })
  }, [])

  const markMissing = useCallback((id: string) => {
    setMissingImages((m) => {
      if (m.has(id)) return m
      const next = new Set(m)
      next.add(id)
      return next
    })
  }, [])

  const loadJobs = useCallback(() => {
    // one request at a time; callers during a running request share it
    if (jobsLoading.current) return jobsLoading.current
    const requestedAt = Date.now()
    const run = (async () => {
      try {
        const list = await api.jobs()
        const now = Date.now()
        const cur = jobMapRef.current
        const next: Record<string, TrackedJob> = {}
        for (const j of list) {
          const known = cur[j.id]
          next[j.id] = known && known.at > requestedAt ? known : { job: j, at: now }
        }
        // jobs that arrived by event while the request was underway
        for (const [id, t] of Object.entries(cur)) if (!next[id] && (t.at > requestedAt || t.optimistic)) next[id] = t
        commitJobs(next)
      } catch {
        /* shown through connection state */
      } finally {
        jobsLoading.current = null
      }
    })()
    jobsLoading.current = run
    return run
  }, [commitJobs])

  /** A local job still looks active, but the server runs something else (or nothing): refetch. */
  const reconcileRunning = useCallback(
    (running: Job | null | undefined) => {
      const stale = Object.values(jobMapRef.current).some(
        (t) => (t.job.state === 'druckt' || t.job.state === 'laedt_modell') && t.job.id !== running?.id,
      )
      if (stale) loadJobs()
    },
    [loadJobs],
  )

  // --- status polling (heartbeat + offline detection) ---
  const pollStatus = useCallback(async () => {
    const requestedAt = Date.now()
    try {
      const s = await api.status()
      setStatus(s)
      if (s.queue?.running) upsertJob(s.queue.running, requestedAt)
      reconcileRunning(s.queue?.running)
      setConnection('online')
      return true
    } catch (err) {
      if (err instanceof OfflineError) setConnection('offline')
      else if (err instanceof ApiError) setConnection('online')
      return false
    }
  }, [upsertJob, reconcileRunning])

  const reloadImages = useCallback(async () => {
    const seq = ++gallerySeq.current
    const v = viewRef.current
    setGallery((g) => ({ ...g, loading: true, error: null }))
    try {
      const page = await api.images(null, PAGE, viewQuery(v))
      if (seq !== gallerySeq.current) return
      setGallery({
        images: page.images,
        nextCursor: page.next_cursor,
        total: page.total ?? null,
        loading: false,
        loaded: true,
        error: null,
        counts: page.counts ?? null,
      })
    } catch (err) {
      if (seq !== gallerySeq.current) return
      setGallery((g) => ({ ...g, loading: false, loaded: g.loaded, error: errorText(err) }))
    }
  }, [])

  const loadMoreImages = useCallback(async (count = PAGE) => {
    const cursor = galleryRef.current.nextCursor
    if (!cursor || galleryRef.current.loading) return
    const seq = gallerySeq.current
    galleryRef.current = { ...galleryRef.current, loading: true }
    setGallery((g) => ({ ...g, loading: true, error: null }))
    try {
      const page = await api.images(cursor, count, viewQuery(viewRef.current))
      if (seq !== gallerySeq.current) return
      setGallery((g) => {
        const seen = new Set(g.images.map((i) => i.id))
        return {
          ...g,
          images: [...g.images, ...page.images.filter((i) => !seen.has(i.id))],
          nextCursor: page.next_cursor,
          total: page.total ?? g.total,
          counts: page.counts ?? g.counts,
          loading: false,
        }
      })
    } catch (err) {
      if (seq !== gallerySeq.current) return
      setGallery((g) => ({ ...g, loading: false, error: errorText(err) }))
    }
  }, [])

  const reloadTrash = useCallback(async () => {
    setTrash((t) => ({ ...t, loading: true, error: null }))
    try {
      const items = await api.trash()
      setTrash({ items, loaded: true, loading: false, error: null })
      setGallery((g) => (g.counts && g.counts.papierkorb !== items.length ? { ...g, counts: { ...g.counts, papierkorb: items.length } } : g))
    } catch (err) {
      setTrash((t) => ({ ...t, loading: false, error: errorText(err) }))
    }
  }, [])

  const setView = useCallback(
    (patch: Partial<GalleryView>) => {
      const next = { ...viewRef.current, ...patch }
      const now = viewRef.current
      if (next.filter === now.filter && next.q === now.q && next.sterne === now.sterne && next.projekt === now.projekt) return
      if (next.projekt !== now.projekt) storeProjekt(next.projekt)
      viewRef.current = next
      setViewState(next)
      // the old list never shows under the new view: start empty and load
      gallerySeq.current++
      setGallery((g) => ({ ...g, images: [], nextCursor: null, total: null, loaded: false, error: null }))
      if (next.filter === 'papierkorb') void reloadTrash()
      else void reloadImages()
    },
    [reloadImages, reloadTrash],
  )

  /** Merge the newest page into what is loaded (after a gap in the live events), keeping older pages. */
  const resyncImages = useCallback(async () => {
    if (viewRef.current.filter === 'papierkorb') return reloadTrash()
    if (!galleryRef.current.loaded) return reloadImages()
    const seq = gallerySeq.current
    try {
      const page = await api.images(null, PAGE, viewQuery(viewRef.current))
      if (seq !== gallerySeq.current) return
      setGallery((g) => {
        if (!page.next_cursor) {
          return { ...g, images: page.images, nextCursor: null, total: page.total ?? g.total, counts: page.counts ?? g.counts, error: null }
        }
        const oldest = page.images[page.images.length - 1]?.id ?? ''
        const older = g.images.filter((i) => i.id < oldest)
        const loadedBeyond = older.length > 0
        return {
          ...g,
          images: [...page.images, ...older],
          nextCursor: loadedBeyond ? g.nextCursor : page.next_cursor,
          total: page.total ?? g.total,
          counts: page.counts ?? g.counts,
          error: null,
        }
      })
    } catch {
      /* the next reconnect tries again */
    }
  }, [reloadImages, reloadTrash])

  // initial load + reload after reconnect
  useEffect(() => {
    if (!enabled) return
    let cancelled = false
    let timer: number | undefined
    const tick = async () => {
      const ok = await pollStatus()
      if (cancelled) return
      const delay = !ok ? 4000 : esOpen.current ? 30000 : 5000
      timer = window.setTimeout(tick, delay)
    }
    tick()
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [enabled, pollStatus, retryTick])

  useEffect(() => {
    if (!enabled || connection !== 'online') return
    loadJobs()
    if (viewRef.current.filter === 'papierkorb') reloadTrash()
    else reloadImages()
  }, [enabled, connection, loadJobs, reloadImages, reloadTrash])

  // --- live events ---
  useEffect(() => {
    if (!enabled || connection !== 'online' || typeof EventSource === 'undefined') return
    const es = openEvents()
    everOpened.current = false
    const parse = (e: { data: string }) => {
      try {
        return JSON.parse(e.data)
      } catch {
        return null
      }
    }
    es.onopen = () => {
      esOpen.current = true
      // EventSource reconnects on its own (iPhone locked, Mac asleep, Wi-Fi change);
      // events from the gap are lost, so fetch the current state again.
      if (everOpened.current) {
        loadJobs()
        resyncImages()
      }
      window.dispatchEvent(new CustomEvent(CHAT_EVENT, { detail: { missed: true } }))
      window.dispatchEvent(new CustomEvent(VIDEO_EVENT))
      everOpened.current = true
    }
    es.onerror = () => {
      if (!esOpen.current) return
      esOpen.current = false
      // ask for the status now: the next time can be half a minute away, and until then everything would seem fine
      setRetryTick((n) => n + 1)
    }
    es.addEventListener('status', (e) => {
      const s = parse(e)
      if (s && s.llm) {
        setStatus(s)
        if (s.queue?.running) upsertJob(s.queue.running)
        reconcileRunning(s.queue?.running)
      }
    })
    es.addEventListener('gallery', (e) => {
      // e.g. the trash deadline removed old images: only the counts change
      const d = parse(e)
      if (d && d.counts) setGallery((g) => ({ ...g, counts: d.counts as GalleryCounts }))
    })
    es.addEventListener('job', (e) => {
      const j = parse(e)
      if (j) upsertJob(j.job ?? j)
    })
    es.addEventListener('projekt', (e) => {
      // a project changed, or chats/images moved into one: the project list reloads
      const d = parse(e)
      window.dispatchEvent(new CustomEvent(PROJEKT_EVENT, { detail: d }))
    })
    es.addEventListener('nachtschicht', (e) => {
      // the night shift moved on (rated, best images picked, done): sidebar and page reload
      const d = parse(e)
      window.dispatchEvent(new CustomEvent(NACHTSCHICHT_EVENT, { detail: d }))
    })
    es.addEventListener('storyboard', (e) => {
      // Qwen finished (or stopped) planning a storyboard: lists and the open page reload
      const d = parse(e)
      window.dispatchEvent(new CustomEvent('studio:storyboard', { detail: d }))
    })
    es.addEventListener('models', (e) => {
      // model manager progress: the Models page and the onboarding listen
      const d = parse(e)
      if (d) window.dispatchEvent(new CustomEvent(MODELS_EVENT, { detail: d }))
    })
    es.addEventListener('recognition', (e) => {
      const d = parse(e)
      if (d) window.dispatchEvent(new CustomEvent(RECOGNITION_EVENT, { detail: d }))
    })
    es.addEventListener('video', (e) => {
      window.dispatchEvent(new CustomEvent(VIDEO_EVENT, { detail: parse(e) }))
    })
    es.addEventListener('schedule', (e) => {
      window.dispatchEvent(new CustomEvent('studio:schedule', { detail: parse(e) }))
    })
    es.addEventListener('agent', (e) => {
      window.dispatchEvent(new CustomEvent('studio:agent-run', { detail: parse(e) }))
    })
    es.addEventListener('chat', (e) => {
      const d = parse(e)
      if (d) window.dispatchEvent(new CustomEvent(CHAT_EVENT, { detail: d }))
    })
    es.addEventListener('image', (e) => {
      const i = parse(e)
      if (!i) return
      const img: StudioImage = i.image ?? i
      setMissingImages((m) => {
        if (!m.has(img.id)) return m
        const next = new Set(m)
        next.delete(img.id)
        return next
      })
      addImage(img)
      // restored elsewhere: the trash list follows
      if (viewRef.current.filter === 'papierkorb') void reloadTrash()
    })
    es.addEventListener('image_changed', (e) => {
      const i = parse(e)
      if (i) changeImage(i)
    })
    es.addEventListener('image_deleted', (e) => {
      const d = parse(e)
      const id = d?.id
      if (typeof id !== 'string') return
      markMissing(id)
      dropImage(id)
      if (viewRef.current.filter === 'papierkorb') void reloadTrash()
    })
    return () => {
      esOpen.current = false
      es.close()
    }
  }, [enabled, connection, upsertJob, addImage, changeImage, dropImage, loadJobs, resyncImages, reconcileRunning, markMissing, reloadTrash])

  // back in front (iPad cover opened, iPhone unlocked): catch up right away
  useEffect(() => {
    if (!enabled) return
    const onVisible = () => {
      if (document.visibilityState !== 'visible') return
      pollStatus()
      loadJobs()
      resyncImages()
    }
    document.addEventListener('visibilitychange', onVisible)
    return () => document.removeEventListener('visibilitychange', onVisible)
  }, [enabled, pollStatus, loadJobs, resyncImages])

  const imageById = useMemo(() => {
    const m = new Map<string, StudioImage>()
    for (const i of Object.values(extraImages)) m.set(i.id, i)
    for (const i of gallery.images) m.set(i.id, i)
    return m
  }, [gallery.images, extraImages])

  const ensureImage = useCallback(
    (id: string) => {
      if (galleryRef.current.images.some((i) => i.id === id) || extraRef.current[id] || pendingImages.current.has(id)) return
      pendingImages.current.add(id)
      api
        .image(id)
        // shown on its own in the viewer; the list keeps the view's filter and stacking
        .then((img) => setExtraImages((x) => ({ ...x, [img.id]: img })))
        .catch((err) => {
          if (err instanceof ApiError && err.status === 404) markMissing(id)
        })
        .finally(() => pendingImages.current.delete(id))
    },
    [markMissing],
  )

  const jobs = useMemo(
    () =>
      Object.values(jobMap).sort((a, b) => {
        // waiting jobs in queue order (drag, "Next"); everything else by age
        if (a.job.state === 'wartet' && b.job.state === 'wartet') {
          const d = (a.job.order ?? Number.POSITIVE_INFINITY) - (b.job.order ?? Number.POSITIVE_INFINITY)
          if (d !== 0 && !Number.isNaN(d)) return d
        }
        return a.job.created_at < b.job.created_at ? -1 : 1
      }),
    [jobMap],
  )

  // --- "Render on battery?" ---
  const [akkuAsk, setAkkuAsk] = useState<AkkuAsk | null>(null)
  const statusRef = useRef<Status | null>(null)
  statusRef.current = status
  useEffect(() => setCopyOff(status?.protection?.mode === 'enterprise'), [status?.protection?.mode])
  /**
   * Before a library model renders on battery (it can take minutes): ask once (start now, later on
   * power, or not at all). Resolves with the extra job fields; rejects with RenderDeclined when the owner backs out.
   */
  const guardBattery = useCallback(async (): Promise<{ spaeter?: LaterMode }> => {
    const betrieb = statusRef.current?.betrieb
    const power = betrieb?.power
    if (!power || power.source !== 'akku') return {}
    const choice = await new Promise<AkkuChoice>((resolve) => {
      setAkkuAsk({
        percent: power.percent,
        paused: betrieb?.pause_kind === 'akku',
        answer: (c) => {
          setAkkuAsk(null)
          resolve(c)
        },
      })
    })
    if (choice === null) throw new RenderDeclined()
    return choice === 'spaeter' ? { spaeter: 'netzteil' } : {}
  }, [])

  // --- actions ---
  const createJob = useCallback(
    async (j: NewJob) => {
      const requestedAt = Date.now()
      const job = await api.createJob(j)
      upsertJob(job, requestedAt)
      return job
    },
    [upsertJob],
  )

  const submitDraft = useCallback(async (native?: NewJob['native']) => {
    const seedNum = draft.seed.trim() === '' ? undefined : Number(draft.seed)
    if (seedNum !== undefined && (!Number.isInteger(seedNum) || seedNum < 0 || seedNum > 4294967295)) {
      throw new Error(t('shell.error.seed', { max: '4294967295' }))
    }
    const extra = native ? await guardBattery() : {}
    const payload: NewJob = {
      prompt: draft.prompt.trim(),
      preset: 'entwurf',
      native,
      width: draft.width,
      height: draft.height,
      ...extra,
    }
    if (seedNum !== undefined) payload.seed = seedNum
    if (viewRef.current.projekt) payload.projekt_id = viewRef.current.projekt
    if (draft.vorlage) {
      payload.vorlage =
        draft.vorlage.rolle === 'ausgang'
          ? { id: draft.vorlage.id, rolle: 'ausgang', staerke: draft.vorlage.staerke }
          : { id: draft.vorlage.id, rolle: 'referenz' }
    }
    // Four variants are for the built-in model; another model always renders one picture
    const count = draft.variants === 4 && !native ? 4 : 1
    // the tiles appear at once; the server's jobs replace them when the answer arrives
    const temps: string[] = []
    const stamp = Date.now()
    let next = { ...jobMapRef.current }
    for (let i = 0; i < count; i++) {
      const tempId = `tmp-${++optimisticSeq.current}`
      temps.push(tempId)
      next[tempId] = {
        job: {
          id: tempId,
          sheet: '…',
          prompt: payload.prompt,
          preset: 'entwurf',
          width: payload.width,
          height: payload.height,
          seed: payload.seed ?? 0,
          state: 'wartet',
          // keep the queue order of the four
          created_at: new Date(stamp + i).toISOString(),
          spaeter: payload.spaeter ?? null,
          art: draft.vorlage?.rolle === 'ausgang' ? 'vorlage' : 'text',
        },
        at: Date.now(),
        optimistic: true,
      }
    }
    commitJobs(next)
    const dropTemps = () => {
      const after = { ...jobMapRef.current }
      for (const t of temps) delete after[t]
      commitJobs(after)
    }
    try {
      const jobs = count === 1 ? [await api.createJob(payload)] : (await api.createVariants(payload, count)).jobs
      next = { ...jobMapRef.current }
      for (const t of temps) delete next[t]
      // what an event already said about a new job is newer: it can have failed before this answer was here
      for (const job of jobs) if (job && job.id) next[job.id] ??= { job, at: Date.now() }
      commitJobs(next)
      setHelper((h) => (h.previous ? { ...h, previous: null } : h))
      return jobs[0]
    } catch (err) {
      dropTemps()
      throw err
    }
  }, [draft, commitJobs, guardBattery])

  const cancelJob = useCallback(
    async (id: string) => {
      try {
        const job = await api.cancelJob(id)
        if (job && job.id) {
          upsertJob(job)
          return job
        }
        return null
      } catch (err) {
        // 409: the job finished before the cancel took effect; show the real state
        if (err instanceof ApiError && err.status === 409) void loadJobs()
        throw err
      }
    },
    [upsertJob, loadJobs],
  )

  const cancelJobs = useCallback(
    async (ids: string[]) => {
      const gone = (await api.cancelJobs(ids)).ids
      const next = { ...jobMapRef.current }
      for (const id of gone) if (next[id]) next[id] = { ...next[id], job: { ...next[id].job, state: 'abgebrochen' }, at: Date.now() }
      commitJobs(next)
      return gone
    },
    [commitJobs],
  )

  const restoreJobs = useCallback(
    async (ids: string[]) => {
      const requestedAt = Date.now()
      for (const job of await api.restoreJobs(ids)) upsertJob(job, requestedAt)
    },
    [upsertJob],
  )

  /** Waiting jobs in this order: the listed jobs take each other's places (like the server). */
  const reorderJobs = useCallback(
    async (ids: string[]) => {
      const before = jobMapRef.current
      const listed = ids.map((id) => before[id]).filter((t): t is TrackedJob => !!t && t.job.state === 'wartet')
      if (listed.length < 2) return
      const slots = listed.map((t) => t.job.order ?? Number.POSITIVE_INFINITY).sort((a, b) => a - b)
      const next = { ...before }
      const at = Date.now()
      listed.forEach((t, i) => {
        next[t.job.id] = { ...t, job: { ...t.job, order: slots[i] }, at }
      })
      commitJobs(next)
      try {
        const res = await api.reorderJobs(listed.map((t) => t.job.id))
        for (const job of res.jobs) upsertJob(job)
        // a job started meanwhile: the rest kept their new order, fetch the real state of the others
        if (res.uebersprungen?.length) loadJobs()
      } catch (err) {
        // the server refused (a job started meanwhile): back to what it knows
        loadJobs()
        throw err
      }
    },
    [commitJobs, upsertJob, loadJobs],
  )

  const moveJobNext = useCallback(
    async (id: string) => {
      const job = await api.jobNext(id)
      upsertJob(job)
      return job
    },
    [upsertJob],
  )

  const setQueuePaused = useCallback(async (paused: boolean) => {
    const queue = await api.pauseQueue(paused)
    setStatus((s) => (s ? { ...s, queue: { ...s.queue, ...queue } } : s))
  }, [])

  const reloadSettings = useCallback(async () => {
    try {
      const next = await api.settings()
      setSettings(next)
      return next
    } catch {
      return null
    }
  }, [])

  const patchSettings = useCallback(async (patch: SettingsPatch) => {
    const next = await api.patchSettings(patch)
    setSettings(next)
    return next
  }, [])

  // settings once the server is there; the default format applies to a first draft
  useEffect(() => {
    if (connection !== 'online' || settings) return
    reloadSettings().then((loaded) => {
      const size = sizeByKey(loaded?.standardformat)
      if (size && freshDraft.current) {
        freshDraft.current = false
        setDraftState((d) => ({ ...d, width: size.w, height: size.h }))
      }
    })
  }, [connection, settings, reloadSettings])

  const defaultFormat = sizeByKey(settings?.standardformat) ?? sizeByKey('quer')!
  const defaultSize = useMemo(() => ({ width: defaultFormat.w, height: defaultFormat.h }), [defaultFormat])

  const setJobLater = useCallback(
    async (id: string, spaeter: LaterMode | null) => {
      const job = await api.setJobLater(id, spaeter)
      upsertJob(job)
      return job
    },
    [upsertJob],
  )

  const deleteImage = useCallback(
    async (id: string) => {
      await api.deleteImage(id)
      markMissing(id)
      // the image_deleted event may have removed it already
      dropImage(id)
    },
    [markMissing, dropImage],
  )

  const restoreImage = useCallback(
    async (id: string) => {
      const img = await api.restoreImage(id)
      setMissingImages((m) => {
        if (!m.has(img.id)) return m
        const next = new Set(m)
        next.delete(img.id)
        return next
      })
      addImage(img)
      setGallery((g) => (g.counts ? { ...g, counts: { ...g.counts, papierkorb: Math.max(0, g.counts.papierkorb - 1) } } : g))
      setTrash((t) => ({ ...t, items: t.items.filter((x) => x.id !== id && x.image_id !== id) }))
      return img
    },
    [addImage],
  )

  const toggleFavorite = useCallback(
    async (img: StudioImage) => {
      const next = await api.patchImage(img.id, { favorit: !img.favorit })
      changeImage(next)
      return next
    },
    [changeImage],
  )

  const bulkImages = useCallback(
    async (ids: string[], aktion: BulkAction) => {
      // the server takes 200 ids per request; ⌘A after scrolling can select more
      const res = await inChunks(ids, (chunk) => api.bulkImages(chunk, aktion))
      if (aktion === 'papierkorb') {
        // the image_deleted events may have removed them already
        for (const id of res.ok) {
          markMissing(id)
          dropImage(id)
        }
      } else if (aktion === 'wiederherstellen') {
        setMissingImages((m) => {
          if (!res.images.some((i) => m.has(i.id))) return m
          const next = new Set(m)
          for (const i of res.images) next.delete(i.id)
          return next
        })
        for (const img of res.images) addImage(img)
        const back = new Set(res.ok)
        setGallery((g) => (g.counts ? { ...g, counts: { ...g.counts, papierkorb: Math.max(0, g.counts.papierkorb - res.images.length) } } : g))
        setTrash((t) => ({ ...t, items: t.items.filter((x) => !back.has(x.id) && !back.has(x.image_id)) }))
      } else {
        for (const img of res.images) changeImage(img)
      }
      return { ok: res.ok, images: res.images }
    },
    [markMissing, dropImage, addImage, changeImage],
  )

  const movedImages = useCallback(
    (ids: string[], projekt: string | null) => {
      const moved = new Set(ids)
      for (const img of galleryRef.current.images) if (moved.has(img.id)) changeImage({ ...img, projekt_id: projekt })
    },
    [changeImage],
  )

  const setStars = useCallback(
    async (img: StudioImage, sterne: number) => {
      const next = await api.patchImage(img.id, { sterne })
      changeImage(next)
      return next
    },
    [changeImage],
  )

  const upscaleImage = useCallback(
    async (img: StudioImage, faktor: 2 | 4) => {
      const requestedAt = Date.now()
      const job = await api.upscaleImage(img.id, faktor)
      upsertJob(job, requestedAt)
      return job
    },
    [upsertJob],
  )

  const editImage = useCallback(
    async (img: StudioImage, anweisung: string, mask?: Blob | 'outpaint' | null) => {
      let maskId: string | null = null
      if (mask === 'outpaint') maskId = mask
      else if (mask) maskId = (await api.uploadVorlage(mask, 'maske.png', 'maske')).id
      const requestedAt = Date.now()
      const job = await api.editImage(img.id, anweisung, maskId)
      upsertJob(job, requestedAt)
      return job
    },
    [upsertJob],
  )

  const variantsFromImage = useCallback(
    async (img: StudioImage) => {
      const requestedAt = Date.now()
      const { jobs, photo_kept } = await api.similarImages(img.id)
      for (const j of jobs) upsertJob(j, requestedAt)
      return { jobs, photoKept: photo_kept }
    },
    [upsertJob],
  )

  const retryJob = useCallback(
    async (job: Job) => {
      // server-side clone: same kind, instruction, input picture, mask, photo and figure references
      const requestedAt = Date.now()
      const again = await api.retryJob(job.id)
      upsertJob(again, requestedAt)
      return again
    },
    [upsertJob],
  )

  const cancelPromptHelper = useCallback(() => {
    helperAbort.current?.abort()
  }, [])

  const runPromptHelper = useCallback(
    async (idea: string, target: HelperTarget = 'draft') => {
      const text = idea.trim()
      if (!text) return false
      const cur = helperRef.current
      if (target === 'draft') {
        // never cut off the chat's run from the Image composer (the UI disables this too)
        if (cur.target === 'chat' && cur.running) return false
        if (cur.target === 'chat' && (cur.result || cur.error))
          setParkedCard({ idea: cur.idea ?? null, result: cur.result ?? null, error: cur.error ?? null })
      } else {
        setParkedCard(null)
      }
      helperAbort.current?.abort()
      const ctrl = new AbortController()
      helperAbort.current = ctrl
      const toDraft = target === 'draft'
      // the idea to come back to (image composer only)
      const before = draftRef.current.prompt.trim() === text ? draftRef.current.prompt : text
      // a run that ends without a new prompt leaves the earlier offer as it was
      const earlier = toDraft && cur.target === 'draft' ? cur.previous : null
      setHelper({
        target,
        running: true,
        phase: 'waiting',
        note: null,
        error: null,
        previous: earlier,
        idea: toDraft ? null : text,
        result: toDraft ? null : '',
      })
      let acc = ''
      let finished = false
      // the growing prompt reaches React at most once per frame
      const batcher = createTextBatcher(() => {
        const shown = acc.trimStart()
        if (toDraft) {
          setHelper((h) => (h.phase === 'writing' ? h : { ...h, phase: 'writing', note: null }))
          setDraftState((d) => ({ ...d, prompt: shown }))
        } else {
          setHelper((h) => ({ ...h, phase: 'writing', note: null, result: shown }))
        }
      })
      try {
        await postStream(
          '/api/prompt-helper',
          viewRef.current.projekt ? { idea: text, projekt_id: viewRef.current.projekt } : { idea: text },
          (ev) => {
            switch (ev.event) {
              case 'waiting':
                {
                  const d = ev.data as Record<string, unknown> | null
                  const secs = d && typeof d.seconds === 'number' ? d.seconds : null
                  setHelper((h) => ({
                    ...h,
                    phase: 'waiting',
                    note: detailText(ev.data, t('shell.error.helperWaiting')),
                    waitSeconds: secs,
                    waitAt: Date.now(),
                  }))
                }
                break
              case 'loading': {
                const d = ev.data as { model?: unknown; helper?: unknown; parallel?: unknown } | null
                const small = d?.helper === true && typeof d.model === 'string' ? d.model : null
                setHelper((h) => ({
                  ...h,
                  phase: 'loading',
                  note: null,
                  loadingAt: Date.now(),
                  helperModel: small,
                  parallel: small ? d?.parallel === true : false,
                }))
                break
              }
              case 'token': {
                const td = ev.data as { model?: unknown; parallel?: unknown } | null
                if (typeof td?.model === 'string') {
                  const tm = td.model
                  setHelper((h) => ({ ...h, helperModel: tm, parallel: td.parallel === true }))
                }
                const t = chunkText(ev.data)
                acc += t
                batcher.push('content', t)
                break
              }
              case 'done': {
                finished = true
                batcher.cancel()
                const d = ev.data as Record<string, unknown> | null
                const finalPrompt = (typeof d?.prompt === 'string' ? d.prompt : acc).trim()
                if (toDraft) writeDraft({ prompt: finalPrompt })
                else setHelper((h) => ({ ...h, result: finalPrompt }))
                break
              }
              case 'error':
                throw new Error(detailText(ev.data, t('shell.error.helperFailed')))
            }
          },
          ctrl.signal,
        )
        batcher.flush()
        if (toDraft) {
          if (!finished && acc) writeDraft({ prompt: acc.trim() })
          const changed = (finished || !!acc) && before.trim() !== ''
          setHelper({ target, running: false, phase: 'idle', note: null, error: null, previous: earlier ?? (changed ? before : null) })
        } else {
          setHelper((h) => ({
            ...h,
            running: false,
            phase: 'idle',
            note: null,
            error: null,
            result: (h.result ?? acc).trim() || null,
          }))
        }
        return finished || !!acc.trim()
      } catch (err) {
        batcher.cancel()
        if (helperAbort.current !== ctrl) return false // replaced by a newer run
        const aborted = ctrl.signal.aborted || (err instanceof DOMException && err.name === 'AbortError')
        // aborted or failed: the original idea comes back, never a half-written prompt
        if (toDraft) writeDraft({ prompt: before })
        setHelper({
          target,
          running: false,
          phase: 'idle',
          note: null,
          error: aborted ? null : errorText(err),
          previous: earlier,
          idea: toDraft || aborted ? null : text,
          result: null,
        })
        return false
      } finally {
        if (helperAbort.current === ctrl) helperAbort.current = null
      }
    },
    [writeDraft],
  )

  const dismissHelperResult = useCallback(() => {
    setHelper((h) => (h.target === 'chat' && !h.running ? { ...h, idea: null, result: null, error: null } : h))
    setParkedCard(null)
  }, [])

  const chatHelper = useMemo<HelperState | null>(() => {
    if (helper.target === 'chat') return helper
    if (!parkedCard) return null
    return { target: 'chat', running: false, phase: 'idle', note: null, previous: null, ...parkedCard }
  }, [helper, parkedCard])

  const restorePreviousPrompt = useCallback(() => {
    const prev = helper.previous
    if (prev == null) return
    writeDraft({ prompt: prev })
    setHelper((h) => ({ ...h, previous: null }))
  }, [helper.previous, writeDraft])

  const subscribeJobTransitions = useCallback((fn: (t: JobTransition) => void) => {
    jobListeners.current.add(fn)
    return () => {
      jobListeners.current.delete(fn)
    }
  }, [])

  const retryConnection = useCallback(() => {
    setConnection('checking')
    setRetryTick((t) => t + 1)
  }, [])

  const requestPromptFocus = useCallback(() => setPromptFocus((n) => n + 1), [])

  const unloadLlm = useCallback(async () => {
    const llm = await api.unloadLlm()
    // the status event follows; show the new state right away, unless a newer event
    // (a chat that started loading Qwen again) already moved on from 'ready'
    if (llm && llm.state) setStatus((s) => (s && s.llm.state === 'ready' ? { ...s, llm } : s))
    return llm
  }, [])

  const value: StudioValue = {
    reorderJobs,
    moveJobNext,
    setQueuePaused,
    settings,
    reloadSettings,
    patchSettings,
    defaultSize,
    connection,
    status,
    jobs,
    gallery,
    imageById,
    draft,
    setDraft,
    helper,
    chatHelper,
    runPromptHelper,
    cancelPromptHelper,
    dismissHelperResult,
    submitDraft,
    createJob,
    cancelJob,
    cancelJobs,
    restoreJobs,
    deleteImage,
    restoreImage,
    toggleFavorite,
    bulkImages,
    movedImages,
    setStars,
    upscaleImage,
    editImage,
    variantsFromImage,
    retryJob,
    view,
    setView,
    trash,
    reloadTrash,
    loadMoreImages,
    reloadImages,
    ensureImage,
    missingImages,
    restorePreviousPrompt,
    subscribeJobTransitions,
    retryConnection,
    unloadLlm,
    promptFocus,
    requestPromptFocus,
    akkuAsk,
    setJobLater,
  }

  return <StudioContext.Provider value={value}>{children}</StudioContext.Provider>
}
