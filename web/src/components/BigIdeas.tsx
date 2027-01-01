import { useCallback, useEffect, useId, useMemo, useRef, useState, type CSSProperties } from 'react'
import {
  ArrowDown,
  ArrowUp,
  ChevronDown,
  ChevronUp,
  Clapperboard,
  Hourglass,
  ImageOff,
  LayoutGrid,
  ListOrdered,
  Menu,
  Play,
  Plus,
  Printer,
  RotateCw,
  Square,
  Trash2,
  WandSparkles,
} from 'lucide-react'
import { createPortal } from 'react-dom'
import { api, ApiError, imageUrl } from '../api/client'
import { getStream } from '../api/sse'
import type { ChatAuftrag, Job, Storyboard, StoryboardShot, StoryboardSummary, StudioImage } from '../api/types'
import { errorText, useStudio, type TrackedJob } from '../state/studio'
import { openModelsPage } from '../state/models'
import { newVideo } from '../state/videos'
import { useDraft } from '../lib/drafts'
import { chatModelName } from '../lib/models'
import { canRender, fixableOnModelsPage } from '../lib/platform'
import { STYLES } from '../lib/promptTools'
import { useUnsaved } from '../lib/unsaved'
import { SIZES, approx, chatDate, expectedSeconds, integer, jobProgress, modelOf, namesPhoto, progressLine, remainingLine } from '../lib/format'
import { MenuButton, type MenuEntry } from './ChatExtras'
import { PhotoModel, useFiguren } from './ImageExtras'
import { useCancelJob } from './Jobs'
import { StartExamples, StartMissing, StartSteps } from './Starts'
import { ConfirmDialog, ErrorNote, IconButton, Segmented, Spinner, cx, keepFocus, useCopyAllowed, useNow, useToast } from './ui'
import { t as tr, tDynamic, useT } from '../i18n'

/* ---------- shared: open an image in the viewer from anywhere (App navigates) ---------- */

export const OPEN_IMAGE_EVENT = 'studio:open-image'
export function openImage(id: string) {
  window.dispatchEvent(new CustomEvent(OPEN_IMAGE_EVENT, { detail: { id } }))
}

/** Server pushed a storyboard change (planning finished); lists and pages reload. */
export const STORYBOARD_EVENT = 'studio:storyboard'
function storyboardsChanged(detail?: unknown) {
  window.dispatchEvent(new CustomEvent(STORYBOARD_EVENT, { detail }))
}

/** Live job (SSE) for a job id, or the one "Try again" made of it; without any, what the chat or storyboard stored counts. */
function useLiveJob(jobId: string | null | undefined): {
  job: Job | null
  at: number
} {
  const t = lastTry(useStudio().jobs, jobId)
  return { job: t?.job ?? null, at: t?.at ?? 0 }
}

function lastTry(jobs: TrackedJob[], jobId: string | null | undefined): TrackedJob | undefined {
  let t = jobId ? jobs.find((x) => x.job.id === jobId) : undefined
  for (let id = jobId; id && t?.job.state !== 'fertig'; id = t?.job.id) {
    const again = jobs.find((x) => x.job.retry_of === id)
    if (!again) break
    t = again
  }
  return t
}

function useImage(id: string | null | undefined, initial?: StudioImage | null): StudioImage | null {
  const { imageById, ensureImage, missingImages } = useStudio()
  const img = (id ? imageById.get(id) : null) ?? (initial && initial.id === id ? initial : null)
  useEffect(() => {
    if (id && !img && !missingImages.has(id)) ensureImage(id)
  }, [id, img, ensureImage, missingImages])
  return img
}

const ACTIVE = new Set(['wartet', 'laedt_modell', 'druckt'])

/* ---------- images in the chat: job cards under Qwen's answer ---------- */

export function ChatAuftraege({
  auftraege,
  chatId,
  messageId,
  zuViele,
}: {
  auftraege: ChatAuftrag[]
  chatId?: string | null
  messageId?: string
  /** Qwen asked for more images than Studio orders per answer (4): how many were dropped. */
  zuViele?: number | null
}) {
  const t = useT()
  if (!auftraege.length) return null
  return (
    <>
      <ul
        className={cx('auftraege', auftraege.length > 1 && 'auftraege--many')}
        aria-label={t('image.storyboard.chat.list', { count: auftraege.length })}
      >
        {auftraege.map((a, i) => (
          <li key={a.job_id ?? `x${i}`}>
            <AuftragCard a={a} chatId={chatId ?? null} messageId={messageId} index={i} />
          </li>
        ))}
      </ul>
      {!!zuViele && zuViele > 0 && (
        <p className="auftraege__note">
          {t('image.storyboard.chat.tooMany', { count: zuViele })}
        </p>
      )}
    </>
  )
}

/** Coarse words for the screen reader: announced once per change, not every second. */
function coarseState(state: string | null | undefined, hasImage: boolean): string {
  if (state === 'fertig') return hasImage ? tr('image.storyboard.chat.stateDone') : tr('image.storyboard.chat.stateDoneLoading')
  if (state === 'fehler' || !state) return tr('image.storyboard.chat.stateFailed')
  if (state === 'abgebrochen') return tr('image.storyboard.chat.stateCancelled')
  if (state === 'vorschlag') return tr('image.storyboard.chat.stateProposal')
  if (state === 'verworfen') return tr('image.storyboard.chat.stateDropped')
  if (state === 'wartet') return tr('image.storyboard.chat.stateWaiting')
  return tr('image.storyboard.chat.stateRunning')
}

function AuftragCard({ a: given, chatId, messageId, index }: { a: ChatAuftrag; chatId: string | null; messageId?: string; index: number }) {
  const t = useT()
  const studio = useStudio()
  const toast = useToast()
  // a proposal the owner ordered or dropped here, or a picture made again (the chat copy updates on the next load)
  const [decided, setDecided] = useState<ChatAuftrag | null>(null)
  const a = decided && (!decided.job_id || decided.job_id !== given.job_id) ? decided : given
  const { job, at } = useLiveJob(a.job_id)
  const state = job?.state ?? a.state
  const imageId = job?.image_id ?? a.image_id ?? null
  const img = useImage(state === 'fertig' ? imageId : null)
  const gone = state === 'fertig' && !!imageId && studio.missingImages.has(imageId)
  const now = useNow(!!job && ACTIVE.has(job.state), 1000)
  const [busy, setBusy] = useState<string | null>(null)
  const w = job?.width ?? a.width ?? 1216
  const h = job?.height ?? a.height ?? 896
  const sheet = job?.sheet ?? a.sheet
  const error = job?.error ?? a.error
  const proposal = state === 'vorschlag'
  const card = useRef<HTMLElement>(null)
  const { cancel, cancelling, question } = useCancelJob(
    { id: job?.id ?? a.job_id ?? '', sheet: sheet ?? t('image.storyboard.chat.image'), state: job?.state, expected_seconds: job?.expected_seconds },
    () => card.current,
  )

  const act = async (key: string, fn: () => Promise<unknown>, done?: string) => {
    const back = keepFocus(() => card.current)
    setBusy(key)
    try {
      await fn()
      if (done) toast(done)
    } catch (err) {
      toast(errorText(err), 'error')
    } finally {
      setBusy(null)
      back()
    }
  }
  const decide = (aktion: 'bestellen' | 'verwerfen' | 'erneut') =>
    act(
      aktion,
      async () => {
        if (!chatId || !messageId) throw new Error(t('image.storyboard.chat.notSaved'))
        const res = await api.decideChatAuftrag(chatId, {
          message_id: messageId,
          index,
          aktion,
        })
        setDecided(res.auftrag)
      },
      aktion === 'verwerfen' ? undefined : t('image.storyboard.chat.queued'),
    )
  const noModel = (state === 'wartet' || proposal) && fixableOnModelsPage(studio.status?.features?.images)
  // why it waits, in full: the line beside the number has no room for a sentence
  const why = noModel
    ? t('image.storyboard.chat.noModel')
    : state === 'wartet'
      ? (job?.hold ?? job?.note)
      : img?.references_ignored
        ? t('image.viewer.withoutPhoto', { model: modelOf(img) })
        : null
  let body: React.ReactNode
  let line: string
  if (proposal) {
    line = t('image.storyboard.chat.proposal')
    body = (
      <span className="auftrag__empty">
        <WandSparkles width={20} height={20} strokeWidth={1.75} aria-hidden />
      </span>
    )
  } else if (state === 'verworfen') {
    line = t('image.storyboard.chat.dropped')
    body = (
      <span className="auftrag__empty">
        <ImageOff width={20} height={20} strokeWidth={1.75} aria-hidden />
      </span>
    )
  } else if (state === 'fertig' && img) {
    line = t('image.storyboard.chat.imageDone')
    body = (
      <button
        type="button"
        className="auftrag__open"
        onClick={() => openImage(img.id)}
        aria-label={t('image.storyboard.chat.viewLarge', { sheet: sheet ?? t('image.storyboard.chat.image') })}
      >
        <img src={img.thumb_url ?? img.url} alt="" loading="lazy" draggable={false} />
      </button>
    )
  } else if (state === 'fertig' && gone) {
    line = t('image.storyboard.chat.inTrash')
    body = (
      <span className="auftrag__empty">
        <ImageOff width={20} height={20} strokeWidth={1.75} aria-hidden />
      </span>
    )
  } else if (state === 'fertig') {
    // done, the picture itself is still on its way (e.g. reopening an older chat)
    line = imageId ? t('image.storyboard.chat.imageDoneLoading') : t('image.storyboard.chat.imageDone')
    body = <span className="auftrag__empty auftrag__empty--loading" aria-hidden />
  } else if (state === 'fehler' || state === 'abgebrochen' || !state) {
    line = state === 'abgebrochen' ? t('image.storyboard.chat.cancelled') : t('image.storyboard.chat.failed')
    body = (
      <span className="auftrag__empty auftrag__empty--err">
        <ImageOff width={20} height={20} strokeWidth={1.75} aria-hidden />
      </span>
    )
  } else if (job && (job.state === 'druckt' || job.state === 'laedt_modell')) {
    const p = jobProgress(job, at, now)
    const left = remainingLine(p)
    line = [progressLine(p), left].filter(Boolean).join(' · ')
    body = (
      <span className="auftrag__empty auftrag__empty--run">
        <span className="auftrag__bar" aria-hidden>
          <span style={{ transform: `scaleX(${Math.max(0.02, p.progress)})` }} />
        </span>
      </span>
    )
  } else {
    // waiting (or the live job is not known yet)
    const secs = why ? null : job?.expected_seconds
    line = secs
      ? t('image.storyboard.chat.waitingFor', { time: approx(secs) })
      : job?.hold_kind === 'nutzer' ? t('image.storyboard.chat.paused') : t('image.storyboard.chat.waiting')
    body = (
      <span className="auftrag__empty">
        <Hourglass width={18} height={18} strokeWidth={1.75} aria-hidden />
      </span>
    )
  }

  const active = !!state && ACTIVE.has(state)
  return (
    <figure ref={card} tabIndex={-1} className={cx('auftrag', active && 'is-active', (proposal || state === 'verworfen') && 'is-proposal')}>
      <div className="auftrag__frame" style={{ aspectRatio: `${w} / ${h}` } as CSSProperties}>
        {body}
      </div>
      <figcaption className="auftrag__cap">
        <span className="auftrag__head">
          <span className="auftrag__sheet">{sheet ?? t('image.storyboard.chat.image')}</span>
          <span className={cx('auftrag__state', (state === 'fehler' || !state) && 'is-err')}>{line}</span>
        </span>
        <span className="sr-only" aria-live="polite">
          {`${sheet ?? t('image.storyboard.chat.image')} ${coarseState(state, !!img)}`}
        </span>
        <span className="auftrag__prompt" lang="en" title={a.prompt}>
          {a.prompt}
        </span>
        {proposal && !a.grund && (
          <span className="auftrag__hint">
            {t('image.storyboard.chat.proposalHint')}
          </span>
        )}
        {why && <span className="auftrag__hint auftrag__hint--wait">{why}</span>}
        {error && (state === 'fehler' || !state) && <span className="auftrag__err">{error}</span>}
        <span className="auftrag__actions">
          {noModel && (
            <button type="button" className="btn btn--secondary btn--xs" onClick={() => openModelsPage('image')}>
              {t('image.mode.start.pickImage')}
            </button>
          )}
          {!noModel && job?.hold_kind === 'nutzer' && (
            <button
              type="button"
              className="btn btn--secondary btn--xs"
              disabled={busy === 'resume'}
              onClick={() => act('resume', () => studio.setQueuePaused(false), t('image.jobs.pause.resumed'))}
            >
              <Play width={13} height={13} aria-hidden />
              {t('image.jobs.pause.resume')}
            </button>
          )}
          {proposal && (
            <>
              {!noModel && <button type="button" className="btn btn--secondary btn--xs" disabled={!!busy} onClick={() => void decide('bestellen')}>
                {busy === 'bestellen' ? <Spinner size={12} /> : <WandSparkles width={13} height={13} aria-hidden />}
                {t('image.storyboard.chat.order')}
              </button>}
              <button type="button" className="btn btn--ghost btn--xs" disabled={!!busy} onClick={() => void decide('verwerfen')}>
                {t('image.storyboard.chat.drop')}
              </button>
            </>
          )}
          {state === 'fertig' && img && (
            <>
              <button
                type="button"
                className="btn btn--secondary btn--xs"
                aria-label={t('image.storyboard.chat.viewLabel', { sheet: sheet ?? t('image.storyboard.chat.image') })}
                onClick={() => openImage(img.id)}
              >
                {t('image.storyboard.chat.view')}
              </button>
            </>
          )}
          {active && a.job_id && (
            <button type="button" className="btn btn--ghost btn--xs" disabled={cancelling} onClick={cancel}>
              {t('image.storyboard.chat.cancel')}
            </button>
          )}
          {(state === 'fehler' || state === 'abgebrochen' || !state) && (
            <button type="button" className="btn btn--ghost btn--xs" disabled={!!busy} onClick={() => void decide('erneut')}>
              <RotateCw width={13} height={13} aria-hidden />
              {t('image.storyboard.chat.retry')}
            </button>
          )}
        </span>
      </figcaption>
      {question}
    </figure>
  )
}

/* ---------- Storyboards: sidebar list ---------- */

export function useStoryboards(enabled = true): {
  list: StoryboardSummary[] | null
  reload: () => void
} {
  const [list, setList] = useState<StoryboardSummary[] | null>(null)
  const reload = useCallback(() => {
    api
      .storyboards()
      .then(setList)
      .catch(() => setList((l) => l ?? []))
  }, [])
  useEffect(() => {
    if (!enabled) return
    reload()
    const on = () => reload()
    window.addEventListener(STORYBOARD_EVENT, on)
    return () => window.removeEventListener(STORYBOARD_EVENT, on)
  }, [enabled, reload])
  // shots that finish change the counts
  const { subscribeJobTransitions } = useStudio()
  useEffect(() => subscribeJobTransitions((t) => (t.job.storyboard_id ? reload() : undefined)), [subscribeJobTransitions, reload])
  return { list, reload }
}

export function StoryboardNav({ activeId, open, onOpen }: { activeId: string | null; open: boolean; onOpen: (id: string | null) => void }) {
  const t = useT()
  const { list } = useStoryboards()
  const [all, setAll] = useState(false)
  const icon = {
    width: 16,
    height: 16,
    strokeWidth: 1.75,
    'aria-hidden': true,
  } as const
  return (
    <section className="side-group" aria-labelledby="side-storyboards">
      <h2 className="sidebar__label" id="side-storyboards">
        {t('image.storyboard.nav.title')}
      </h2>
      <ul className="side-views">
        <li>
          <button
            type="button"
            className={cx('nav-item', open && activeId === null && 'is-on')}
            aria-current={open && activeId === null ? 'page' : undefined}
            onClick={() => onOpen(null)}
          >
            <Clapperboard {...icon} />
            <span>{t('image.storyboard.nav.new')}</span>
          </button>
        </li>
        {shortList(list ?? [], 12, activeId, all).map((s) => (
          <li key={s.id}>
            <button
              type="button"
              className={cx('nav-item sb-nav', open && activeId === s.id && 'is-on')}
              aria-current={open && activeId === s.id ? 'page' : undefined}
              onClick={() => onOpen(s.id)}
              title={s.titel}
            >
              {s.cover ? (
                <img className="sb-nav__cover" src={s.cover} alt="" />
              ) : (
                <span className="sb-nav__cover sb-nav__cover--none" aria-hidden />
              )}
              <span className="sb-nav__title">{s.titel}</span>
              <span className="nav-item__count">
                {s.planning ? <Spinner size={12} label={t('image.storyboard.nav.planning')} /> : s.shots ? `${integer(s.fertig)}/${integer(s.shots)}` : null}
              </span>
            </button>
          </li>
        ))}
        <MoreItems all={all} count={list?.length ?? 0} limit={12} onChange={setAll} />
      </ul>
    </section>
  )
}

/** The newest ones and the one that is open, or all of them. */
export const shortList = <T extends { id: string }>(list: T[], limit: number, activeId: string | null, all: boolean): T[] =>
  list.filter((x, i) => all || i < limit || x.id === activeId)

/** The last row of a list in the sidebar that shows only its newest entries. */
export function MoreItems({ all, count, limit, onChange }: { all: boolean; count: number; limit: number; onChange: (all: boolean) => void }) {
  const t = useT()
  if (count <= limit) return null
  return (
    <li>
      <button type="button" className="nav-item nav-item--more" aria-expanded={all} onClick={() => onChange(!all)}>
        {all ? <ChevronUp width={16} height={16} strokeWidth={1.75} aria-hidden /> : <ChevronDown width={16} height={16} strokeWidth={1.75} aria-hidden />}
        <span>{all ? t('common.action.showLess') : t('common.action.showAll', { count })}</span>
      </button>
    </li>
  )
}

/* ---------- Storyboard page ---------- */

const SB_FORMATS = ['breit', 'quer', 'quadrat', 'hoch', 'story', 'kino'] as const
const formatLabel = (key: string) => {
  const s = SIZES.find((x) => x.key === key)
  const ratio: Record<string, string> = {
    breit: '16:9',
    quer: '4:3',
    quadrat: '1:1',
    hoch: '3:4',
    story: '9:16',
    kino: '21:9',
  }
  return s ? `${s.label}${ratio[key] && s.label !== ratio[key] ? ` · ${ratio[key]}` : ''}` : key
}
const SHOT_COUNTS = [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]
/** A style of the list by its name, own words as they are. */
const styleName = (stil: string) => {
  const known = STYLES.find((st) => st.fragment === stil)
  return known ? tDynamic(`image.mode.style.${known.key}`, undefined, known.label) : stil
}

type ShotDraft = {
  key: string
  id?: string
  titel: string
  beschreibung: string
  prompt: string
}
let shotKey = 0
const toDrafts = (shots: StoryboardShot[]): ShotDraft[] =>
  shots.map((s) => ({
    key: s.id,
    id: s.id,
    titel: s.titel,
    beschreibung: s.beschreibung,
    prompt: s.prompt,
  }))
const sameShots = (a: ShotDraft[], b: StoryboardShot[]) =>
  a.length === b.length &&
  a.every((d, i) => d.id === b[i].id && d.titel === b[i].titel && d.beschreibung === b[i].beschreibung && d.prompt === b[i].prompt)

export function StoryboardPage({
  active,
  id,
  showMenuButton,
  onOpenDrawer,
  drawerOpen,
  onOpen,
}: {
  active: boolean
  id: string | null
  showMenuButton: boolean
  onOpenDrawer: (e?: React.MouseEvent) => void
  drawerOpen?: boolean
  onOpen: (id: string | null, replace?: boolean) => void
}) {
  const t = useT()
  const headingRef = useRef<HTMLHeadingElement>(null)
  const [sb, setSb] = useState<Storyboard | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  /** Counts the times it was printed. */
  const [book, setBook] = useState(0)
  useEffect(() => setBook(0), [active, id])
  const toast = useToast()

  const load = useCallback(
    async (signal?: AbortSignal) => {
      if (!id) return
      try {
        const next = await api.storyboard(id, signal)
        setSb(next)
        setLoadError(null)
      } catch (err) {
        if (signal?.aborted) return
        if (err instanceof ApiError && err.status === 404) {
          toast(tr('image.storyboard.page.gone'))
          onOpen(null, true)
          return
        }
        setLoadError(errorText(err))
      }
    },
    [id, onOpen, toast],
  )

  useEffect(() => {
    setSb((s) => (s && s.id === id ? s : null))
    setLoadError(null)
    if (!active || !id) return
    const ctrl = new AbortController()
    void load(ctrl.signal)
    return () => ctrl.abort()
  }, [active, id, load])

  // the page took the main area: focus its heading, like a new page
  useEffect(() => {
    if (active) requestAnimationFrame(() => headingRef.current?.focus({ preventScroll: true }))
  }, [active, id])

  // a shot finished or failed: reload (images, states); server events about planning too
  const { subscribeJobTransitions } = useStudio()
  useEffect(() => {
    if (!active || !id) return
    const off = subscribeJobTransitions((t) => {
      if (t.job.storyboard_id === id) void load()
    })
    const on = (e: Event) => {
      const d = (e as CustomEvent).detail as { id?: string } | undefined
      if (!d?.id || d.id === id) void load()
    }
    window.addEventListener(STORYBOARD_EVENT, on)
    return () => {
      off()
      window.removeEventListener(STORYBOARD_EVENT, on)
    }
  }, [active, id, load, subscribeJobTransitions])

  const title = id ? (sb?.titel ?? t('image.storyboard.page.storyboard')) : t('image.storyboard.nav.new')
  return (
    <main className="pane settings sb-page" aria-label={title} hidden={!active || undefined}>
      <header className="pane-head">
        {showMenuButton && (
          <IconButton
            label={t('common.a11y.openSidebar')}
            onClick={onOpenDrawer}
            className="pane-head__menu"
            aria-expanded={drawerOpen}
            aria-controls="sidebar"
          >
            <Menu width={20} height={20} strokeWidth={1.75} aria-hidden />
          </IconButton>
        )}
        <h1 className="pane-head__title" ref={headingRef} tabIndex={-1}>
          {title}
        </h1>
        {sb && <StoryboardMenu sb={sb} onChanged={setSb} onDeleted={() => onOpen(null, true)} />}
      </header>
      <div className="settings__scroll">
        <div className={cx('sb-body', sb && sb.shots.length > 0 && 'sb-body--wide')}>
          {!id && active && (
            <NewStoryboard
              onCreated={(made) => {
                setSb(made)
                storyboardsChanged()
                onOpen(made.id, true)
              }}
            />
          )}
          {id && !sb && !loadError && (
            <p className="settings__loading">
              <Spinner size={16} /> {t('image.storyboard.page.loading')}
            </p>
          )}
          {id && loadError && <ErrorNote onRetry={() => void load()}>{loadError}</ErrorNote>}
          {id && sb && sb.id === id && <StoryboardView sb={sb} onChange={setSb} reload={load} onPrint={() => setBook((b) => b + 1)} />}
        </div>
      </div>
      {active && id && sb && sb.id === id && book > 0 && <Book key={book} sb={sb} />}
    </main>
  )
}

/** The story on paper, one scene on each page. It stays until the page is left: a Mac asks for its pages while the print dialog is open. */
function Book({ sb }: { sb: Storyboard }) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    let gone = false
    void Promise.all([...ref.current!.querySelectorAll('img')].map((img) => img.decode().catch(() => undefined))).then(() => {
      if (!gone) window.print()
    })
    return () => {
      gone = true
    }
  }, [])
  return createPortal(
    <div className={cx('sb-book', sb.width > sb.height && 'sb-book--wide')} ref={ref} aria-hidden>
      <h1 className="sb-book__cover">{sb.titel}</h1>
      {sb.shots.map((s) => (
        <figure className="sb-book__page" key={s.id}>
          {s.image && <img src={imageUrl(s.image)} alt="" />}
          <figcaption>
            {s.titel && <h2>{s.titel}</h2>}
            {s.beschreibung && <p>{s.beschreibung}</p>}
          </figcaption>
        </figure>
      ))}
    </div>,
    document.body,
  )
}

function StoryboardMenu({ sb, onChanged, onDeleted }: { sb: Storyboard; onChanged: (sb: Storyboard) => void; onDeleted: () => void }) {
  const t = useT()
  const toast = useToast()
  const [ask, setAsk] = useState<'delete' | 'replan' | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const planning = sb.state === 'plant' || sb.planning
  const items: MenuEntry[] = [
    {
      key: 'replan',
      label: t('image.storyboard.menu.replan'),
      icon: <WandSparkles width={15} height={15} strokeWidth={1.75} aria-hidden />,
      disabled: planning,
      onSelect: () => setAsk('replan'),
    },
    {
      key: 'delete',
      label: t('image.storyboard.menu.delete'),
      icon: <Trash2 width={15} height={15} strokeWidth={1.75} aria-hidden />,
      danger: true,
      separated: true,
      onSelect: () => setAsk('delete'),
    },
  ]
  const confirm = async () => {
    setBusy(true)
    setError(null)
    try {
      if (ask === 'delete') {
        await api.deleteStoryboard(sb.id)
        storyboardsChanged()
        toast(t('image.storyboard.menu.deleted', { title: sb.titel }))
        setAsk(null)
        onDeleted()
      } else if (ask === 'replan') {
        onChanged(await api.replanStoryboard(sb.id))
        storyboardsChanged()
        setAsk(null)
      }
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      <MenuButton label={t('image.storyboard.menu.actions')} className="icon-btn icon-btn--md" items={items}>
        <EllipsisIcon />
      </MenuButton>
      <ConfirmDialog
        open={!!ask}
        title={ask === 'delete' ? t('image.storyboard.menu.deleteTitle') : t('image.storyboard.menu.replanTitle')}
        confirmLabel={ask === 'delete' ? t('image.storyboard.menu.deleteConfirm') : t('image.storyboard.menu.replanConfirm')}
        danger={ask === 'delete'}
        busy={busy}
        error={error}
        onCancel={() => {
          setAsk(null)
          setError(null)
        }}
        onConfirm={confirm}
      >
        <p>
          {ask === 'delete'
            ? t('image.storyboard.menu.deleteText', { title: sb.titel })
            : t('image.storyboard.menu.replanText')}
        </p>
      </ConfirmDialog>
    </>
  )
}

function EllipsisIcon() {
  return (
    <svg width={18} height={18} viewBox="0 0 24 24" fill="currentColor" aria-hidden>
      <circle cx="5" cy="12" r="1.6" />
      <circle cx="12" cy="12" r="1.6" />
      <circle cx="19" cy="12" r="1.6" />
    </svg>
  )
}

function NewStoryboard({ onCreated }: { onCreated: (sb: Storyboard) => void }) {
  const t = useT()
  const { connection, status } = useStudio()
  const { list } = useStoryboards()
  const figures = useFiguren(true).list ?? []
  const [story, setStory] = useDraft('storyboard')
  const [count, setCount] = useState(6)
  const [format, setFormat] = useState<string>('breit')
  const [stil, setStil] = useDraft('storyboard.style')
  const [ownStyle, setOwnStyle] = useState(() => !!stil && !STYLES.some((st) => st.fragment === stil))
  const [sameSeed, setSameSeed] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const storyRef = useRef<HTMLTextAreaElement>(null)
  const ownRef = useRef<HTMLInputElement>(null)
  const ids = {
    story: useId(),
    count: useId(),
    format: useId(),
    stil: useId(),
    own: useId(),
    hint: useId(),
  }
  const noChat = !!status?.models?.needs_setup && !status.models.active_chat
  const ok = story.trim().length > 0 && story.length <= 6000
  const [figuresBefore, figuresAfter = ''] = t('image.storyboard.create.figures', { code: '\u0000' }).split('\u0000')
  const known = STYLES.find((st) => st.fragment === stil)

  const submit = async () => {
    if (!ok || busy || noChat) return
    setBusy(true)
    setError(null)
    try {
      const made = await api.createStoryboard({
        geschichte: story.trim(),
        anzahl: count,
        format,
        stil: stil.trim() || undefined,
        seed_modus: sameSeed ? 'gleich' : 'zufall',
      })
      setStory('')
      setStil('')
      onCreated(made)
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <form
      className="sb-new"
      onSubmit={(e) => {
        e.preventDefault()
        void submit()
      }}
    >
      <p className="sb-lead">{t('image.storyboard.create.lead')}</p>
      {list?.length === 0 && (
        <StartSteps
          label={t('image.mode.start.how')}
          steps={[t('image.storyboard.create.step1'), t('image.storyboard.create.step2'), t('image.storyboard.create.step3')]}
        />
      )}
      {noChat && <StartMissing purpose="chat">{t('image.storyboard.create.noChat')}</StartMissing>}
      <div className="cs-field">
        <label className="field__label" htmlFor={ids.story}>
          {t('image.storyboard.create.story')}
        </label>
        <textarea
          id={ids.story}
          ref={storyRef}
          className="input cs-textarea sb-story"
          value={story}
          rows={6}
          maxLength={6000}
          placeholder={t('image.storyboard.create.storyPlaceholder')}
          aria-describedby={figures.length || story.length > 5000 ? ids.hint : undefined}
          onChange={(e) => setStory(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
              e.preventDefault()
              void submit()
            }
          }}
        />
        {namesPhoto(story, figures) && <PhotoModel />}
        {(figures.length > 0 || story.length > 5000) && (
          <p className="sb-hint" id={ids.hint}>
            {figures.length > 0 && (
              <span>
                {figuresBefore}
                <code>@{figures[0].name}</code>
                {figuresAfter}
              </span>
            )}
            {story.length > 5000 && (
              <span className="sb-hint__count">
                {integer(story.length)} / {integer(6000)}
              </span>
            )}
          </p>
        )}
        {!story.trim() && (
          <StartExamples
            items={[
              { label: t('image.storyboard.create.example1'), text: t('image.storyboard.create.example1Text') },
              { label: t('image.storyboard.create.example2'), text: t('image.storyboard.create.example2Text') },
              { label: t('image.storyboard.create.example3'), text: t('image.storyboard.create.example3Text') },
            ]}
            onPick={(text) => {
              setStory(text)
              storyRef.current?.focus()
            }}
          />
        )}
      </div>
      <div className="sb-new__row sb-new__row--two">
        <div className="cs-field">
          <label className="field__label" htmlFor={ids.count}>
            {t('image.storyboard.create.shots')}
          </label>
          <span className="cs-select-wrap">
            <select id={ids.count} className="input cs-select" value={count} onChange={(e) => setCount(Number(e.target.value))}>
              {SHOT_COUNTS.map((n) => (
                <option key={n} value={n}>
                  {t('image.storyboard.create.shotsOption', { count: n })}
                </option>
              ))}
            </select>
            <ChevronDown width={16} height={16} strokeWidth={1.75} className="cs-select-wrap__chev" aria-hidden />
          </span>
        </div>
        <div className="cs-field">
          <label className="field__label" htmlFor={ids.format}>
            {t('image.storyboard.create.format')}
          </label>
          <span className="cs-select-wrap">
            <select id={ids.format} className="input cs-select" value={format} onChange={(e) => setFormat(e.target.value)}>
              {SB_FORMATS.map((f) => (
                <option key={f} value={f}>
                  {formatLabel(f)}
                </option>
              ))}
            </select>
            <ChevronDown width={16} height={16} strokeWidth={1.75} className="cs-select-wrap__chev" aria-hidden />
          </span>
        </div>
        <div className="cs-field">
          <label className="field__label" htmlFor={ids.stil}>
            {t('image.storyboard.create.style')}
          </label>
          <span className="cs-select-wrap">
            <select
              id={ids.stil}
              className="input cs-select"
              value={ownStyle ? 'own' : (known?.key ?? '')}
              onChange={(e) => {
                const own = e.target.value === 'own'
                setOwnStyle(own)
                setStil(own ? '' : (STYLES.find((st) => st.key === e.target.value)?.fragment ?? ''))
                if (own) requestAnimationFrame(() => ownRef.current?.focus())
              }}
            >
              <option value="">{t('image.storyboard.create.styleNone')}</option>
              {STYLES.map((st) => (
                <option key={st.key} value={st.key}>
                  {styleName(st.fragment)}
                </option>
              ))}
              <option value="own">{t('image.storyboard.create.styleOwn')}</option>
            </select>
            <ChevronDown width={16} height={16} strokeWidth={1.75} className="cs-select-wrap__chev" aria-hidden />
          </span>
        </div>
        {ownStyle && (
          <div className="cs-field sb-new__own">
            <label className="field__label" htmlFor={ids.own}>
              {t('image.storyboard.create.styleOwnLabel')}
            </label>
            <input
              id={ids.own}
              ref={ownRef}
              className="input"
              value={stil}
              maxLength={300}
              placeholder={t('image.storyboard.create.styleOwnPlaceholder')}
              onChange={(e) => setStil(e.target.value)}
            />
          </div>
        )}
      </div>
      <details className="start-more">
        <summary>{t('image.mode.composer.more')}</summary>
        <label className="sb-check">
          <input type="checkbox" checked={sameSeed} onChange={(e) => setSameSeed(e.target.checked)} />
          <span>
            {t('image.storyboard.create.sameSeed')}
            <span className="sb-check__hint">{t('image.storyboard.create.sameSeedHint')}</span>
          </span>
        </label>
      </details>
      {error && <ErrorNote>{error}</ErrorNote>}
      <div className="sb-new__actions">
        <button type="submit" className="btn btn--primary" disabled={!ok || busy || noChat || connection === 'offline'}>
          {busy ? <Spinner size={14} /> : <WandSparkles width={15} height={15} strokeWidth={1.75} aria-hidden />}
          {t('image.storyboard.create.plan')}
        </button>
        <span className="sb-new__note">{t('image.storyboard.create.note')}</span>
      </div>
    </form>
  )
}

/** Live view of the planning run (SSE): waiting, loading, how many shots Qwen has written. */
function usePlanning(sb: Storyboard, reload: () => Promise<void>) {
  const planning = sb.state === 'plant'
  const [phase, setPhase] = useState<{
    kind: 'waiting' | 'loading' | 'writing' | 'start'
    note: string | null
    shots: number
  }>({
    kind: 'start',
    note: null,
    shots: 0,
  })
  useEffect(() => {
    if (!planning) return
    const ctrl = new AbortController()
    let text = ''
    setPhase({ kind: 'start', note: null, shots: 0 })
    getStream(
      `/api/storyboards/${encodeURIComponent(sb.id)}/stream`,
      (ev) => {
        if (ev.event === 'waiting') {
          const d = (ev.data ?? {}) as { reason?: string }
          setPhase((p) => ({ ...p, kind: 'waiting', note: d.reason ?? null }))
        } else if (ev.event === 'loading') setPhase((p) => ({ ...p, kind: 'loading', note: null }))
        else if (ev.event === 'token') {
          text += String((ev.data as { text?: string } | null)?.text ?? '')
          const shots = (text.match(/"prompt"\s*:/g) ?? []).length
          setPhase((p) => (p.kind === 'writing' && p.shots === shots ? p : { kind: 'writing', note: null, shots }))
        }
      },
      ctrl.signal,
      { idleMs: 0 },
    )
      .catch(() => undefined)
      .finally(() => {
        if (!ctrl.signal.aborted) {
          void reload()
          storyboardsChanged()
        }
      })
    return () => ctrl.abort()
  }, [planning, sb.id, reload])
  return phase
}

/** Makes these pictures again, `fresh`: another try of the same description. Without scenes: every picture that is missing. */
type MakePictures = (shots?: StoryboardShot[], fresh?: boolean) => Promise<boolean>

function StoryboardView({ sb, onChange, reload, onPrint }: {
  sb: Storyboard
  onChange: (sb: Storyboard) => void
  reload: () => Promise<void>
  onPrint: () => void
}) {
  const t = useT()
  const toast = useToast()
  const modelName = chatModelName(useStudio().status) ?? t('format.loading.noName')
  const planning = sb.state === 'plant'
  const hasJobs = sb.shots.some((s) => s.job_id || s.image)
  const [tab, setTab] = useState<'liste' | 'bogen'>(hasJobs ? 'bogen' : 'liste')
  const lastId = useRef(sb.id)
  useEffect(() => {
    if (lastId.current !== sb.id) {
      lastId.current = sb.id
      setTab(sb.shots.some((s) => s.job_id || s.image) ? 'bogen' : 'liste')
    }
  }, [sb])
  const phase = usePlanning(sb, reload)
  const now = useNow(planning, 1000)
  // the shot list saves 700 ms after typing: what still waits is saved first, for the pictures as for the print
  const flushRef = useRef<Flush | null>(null)
  const saved = async () => {
    const problem = await flushRef.current?.()
    if (!problem) return true
    toast(problem === PROMPT_MISSING ? t('image.storyboard.render.saveFirst') : t('image.storyboard.render.saveFailed', { error: problem }), 'error')
    return false
  }
  const title = useRef<HTMLParagraphElement>(null)
  const make: MakePictures = async (shots, fresh = false) => {
    const scene = document.activeElement?.closest<HTMLElement>('.sb-tile, .sb-shot')
    const back = keepFocus(() => (scene?.isConnected ? scene : title.current))
    try {
      if (!(await saved())) return false
      const res = await api.renderStoryboard(sb.id, shots ? { shot_ids: shots.map((s) => s.id), neuer_seed: fresh } : {})
      onChange(res.storyboard)
      storyboardsChanged()
      toast(shots?.length === 1 ? t('image.storyboard.tile.rerolling', { n: shots[0].nummer }) : t('image.storyboard.render.queued', { count: res.gestartet }))
      return true
    } catch (err) {
      toast(errorText(err), 'error')
      return false
    } finally {
      back()
    }
  }
  const startedAt = useRef(Date.now())
  useEffect(() => {
    if (planning) startedAt.current = Date.now()
  }, [planning])

  if (planning) {
    const secs = Math.max(0, Math.round((now - startedAt.current) / 1000))
    // for the screen reader: only phase changes, not the seconds counter
    const shotNow = Math.min(sb.anzahl, phase.shots + (phase.shots < sb.anzahl ? 1 : 0))
    const spoken =
      phase.kind === 'waiting'
        ? t('image.storyboard.planning.waiting')
        : phase.kind === 'loading'
          ? t('image.storyboard.planning.loading', { name: modelName })
          : phase.kind === 'writing'
            ? t('image.storyboard.planning.shotOf', { n: shotNow, total: sb.anzahl })
            : t('image.storyboard.planning.starting')
    const line =
      phase.kind === 'waiting'
        ? (phase.note ?? t('image.storyboard.planning.waitingLine'))
        : phase.kind === 'loading'
          ? t('image.storyboard.planning.loadingLine', { name: modelName, seconds: secs })
          : phase.kind === 'writing'
            ? t('image.storyboard.planning.shotOfLine', { n: shotNow, total: sb.anzahl })
            : t('image.storyboard.planning.startingLine')
    return (
      <div className="sb-planning">
        <span className="sr-only" role="status">
          {spoken}
        </span>
        <div className="sb-planning__status">
          <Spinner size={18} />
          <div>
            <p className="sb-planning__title">{t('image.storyboard.planning.title', { count: sb.anzahl })}</p>
            <p className="sb-planning__line">{line}</p>
          </div>
          <button
            type="button"
            className="btn btn--secondary btn--sm"
            onClick={async () => {
              try {
                onChange(await api.stopStoryboard(sb.id))
              } catch {
                void reload()
              }
            }}
          >
            <Square width={12} height={12} fill="currentColor" aria-hidden />
            {t('image.storyboard.planning.stop')}
          </button>
        </div>
        <div className="sb-planning__ticks" aria-hidden>
          {Array.from({ length: sb.anzahl }, (_, i) => (
            <span key={i} className={cx(i < phase.shots && 'is-done')} />
          ))}
        </div>
        <details className="sb-story-peek">
          <summary>{t('image.storyboard.planning.story')}</summary>
          <p>{sb.geschichte}</p>
        </details>
      </div>
    )
  }

  if (!sb.shots.length) {
    return (
      <div className="sb-planning">
        <ErrorNote
          retryLabel={t('image.storyboard.planning.replan')}
          onRetry={async () => {
            try {
              onChange(await api.replanStoryboard(sb.id))
              storyboardsChanged()
            } catch {
              void reload()
            }
          }}
        >
          {sb.error ?? t('image.storyboard.planning.noShots')}
        </ErrorNote>
        <details className="sb-story-peek" open>
          <summary>{t('image.storyboard.planning.story')}</summary>
          <p>{sb.geschichte}</p>
        </details>
      </div>
    )
  }

  return (
    <div className="sb-view">
      {sb.error && <ErrorNote>{sb.error}</ErrorNote>}
      <RenderBar
        sb={sb}
        make={make}
        inSheet={tab === 'bogen'}
        onRendered={() => setTab('bogen')}
        onPrint={() => void saved().then((ok) => ok && onPrint())}
        titleRef={title}
      />
      <div className="sb-tabs">
        <Segmented
          name={`sb-tab-${sb.id}`}
          label={t('image.storyboard.view.label')}
          size="sm"
          value={tab}
          onChange={setTab}
          options={[
            {
              value: 'liste',
              label: (
                <span className="sb-tab">
                  <ListOrdered width={14} height={14} strokeWidth={1.75} aria-hidden /> {t('image.storyboard.view.list')}
                </span>
              ),
            },
            {
              value: 'bogen',
              label: (
                <span className="sb-tab">
                  <LayoutGrid width={14} height={14} strokeWidth={1.75} aria-hidden /> {t('image.storyboard.view.sheet')}
                </span>
              ),
            },
          ]}
        />
        <span className="sb-tabs__meta">
          {formatLabel(sb.format)}
          {sb.stil ? ` · ${styleName(sb.stil)}` : ''}
        </span>
      </div>
      {tab === 'liste' ? <ShotEditor sb={sb} onChange={onChange} flushRef={flushRef} make={make} /> : <ContactSheet sb={sb} make={make} />}
    </div>
  )
}

/** The description was changed after the picture was made. */
function Outdated({ shot, make }: { shot: StoryboardShot; make: MakePictures }) {
  const t = useT()
  const [busy, setBusy] = useState(false)
  if (!shot.veraltet) return null
  return (
    <p className="sb-outdated">
      {t('image.storyboard.tile.outdated')}{' '}
      <button type="button" className="link-btn" disabled={busy} aria-label={t('image.storyboard.tile.reroll', { n: shot.nummer })}
        onClick={async () => {
          setBusy(true)
          await make([shot])
          setBusy(false)
        }}>
        {t('image.storyboard.tile.remake')}
      </button>
    </p>
  )
}

function RenderBar({ sb, make, inSheet, onRendered, onPrint, titleRef }: {
  sb: Storyboard
  make: MakePictures
  /** The pictures are in view, with their round arrow. */
  inSheet: boolean
  onRendered: () => void
  onPrint: () => void
  titleRef: React.Ref<HTMLParagraphElement>
}) {
  const t = useT()
  const mayPrint = useCopyAllowed()
  const { jobs, status } = useStudio()
  const [busy, setBusy] = useState(false)
  const live = (s: StoryboardShot) => lastTry(jobs, s.job_id)?.job.state ?? s.state
  const running = sb.shots.filter((s) => ACTIVE.has(String(live(s)))).length
  const open = sb.shots.filter((s) => !s.image && !ACTIVE.has(String(live(s))))
  const missing = open.length
  const figures = useFiguren(true).list
  const seconds = open.reduce((sum, s) => sum + expectedSeconds(sb.width, sb.height, status, namesPhoto(s.prompt, figures)), 0)
  const done = sb.shots.filter((s) => s.image).length
  const outdated = missing > 0 ? [] : sb.shots.filter((s) => s.veraltet && !ACTIVE.has(String(live(s))))
  const all = sb.shots.length
  const first = done === 0 && running === 0
  // pictures cannot be made here yet: the Models page solves it (or nothing does on this computer)
  const noImages = missing > 0 && fixableOnModelsPage(status?.features?.images)
  const pictures = sb.shots.flatMap((s) => (s.image ? [{ id: s.image.id, url: imageUrl(s.image) }] : []))
  const render = async (shots?: StoryboardShot[]) => {
    setBusy(true)
    if (await make(shots)) onRendered()
    setBusy(false)
  }
  if (noImages && running === 0) return <StartMissing purpose="image">{t('image.storyboard.render.noModel')}</StartMissing>
  return (
    <div className="sb-render">
      <div className="sb-render__text">
        <p className="sb-render__title" ref={titleRef} tabIndex={-1}>
          {running > 0
            ? t('image.storyboard.render.progress', { done, all, running })
            : done === all
              ? t('image.storyboard.render.sheetDone', { count: all })
              : first
                ? t('image.storyboard.render.ready', { count: all })
                : t('image.storyboard.render.doneOf', { done, all })}
        </p>
        <p className="sb-render__hint">
          {missing > 0
            ? `${t(missing === all ? 'image.storyboard.render.allShots' : 'image.storyboard.render.missingShots', {
                count: missing,
                time: approx(seconds),
              })}${status?.llm && status.llm.state !== 'unloaded' ? t('image.storyboard.render.unloadQwen') : ''}`
            : running > 0
              ? t('image.storyboard.render.running')
              : outdated.length > 0
                ? t('image.storyboard.render.outdated', { count: outdated.length })
                : t(inSheet ? 'image.storyboard.render.doneHint' : 'image.storyboard.render.doneHintScenes')}
        </p>
        {(open.some((s) => namesPhoto(s.prompt, figures)) || sb.shots.some((s) => s.image?.references_ignored)) && <PhotoModel />}
      </div>
      <div className="sb-render__actions">
        {pictures.length > 1 && canRender(status) && (
          <button type="button" className="btn btn--secondary" onClick={() => newVideo({ film: pictures, way: 'film' })}>
            <Clapperboard width={15} height={15} strokeWidth={1.75} aria-hidden />
            {t('image.gallery.film')}
          </button>
        )}
        {mayPrint && pictures.length > 0 && running === 0 && (
          <button type="button" className="btn btn--secondary" onClick={onPrint}>
            <Printer width={15} height={15} strokeWidth={1.75} aria-hidden />
            {t('image.storyboard.render.print')}
          </button>
        )}
        {outdated.length > 0 && (
          <button type="button" className="btn btn--primary" onClick={() => void render(outdated)} disabled={busy}>
            {busy ? <Spinner size={14} /> : <RotateCw width={15} height={15} strokeWidth={1.75} aria-hidden />}
            {t('image.storyboard.render.remake', { count: outdated.length })}
          </button>
        )}
        {missing > 0 && (
          <button type="button" className="btn btn--primary" onClick={() => void render()} disabled={busy}>
            {busy ? <Spinner size={14} /> : <WandSparkles width={15} height={15} strokeWidth={1.75} aria-hidden />}
            {first
              ? t('image.storyboard.render.renderAll', { count: missing })
              : t('image.storyboard.render.renderMissing', { count: missing })}
          </button>
        )}
      </div>
    </div>
  )
}

/** Marker for "a saved shot lost its prompt": the field itself says so, the status line does not repeat it. */
const PROMPT_MISSING = 'prompt-missing'
/** Saves what is still pending. What came in the way, if it could not be saved: then nothing is made from it. */
type Flush = () => Promise<string | null>

function ShotEditor({
  sb,
  onChange,
  flushRef,
  make,
}: {
  sb: Storyboard
  onChange: (sb: Storyboard) => void
  flushRef: React.MutableRefObject<Flush | null>
  make: MakePictures
}) {
  const t = useT()
  const [drafts, setDrafts] = useState<ShotDraft[]>(() => toDrafts(sb.shots))
  const [state, setState] = useState<'idle' | 'saving' | 'saved' | 'error'>('idle')
  const [error, setError] = useState<string | null>(null)
  const timer = useRef<number | undefined>(undefined)
  const pending = useRef<ShotDraft[] | null>(null)
  const inflight = useRef<Promise<string | null> | null>(null)
  const listRef = useRef<HTMLOListElement>(null)
  const [announce, setAnnounce] = useState('')
  const toast = useToast()
  // prompts the owner left empty (blur): only those show the error
  const [touched, setTouched] = useState<Set<string>>(() => new Set())

  // the server copy changed (job states, reload) and nothing is pending: follow it,
  // keeping new rows that are not saved yet (no id, prompt still empty)
  useEffect(() => {
    if (pending.current) return
    setDrafts((d) => {
      const saved = d.filter((x) => x.id)
      if (sameShots(saved, sb.shots)) return d
      return [...toDrafts(sb.shots), ...d.filter((x) => !x.id)]
    })
  }, [sb.shots])

  const save = useCallback(
    async (next: ShotDraft[]): Promise<string | null> => {
      // a new row without a prompt is not sent yet; a saved shot cannot lose its prompt
      if (next.some((d) => d.id && !d.prompt.trim())) {
        setState('error')
        setError(PROMPT_MISSING)
        return PROMPT_MISSING
      }
      const sent = next.filter((d) => d.id || d.prompt.trim())
      setState('saving')
      const run = (async () => {
        try {
          const res = await api.patchStoryboard(sb.id, {
            shots: sent.map((d) => ({
              id: d.id,
              titel: d.titel,
              beschreibung: d.beschreibung,
              prompt: d.prompt,
            })),
          })
          if (pending.current === next) pending.current = null
          // new shots got their id: match by the row key (rows may have moved meanwhile)
          const idFor = new Map(sent.map((d, i) => [d.key, res.shots[i]?.id]))
          setDrafts((cur) => cur.map((d) => (d.id || !idFor.get(d.key) ? d : { ...d, id: idFor.get(d.key) })))
          onChange(res)
          setState('saved')
          setError(null)
          return null
        } catch (err) {
          setState('error')
          setError(errorText(err))
          return errorText(err)
        }
      })()
      inflight.current = run
      try {
        return await run
      } finally {
        if (inflight.current === run) inflight.current = null
      }
    },
    [sb.id, onChange],
  )

  // "Render all": save now what waits for the 700 ms timer (or is on its way)
  useEffect(() => {
    flushRef.current = async () => {
      window.clearTimeout(timer.current)
      const problem = await inflight.current
      if (problem) return problem
      return pending.current ? save(pending.current) : null
    }
    return () => {
      flushRef.current = null
    }
  }, [flushRef, save])

  const change = (next: ShotDraft[], now = false) => {
    setDrafts(next)
    pending.current = next
    setState('idle')
    window.clearTimeout(timer.current)
    if (now) void save(next)
    else timer.current = window.setTimeout(() => void save(next), 700)
  }
  // leaving the page saves what is still pending
  useEffect(
    () => () => {
      window.clearTimeout(timer.current)
      if (pending.current) void save(pending.current)
    },
    [save],
  )

  const move = (i: number, dir: -1 | 1) => {
    const j = i + dir
    if (j < 0 || j >= drafts.length) return
    const next = [...drafts]
    ;[next[i], next[j]] = [next[j], next[i]]
    change(next, true)
    setAnnounce(t('image.storyboard.editor.moved', { from: i + 1, to: j + 1 }))
    requestAnimationFrame(() => {
      const row = listRef.current?.querySelectorAll<HTMLElement>('.sb-shot')[j]
      const btn = row?.querySelector<HTMLElement>(dir < 0 ? '[data-move="up"]' : '[data-move="down"]')
      ;(btn && !btn.hasAttribute('disabled') ? btn : row?.querySelector<HTMLElement>('[data-move]'))?.focus()
    })
  }
  const remove = (i: number) => {
    const prev = drafts
    const next = drafts.filter((_, k) => k !== i)
    change(next, true)
    // saved at once, so the way back is the toast (it is announced, no extra status)
    toast(t('image.storyboard.editor.removed', { n: i + 1 }), 'neutral', {
      label: t('common.action.undo'),
      onClick: () => change(prev, true),
    })
    requestAnimationFrame(() => {
      const items = listRef.current?.querySelectorAll<HTMLElement>('.sb-shot textarea')
      items?.[Math.min(i, (items?.length ?? 1) - 1)]?.focus()
    })
  }
  const add = () => {
    const next = [...drafts, { key: `n${++shotKey}`, titel: '', beschreibung: '', prompt: '' }]
    // not sent until it has a prompt; reloads (job events) keep it (see the sync effect above)
    setDrafts(next)
    requestAnimationFrame(() => {
      const items = listRef.current?.querySelectorAll<HTMLElement>('.sb-shot__title')
      items?.[items.length - 1]?.focus()
    })
  }

  // for a moment after typing, after a failed save, and as long as a new shot has no prompt
  useUnsaved(drafts.some((d) => !d.id && !!(d.titel || d.beschreibung || d.prompt)) || !sameShots(drafts.filter((d) => d.id), sb.shots))

  const byId = useMemo(() => new Map(sb.shots.map((s) => [s.id, s])), [sb.shots])
  const missingAt = drafts.findIndex((d) => !d.prompt.trim() && touched.has(d.key))
  const missingShown = missingAt >= 0
  return (
    <div className="sb-editor">
      <p className="sb-editor__note">{t('image.storyboard.editor.note')}</p>
      <ol className="sb-shots" ref={listRef}>
        {drafts.map((d, i) => {
          const shot = d.id ? byId.get(d.id) : undefined
          return (
            <li key={d.key} className="sb-shot" tabIndex={-1}>
              <div className="sb-shot__thumb" style={{ aspectRatio: `${sb.width} / ${sb.height}` }}>
                {shot?.image ? (
                  <button
                    type="button"
                    className="sb-shot__open"
                    onClick={() => openImage(shot.image!.id)}
                    aria-label={t('image.storyboard.editor.view', { n: i + 1 })}
                  >
                    <img src={shot.image.thumb_url ?? shot.image.url} alt="" loading="lazy" />
                  </button>
                ) : (
                  <span className="sb-shot__num" aria-hidden>
                    {i + 1}
                  </span>
                )}
              </div>
              <div className="sb-shot__fields">
                <div className="sb-shot__top">
                  <span className="sb-shot__label">{t('image.storyboard.editor.shot', { n: i + 1 })}</span>
                  <input
                    className="input sb-shot__title"
                    value={d.titel}
                    maxLength={60}
                    placeholder={t('image.storyboard.editor.titlePlaceholder')}
                    aria-label={t('image.storyboard.editor.titleLabel', { n: i + 1 })}
                    onChange={(e) => change(drafts.map((x, k) => (k === i ? { ...x, titel: e.target.value } : x)))}
                  />
                  <span className="sb-shot__tools">
                    <IconButton label={t('image.storyboard.editor.up', { n: i + 1 })} size="sm" data-move="up" disabled={i === 0} onClick={() => move(i, -1)}>
                      <ArrowUp width={15} height={15} strokeWidth={1.75} aria-hidden />
                    </IconButton>
                    <IconButton
                      label={t('image.storyboard.editor.down', { n: i + 1 })}
                      size="sm"
                      data-move="down"
                      disabled={i === drafts.length - 1}
                      onClick={() => move(i, 1)}
                    >
                      <ArrowDown width={15} height={15} strokeWidth={1.75} aria-hidden />
                    </IconButton>
                    <IconButton label={t('image.storyboard.editor.remove', { n: i + 1 })} size="sm" disabled={drafts.length <= 1} onClick={() => remove(i)}>
                      <Trash2 width={15} height={15} strokeWidth={1.75} aria-hidden />
                    </IconButton>
                  </span>
                </div>
                <label className="field__label sb-shot__flabel" htmlFor={`sbshot-${d.key}-prompt`}>
                  {t('image.storyboard.editor.prompt')}
                </label>
                <textarea
                  id={`sbshot-${d.key}-prompt`}
                  className={cx('input cs-textarea sb-shot__prompt', !d.prompt.trim() && touched.has(d.key) && 'is-invalid')}
                  aria-invalid={!d.prompt.trim() && touched.has(d.key) ? true : undefined}
                  aria-describedby={!d.prompt.trim() && touched.has(d.key) ? `sbshot-${d.key}-err` : undefined}
                  onBlur={() => {
                    if (!d.prompt.trim()) setTouched((s) => (s.has(d.key) ? s : new Set(s).add(d.key)))
                  }}
                  spellCheck={false}
                  rows={3}
                  value={d.prompt}
                  maxLength={2000}
                  placeholder={t('image.storyboard.editor.promptPlaceholder')}
                  onChange={(e) => change(drafts.map((x, k) => (k === i ? { ...x, prompt: e.target.value } : x)))}
                />
                {!d.prompt.trim() && touched.has(d.key) && (
                  <p id={`sbshot-${d.key}-err`} className="field__error">
                    {t('image.storyboard.editor.promptMissing', { n: i + 1 })}
                  </p>
                )}
                {shot && <Outdated shot={shot} make={make} />}
                <label className="field__label sb-shot__flabel" htmlFor={`sbshot-${d.key}-desc`}>
                  {t('image.storyboard.editor.desc')}
                </label>
                <input
                  id={`sbshot-${d.key}-desc`}
                  className="input sb-shot__desc"
                  value={d.beschreibung}
                  maxLength={300}
                  placeholder={t('image.storyboard.editor.descPlaceholder')}
                  onChange={(e) => change(drafts.map((x, k) => (k === i ? { ...x, beschreibung: e.target.value } : x)))}
                />
              </div>
            </li>
          )
        })}
      </ol>
      <div className="sb-editor__foot">
        <button type="button" className="btn btn--secondary btn--sm" onClick={add} disabled={drafts.length >= 12}>
          <Plus width={15} height={15} strokeWidth={1.75} aria-hidden />
          {t('image.storyboard.editor.add')}
        </button>
        <span className={cx('sb-save', (missingShown || (state === 'error' && error !== PROMPT_MISSING)) && 'is-err')} role="status">
          {missingShown
            ? t('image.storyboard.editor.stillMissing', { n: missingAt + 1 })
            : state === 'saving'
              ? t('image.storyboard.editor.saving')
              : state === 'saved'
                ? t('image.storyboard.editor.saved')
                : state === 'error' && error !== PROMPT_MISSING
                  ? error
                  : ''}
        </span>
      </div>
      <span className="sr-only" aria-live="polite">
        {announce}
      </span>
    </div>
  )
}

function ContactSheet({ sb, make }: { sb: Storyboard; make: MakePictures }) {
  const wide = sb.width / sb.height >= 1.6
  return (
    <ol className={cx('sb-sheet', wide && 'sb-sheet--wide', sb.height > sb.width && 'sb-sheet--tall')}>
      {sb.shots.map((s) => (
        <li key={s.id}>
          <SheetTile sb={sb} shot={s} make={make} />
        </li>
      ))}
    </ol>
  )
}

function SheetTile({ sb, shot, make }: { sb: Storyboard; shot: StoryboardShot; make: MakePictures }) {
  const t = useT()
  const { job, at } = useLiveJob(shot.job_id)
  const state = job?.state ?? shot.state
  const img = useImage(state === 'fertig' ? (job?.image_id ?? shot.image_id) : null, shot.image)
  const now = useNow(!!job && ACTIVE.has(job.state), 1000)
  const [busy, setBusy] = useState(false)

  const rerender = async () => {
    setBusy(true)
    await make([shot], true)
    setBusy(false)
  }

  let body: React.ReactNode
  let line: string | null = null
  let unrendered = false
  if (img) {
    body = (
      <button
        type="button"
        className="sb-tile__open"
        onClick={() => openImage(img.id)}
        aria-label={t('image.storyboard.tile.view', { n: shot.nummer, title: shot.titel })}
      >
        <img src={img.thumb_url ?? img.url} alt="" loading="lazy" draggable={false} />
      </button>
    )
  } else if (job && (job.state === 'druckt' || job.state === 'laedt_modell')) {
    const p = jobProgress(job, at, now)
    line = [progressLine(p), remainingLine(p)].filter(Boolean).join(' · ')
    body = (
      <span className="sb-tile__empty is-run">
        <span className="auftrag__bar" aria-hidden>
          <span style={{ transform: `scaleX(${Math.max(0.02, p.progress)})` }} />
        </span>
      </span>
    )
  } else if (state === 'wartet') {
    line = t('image.storyboard.tile.waiting')
    body = (
      <span className="sb-tile__empty">
        <Hourglass width={18} height={18} strokeWidth={1.75} aria-hidden />
      </span>
    )
  } else if (state === 'fehler' || state === 'abgebrochen' || state === 'weg') {
    line =
      state === 'weg'
        ? t('image.storyboard.tile.inTrash')
        : state === 'abgebrochen'
          ? t('image.storyboard.tile.cancelled')
          : t('image.storyboard.tile.failed')
    body = (
      <span className="sb-tile__empty is-err">
        <ImageOff width={18} height={18} strokeWidth={1.75} aria-hidden />
      </span>
    )
  } else {
    line = t('image.storyboard.tile.notRendered')
    unrendered = true
    body = <span className="sb-tile__empty sb-tile__num">{shot.nummer}</span>
  }

  const titleId = useId()
  const descId = useId()
  return (
    // named by title and description only: the button inside the caption is not part of the name
    <figure className="sb-tile" tabIndex={-1} aria-labelledby={titleId} aria-describedby={shot.beschreibung ? descId : undefined}>
      <div className="sb-tile__frame" style={{ aspectRatio: `${sb.width} / ${sb.height}` }}>
        {body}
        {!unrendered && (
          <span className="sb-tile__badge" aria-hidden>
            {shot.nummer}
          </span>
        )}
      </div>
      <figcaption className="sb-tile__cap">
        <span className="sb-tile__head">
          <span className="sb-tile__title" id={titleId}>
            {shot.titel || t('image.storyboard.tile.shot', { n: shot.nummer })}
          </span>
          <IconButton
            label={t('image.storyboard.tile.reroll', { n: shot.nummer })}
            title={t('image.storyboard.tile.rerollHint')}
            size="sm"
            className="sb-tile__menu"
            disabled={busy || (!!state && ACTIVE.has(state))}
            onClick={() => void rerender()}
          >
            {busy ? <Spinner size={13} /> : <RotateCw width={15} height={15} strokeWidth={1.75} aria-hidden />}
          </IconButton>
        </span>
        {shot.beschreibung && (
          <span className="sb-tile__desc" id={descId}>
            {shot.beschreibung}
          </span>
        )}
        <span className={cx('sb-tile__meta', (state === 'fehler' || state === 'weg') && 'is-err')}>
          {line ?? job?.sheet ?? shot.sheet ?? ''}
          {!line && img && chatDate(img.created_at) ? ` · ${chatDate(img.created_at)}` : ''}
        </span>
        {shot.error && state === 'fehler' && <span className="sb-tile__err">{shot.error}</span>}
        {img && <Outdated shot={shot} make={make} />}
      </figcaption>
    </figure>
  )
}
