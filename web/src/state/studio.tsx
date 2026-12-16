import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { api, ApiError, OfflineError } from '../api/client'
import { chunkText, detailText, postStream } from '../api/sse'
import { createTextBatcher } from './chatStream'
import type { Job, JobState, LaterMode, LlmStatus, NewJob, Preset, Status, StudioImage } from '../api/types'

export type Connection = 'checking' | 'online' | 'offline'

export interface TrackedJob {
  job: Job
  /** Date.now() when this version of the job arrived; anchors the progress estimate. */
  at: number
  /** Shown before the server answered (Generieren is optimistic). */
  optimistic?: boolean
}

export interface Draft {
  prompt: string
  negative: string
  preset: Preset
  width: number
  height: number
  seed: string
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
  /** The idea before the last finished helper run, offered as undo until the prompt changes. */
  previous?: string | null
  /** Chat target: the idea that was sent and the prompt Qwen wrote (streams while running). */
  idea?: string | null
  result?: string | null
}

/** The owner closed the "Final auf Akku?" question without starting anything. */
export class FinalDeclined extends Error {
  constructor() {
    super('Final nicht gestartet.')
  }
}

/** Answer to "Final auf Akku?": start now, collect for later (on power), or nothing. */
export type AkkuChoice = 'jetzt' | 'spaeter' | null

/** A pending "Final auf Akku?" question; the dialog calls `answer`. */
export interface AkkuAsk {
  percent: number | null
  /** Battery pause is active (below 20 %): nothing starts now, whatever the answer. */
  paused: boolean
  answer: (choice: AkkuChoice) => void
}

/** A job left an active state (fertig, fehler). Shell turns this into a notice. */
export interface JobTransition {
  job: Job
  from: JobState
}

interface GalleryState {
  images: StudioImage[]
  nextCursor: string | null
  total: number | null
  loading: boolean
  loaded: boolean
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
   * chat card kept aside while the Bild composer uses the helper (null = no card).
   */
  chatHelper: HelperState | null
  runPromptHelper: (idea: string, target?: HelperTarget) => Promise<void>
  cancelPromptHelper: () => void
  /** Chat target: drop the finished prompt card. */
  dismissHelperResult: () => void
  submitDraft: () => Promise<Job>
  createJob: (job: NewJob) => Promise<Job>
  /** Resolves with the job state the server reports (do not assume 'abgebrochen'). */
  cancelJob: (id: string) => Promise<Job | null>
  finalFromJob: (id: string) => Promise<Job>
  finalFromImage: (img: StudioImage) => Promise<Job>
  deleteImage: (id: string) => Promise<void>
  loadMoreImages: () => Promise<void>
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
  /** Focus request counter for the image prompt (sidebar "Bilder", "Prompt übernehmen"). */
  promptFocus: number
  requestPromptFocus: () => void
  /** Open "Final auf Akku?" question (null when none). */
  akkuAsk: AkkuAsk | null
  /** Später rechnen on or off for a waiting job. */
  setJobLater: (id: string, spaeter: LaterMode | null) => Promise<Job>
}

/** Server events about chats (e.g. a new AI title: { id, title }), re-sent as a window event for useChats. */
export const CHAT_EVENT = 'studio:chat'

const StudioContext = createContext<StudioValue | null>(null)

export function useStudio(): StudioValue {
  const v = useContext(StudioContext)
  if (!v) throw new Error('useStudio outside provider')
  return v
}

function errorText(err: unknown): string {
  if (err instanceof ApiError || err instanceof OfflineError) return err.message
  if (err instanceof Error && err.message) return err.message
  return 'Unbekannter Fehler.'
}

export { errorText }

function isActiveState(state: JobState) {
  return state === 'wartet' || state === 'laedt_modell' || state === 'druckt'
}

// v2: a clean start after the switch to separate Chat and Bild modes (no leftover test prompts)
const DRAFT_KEY = 'studio.draft.v2'

function loadDraft(): Draft {
  const fallback: Draft = { prompt: '', negative: '', preset: 'entwurf', width: 1216, height: 896, seed: '' }
  try {
    const raw = localStorage.getItem(DRAFT_KEY)
    if (!raw) return fallback
    const d = JSON.parse(raw)
    return { ...fallback, ...d, seed: typeof d.seed === 'string' ? d.seed : '' }
  } catch {
    return fallback
  }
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
  })
  const [draft, setDraftState] = useState<Draft>(loadDraft)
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
  // a finished chat card survives a later "Mit Qwen verbessern" run in the Bild composer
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
      try {
        localStorage.setItem(DRAFT_KEY, JSON.stringify(next))
      } catch {
        /* storage full or blocked */
      }
      return next
    })
  }, [])

  /** Public setter: a prompt edit from anywhere ends the "restore idea" offer. */
  const setDraft = useCallback(
    (patch: Partial<Draft>) => {
      writeDraft(patch)
      if (patch.prompt !== undefined) setHelper((h) => (h.previous ? { ...h, previous: null } : h))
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
      // an older response (status poll) must not overwrite a newer live event
      if (requestedAt !== undefined && cur && cur.at > requestedAt) return
      commitJobs({ ...jobMapRef.current, [job.id]: { job, at: Date.now() } })
    },
    [commitJobs],
  )

  const addImage = useCallback((img: StudioImage) => {
    if (!img || !img.id) return
    setGallery((g) => {
      if (g.images.some((i) => i.id === img.id)) return g
      return { ...g, images: [img, ...g.images], total: g.total != null ? g.total + 1 : g.total }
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
    setGallery((g) => ({ ...g, loading: true, error: null }))
    try {
      const page = await api.images(null)
      setGallery({
        images: page.images,
        nextCursor: page.next_cursor,
        total: page.total ?? null,
        loading: false,
        loaded: true,
        error: null,
      })
    } catch (err) {
      setGallery((g) => ({ ...g, loading: false, loaded: g.loaded, error: errorText(err) }))
    }
  }, [])

  const loadMoreImages = useCallback(async () => {
    const cursor = galleryRef.current.nextCursor
    if (!cursor || galleryRef.current.loading) return
    galleryRef.current = { ...galleryRef.current, loading: true }
    setGallery((g) => ({ ...g, loading: true, error: null }))
    try {
      const page = await api.images(cursor)
      setGallery((g) => {
        const seen = new Set(g.images.map((i) => i.id))
        return {
          ...g,
          images: [...g.images, ...page.images.filter((i) => !seen.has(i.id))],
          nextCursor: page.next_cursor,
          total: page.total ?? g.total,
          loading: false,
        }
      })
    } catch (err) {
      setGallery((g) => ({ ...g, loading: false, error: errorText(err) }))
    }
  }, [])

  /** Merge the newest page into what is loaded (after a gap in the live events), keeping older pages. */
  const resyncImages = useCallback(async () => {
    if (!galleryRef.current.loaded) return reloadImages()
    try {
      const page = await api.images(null)
      setGallery((g) => {
        if (!page.next_cursor) {
          return { ...g, images: page.images, nextCursor: null, total: page.total ?? g.total, error: null }
        }
        const oldest = page.images[page.images.length - 1]?.id ?? ''
        const older = g.images.filter((i) => i.id < oldest)
        const loadedBeyond = older.length > 0
        return {
          ...g,
          images: [...page.images, ...older],
          nextCursor: loadedBeyond ? g.nextCursor : page.next_cursor,
          total: page.total ?? g.total,
          error: null,
        }
      })
    } catch {
      /* the next reconnect tries again */
    }
  }, [reloadImages])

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
    reloadImages()
  }, [enabled, connection, loadJobs, reloadImages])

  // --- live events ---
  useEffect(() => {
    if (!enabled || connection !== 'online' || typeof EventSource === 'undefined') return
    const es = new EventSource('/api/events', { withCredentials: true })
    everOpened.current = false
    const parse = (e: MessageEvent) => {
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
      everOpened.current = true
    }
    es.onerror = () => {
      esOpen.current = false
    }
    es.addEventListener('status', (e) => {
      const s = parse(e as MessageEvent)
      if (s && s.llm) {
        setStatus(s)
        if (s.queue?.running) upsertJob(s.queue.running)
        reconcileRunning(s.queue?.running)
      }
    })
    es.addEventListener('job', (e) => {
      const j = parse(e as MessageEvent)
      if (j) upsertJob(j.job ?? j)
    })
    es.addEventListener('chat', (e) => {
      const d = parse(e as MessageEvent)
      if (d) window.dispatchEvent(new CustomEvent(CHAT_EVENT, { detail: d }))
    })
    es.addEventListener('image', (e) => {
      const i = parse(e as MessageEvent)
      if (i) addImage(i.image ?? i)
    })
    es.addEventListener('image_deleted', (e) => {
      const d = parse(e as MessageEvent)
      const id = d?.id
      if (typeof id !== 'string') return
      markMissing(id)
      setGallery((g) =>
        g.images.some((i) => i.id === id)
          ? { ...g, images: g.images.filter((i) => i.id !== id), total: g.total != null ? Math.max(0, g.total - 1) : g.total }
          : g,
      )
    })
    return () => {
      esOpen.current = false
      es.close()
    }
  }, [enabled, connection, upsertJob, addImage, loadJobs, resyncImages, reconcileRunning, markMissing])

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
    for (const i of gallery.images) m.set(i.id, i)
    return m
  }, [gallery.images])

  const ensureImage = useCallback(
    (id: string) => {
      if (galleryRef.current.images.some((i) => i.id === id) || pendingImages.current.has(id)) return
      pendingImages.current.add(id)
      api
        .image(id)
        .then((img) => addImage(img))
        .catch((err) => {
          if (err instanceof ApiError && err.status === 404) markMissing(id)
        })
        .finally(() => pendingImages.current.delete(id))
    },
    [addImage, markMissing],
  )

  const jobs = useMemo(
    () => Object.values(jobMap).sort((a, b) => (a.job.created_at < b.job.created_at ? -1 : 1)),
    [jobMap],
  )

  // --- "Final auf Akku?" ---
  const [akkuAsk, setAkkuAsk] = useState<AkkuAsk | null>(null)
  const statusRef = useRef<Status | null>(null)
  statusRef.current = status
  /**
   * Before a Final on battery: ask once (start now, later on power, or not at all).
   * Resolves with the extra job fields; rejects with FinalDeclined when the owner backs out.
   */
  const guardFinal = useCallback(async (): Promise<{ spaeter?: LaterMode }> => {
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
    if (choice === null) throw new FinalDeclined()
    return choice === 'spaeter' ? { spaeter: 'netzteil' } : {}
  }, [])

  // --- actions ---
  const createJob = useCallback(
    async (j: NewJob) => {
      const job = await api.createJob(j)
      upsertJob(job)
      return job
    },
    [upsertJob],
  )

  const submitDraft = useCallback(async () => {
    const seedNum = draft.seed.trim() === '' ? undefined : Number(draft.seed)
    if (seedNum !== undefined && (!Number.isInteger(seedNum) || seedNum < 0 || seedNum > 4294967295)) {
      throw new Error('Seed muss eine ganze Zahl zwischen 0 und 4294967295 sein.')
    }
    const extra = draft.preset === 'final' ? await guardFinal() : {}
    const payload: NewJob = {
      prompt: draft.prompt.trim(),
      preset: draft.preset,
      width: draft.width,
      height: draft.height,
      ...extra,
    }
    if (draft.negative.trim()) payload.negative_prompt = draft.negative.trim()
    if (seedNum !== undefined) payload.seed = seedNum
    // the tile appears at once; the server's job replaces it when the answer arrives
    const tempId = `tmp-${++optimisticSeq.current}`
    const temp: Job = {
      id: tempId,
      sheet: '…',
      prompt: payload.prompt,
      negative_prompt: payload.negative_prompt,
      preset: payload.preset,
      width: payload.width,
      height: payload.height,
      seed: payload.seed ?? 0,
      state: 'wartet',
      created_at: new Date().toISOString(),
      spaeter: payload.spaeter ?? null,
    }
    commitJobs({ ...jobMapRef.current, [tempId]: { job: temp, at: Date.now(), optimistic: true } })
    const dropTemp = () => {
      if (!jobMapRef.current[tempId]) return
      const next = { ...jobMapRef.current }
      delete next[tempId]
      commitJobs(next)
    }
    try {
      const job = await api.createJob(payload)
      const next = { ...jobMapRef.current }
      delete next[tempId]
      if (job && job.id) next[job.id] = { job, at: Date.now() }
      commitJobs(next)
      setHelper((h) => (h.previous ? { ...h, previous: null } : h))
      return job
    } catch (err) {
      dropTemp()
      throw err
    }
  }, [draft, commitJobs, guardFinal])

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

  const finalFromJob = useCallback(
    async (id: string) => {
      const extra = await guardFinal()
      const job = await api.finalFromJob(id, extra.spaeter)
      upsertJob(job)
      return job
    },
    [upsertJob, guardFinal],
  )

  const setJobLater = useCallback(
    async (id: string, spaeter: LaterMode | null) => {
      const job = await api.setJobLater(id, spaeter)
      upsertJob(job)
      return job
    },
    [upsertJob],
  )

  const finalFromImage = useCallback(
    async (img: StudioImage) => {
      const payload: NewJob = {
        prompt: img.prompt,
        preset: 'final',
        width: img.width,
        height: img.height,
        seed: img.seed,
      }
      if (img.negative_prompt) payload.negative_prompt = img.negative_prompt
      if (img.job_id) payload.parent_id = img.job_id
      const extra = await guardFinal()
      return createJob({ ...payload, ...extra })
    },
    [createJob, guardFinal],
  )

  const deleteImage = useCallback(async (id: string) => {
    await api.deleteImage(id)
    markMissing(id)
    // the image_deleted event may have removed it already
    setGallery((g) =>
      g.images.some((i) => i.id === id)
        ? { ...g, images: g.images.filter((i) => i.id !== id), total: g.total != null ? Math.max(0, g.total - 1) : g.total }
        : g,
    )
  }, [markMissing])

  const cancelPromptHelper = useCallback(() => {
    helperAbort.current?.abort()
  }, [])

  const runPromptHelper = useCallback(
    async (idea: string, target: HelperTarget = 'draft') => {
      const text = idea.trim()
      if (!text) return
      const cur = helperRef.current
      if (target === 'draft') {
        // never cut off the chat's run from the Bild composer (the UI disables this too)
        if (cur.target === 'chat' && cur.running) return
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
      setHelper({
        target,
        running: true,
        phase: 'waiting',
        note: null,
        error: null,
        previous: null,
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
          { idea: text },
          (ev) => {
            switch (ev.event) {
              case 'waiting':
                setHelper((h) => ({ ...h, phase: 'waiting', note: detailText(ev.data, 'Wartet, bis der Bildauftrag fertig ist …') }))
                break
              case 'loading':
                setHelper((h) => ({ ...h, phase: 'loading', note: null, loadingAt: Date.now() }))
                break
              case 'token': {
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
                throw new Error(detailText(ev.data, 'Der Prompt-Helfer ist fehlgeschlagen.'))
            }
          },
          ctrl.signal,
        )
        batcher.flush()
        if (toDraft) {
          if (!finished && acc) writeDraft({ prompt: acc.trim() })
          const changed = (finished || !!acc) && before.trim() !== ''
          setHelper({ target, running: false, phase: 'idle', note: null, error: null, previous: changed ? before : null })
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
      } catch (err) {
        batcher.cancel()
        if (helperAbort.current !== ctrl) return // replaced by a newer run
        const aborted = ctrl.signal.aborted || (err instanceof DOMException && err.name === 'AbortError')
        // aborted or failed: the original idea comes back, never a half-written prompt
        if (toDraft) writeDraft({ prompt: before })
        setHelper({
          target,
          running: false,
          phase: 'idle',
          note: null,
          error: aborted ? null : errorText(err),
          previous: null,
          idea: toDraft || aborted ? null : text,
          result: null,
        })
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
    finalFromJob,
    finalFromImage,
    deleteImage,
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
