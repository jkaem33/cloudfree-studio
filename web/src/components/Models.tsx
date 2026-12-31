import { useCallback, useEffect, useId, useMemo, useRef, useState, type FocusEvent, type ReactNode } from 'react'
import { AudioLines, BookOpenText, ChevronLeft, CircleCheck, Clapperboard, Cpu, Download, ExternalLink, ImageIcon, Menu, MessageSquare, ShieldCheck, SlidersHorizontal, Star, TriangleAlert, type LucideIcon } from 'lucide-react'
import { request, ApiError } from '../api/client'
import { modelsApi, type Compatibility, type HubResults, type HubFile, type Hardware, type Model, type ModelLicense, type ModelList } from '../api/models'
import { errorText, useStudio } from '../state/studio'
import { MODELS_PAGE_EVENT, SETUP_EVENT, takePurpose, useModelList } from '../state/models'
import { newVideo } from '../state/videos'
import { MODEL_PURPOSES, type ModelPurpose } from '../lib/modelPurpose'
import { matchScore } from '../lib/palette'
import {
  LOW_DISK_BYTES,
  actionsFor,
  backendText,
  fitReason,
  heldBack,
  modelWords,
  runsHere,
  fitTone,
  formatBytes,
  formatMemory,
  formatPercent,
  formatRam,
  graphicsCard,
  groupModels,
  groupOf,
  showsFirst,
  catalogMatches,
  hubRepository,
  isBusy,
  jobErrorText,
  jobFraction,
  lacksSpace,
  licenseName,
  licenseNotice,
  memoryNeed,
  progressLine,
  purposeState,
  roleText,
  stateLabel,
  stateTone,
  suggestedModels,
  type ActionId,
  type GroupId,
} from '../lib/models'
import { engineGroupTitle, engineGroups } from '../lib/platform'
import { FileField } from './FileField'
import { LicenseDialog } from './LicenseDialog'
import { ConfirmDialog, ErrorNote, IconButton, Spinner, cx, useAnnounce, useToast } from './ui'
import { formatList, t as translate, useLang, useT } from '../i18n'
import '../styles/models.css'

/**
 * Models (/models): the in-app model manager. Lists the catalog for this computer by what a person
 * wants to do, the recommended one first and the rest folded; downloads (pause, resume, cancel),
 * checks against the catalog's sha256, moves models to the Trash and switches the chat model.
 * The network is only used for a download the person clicks (SPEC.md "Model manager").
 */
export function ModelsPage({
  active,
  showMenuButton,
  onOpenDrawer,
  drawerOpen,
  from,
  onBack,
}: {
  active: boolean
  showMenuButton: boolean
  onOpenDrawer: (e?: React.MouseEvent) => void
  drawerOpen?: boolean
  /** Where the person came from; unknown after a bookmark. */
  from?: 'settings' | 'page'
  onBack: () => void
}) {
  const tr = useT()
  const { connection } = useStudio()
  const { list, error, reload, replace } = useModelList(active)
  const [hw, setHw] = useState<Hardware | null>(null)
  const [hwFailed, setHwFailed] = useState(false)
  const headingRef = useRef<HTMLHeadingElement>(null)
  // "Open models" from the video area or another place starts at what is needed there
  const [goal, setGoal] = useState<ModelPurpose | null>(null)
  useEffect(() => {
    const on = () => setGoal(takePurpose())
    window.addEventListener(MODELS_PAGE_EVENT, on)
    return () => window.removeEventListener(MODELS_PAGE_EVENT, on)
  }, [])

  useEffect(() => {
    if (active) requestAnimationFrame(() => headingRef.current?.focus({ preventScroll: true }))
  }, [active])

  useEffect(() => {
    if (!active || connection === 'offline') return
    let cancelled = false
    modelsApi
      .hardware()
      .then((h) => {
        if (!cancelled) {
          setHw(h)
          setHwFailed(false)
        }
      })
      .catch(() => !cancelled && setHwFailed(true))
    return () => {
      cancelled = true
    }
  }, [active, connection])

  return (
    <main className="pane settings mm" aria-label={tr('models.page.title')} hidden={!active || undefined}>
      <header className="pane-head">
        {showMenuButton && (
          <IconButton
            label={tr('common.a11y.openSidebar')}
            onClick={onOpenDrawer}
            className="pane-head__menu"
            aria-expanded={drawerOpen}
            aria-controls="sidebar"
          >
            <Menu width={20} height={20} strokeWidth={1.75} aria-hidden />
          </IconButton>
        )}
        <button type="button" className="btn btn--ghost btn--sm mm-back" onClick={onBack} aria-label={tr(`models.page.back.${from ?? 'chat'}Label`)}>
          <ChevronLeft width={16} height={16} strokeWidth={1.75} aria-hidden />
          {tr(`models.page.back.${from ?? 'chat'}`)}
        </button>
        <h1 className="pane-head__title" ref={headingRef} tabIndex={-1}>
          {tr('models.page.title')}
        </h1>
      </header>
      <div className="settings__scroll">
        <div className="settings__body mm__body">
          <div className="mm__lead">
            <p className="mm__intro">{tr('models.page.intro')}</p>
            <ThisComputer hw={hw} failed={hwFailed} diskFree={list?.disk_free_bytes ?? hw?.disk_free_bytes ?? null} />
          </div>
          {!list && !error && (
            <p className="settings__loading">
              <Spinner size={16} /> {tr('models.page.loading')}
            </p>
          )}
          {!list && error && <ErrorNote onRetry={() => void reload()}>{tr('models.page.loadFailed')} {error}</ErrorNote>}
          {list && <Catalog list={list} hw={hw} replace={replace} reload={reload} goal={active ? goal : null} onGoal={() => setGoal(null)} />}
          <NetworkNote hosts={list?.catalog.hosts ?? null} />
        </div>
      </div>
    </main>
  )
}

function NetworkNote({ hosts }: { hosts: string[] | null }) {
  const tr = useT()
  const status = useStudio().status
  if (status?.enterprise) return <section className="mm-note">
    <ShieldCheck className="mm-note__icon" width={18} height={18} aria-hidden />
    <div><h2 className="mm-note__title">{tr(status.protection?.mode === 'offline' ? 'models.workspace.mode_offline' : 'models.workspace.enterprise')}</h2>
      <p className="mm-note__body">{tr(status.protection?.mode === 'offline' ? 'models.workspace.hint_offline' : 'models.workspace.managedInfo')}</p></div>
  </section>
  const shown = hosts && hosts.length ? hosts : ['huggingface.co', 'github.com', 'static.libnnc.org']
  return (
    <details className="mm-net">
      <summary>
        <ShieldCheck width={16} height={16} strokeWidth={1.75} aria-hidden />
        <span>{tr('models.network.title')}</span>
      </summary>
      <p>{tr('models.network.body', { hosts: formatList(shown) })}</p>
    </details>
  )
}

/** What counts for a model on this computer, in one line. */
function ThisComputer({ hw, failed, diskFree }: { hw: Hardware | null; failed: boolean; diskFree: number | null }) {
  const tr = useT()
  if (!hw) return failed ? <p className="mm-hw">{tr('models.hardware.unknown')}</p> : null
  const gpu = graphicsCard(hw)
  return (
    <p className="mm-hw">
      <Cpu width={15} height={15} strokeWidth={1.75} aria-hidden />
      <span>
        {[
          hw.cpu || hw.gpus[0]?.name || hw.arch,
          tr(hw.unified_memory ? 'models.hardware.unified' : 'models.hardware.memory', { size: formatRam(hw.ram_bytes) }),
          gpu && tr('models.hardware.gpu', { name: gpu.name, size: formatRam(gpu.vram_bytes) }),
          diskFree != null ? tr('models.hardware.free', { size: formatBytes(diskFree) }) : tr('models.hardware.freeUnknown'),
        ].filter(Boolean).join(' · ')}
      </span>
    </p>
  )
}

const PURPOSE_ICON: Record<ModelPurpose, LucideIcon> = { chat: MessageSquare, image: ImageIcon, video: Clapperboard, voice: AudioLines, knowledge: BookOpenText }

/** What Studio can do on this computer already, at one glance; a tile goes to its models. */
function PurposeMap({ models, onGo }: { models: Model[]; onGo: (id: ModelPurpose) => void }) {
  const tr = useT()
  return (
    <ul className="mm-map">
      {MODEL_PURPOSES.filter((id) => models.some((m) => groupOf(m) === id)).map((id) => {
        const Icon = PURPOSE_ICON[id]
        const { state, percent } = purposeState(models, id)
        return (
          <li key={id}>
            <button type="button" className="mm-map__tile" onClick={() => onGo(id)}>
              <Icon width={18} height={18} strokeWidth={1.75} aria-hidden />
              <span className="mm-map__name">{tr(`models.group.${id}`)}</span>
              <span className={cx('mm-map__state', `is-${state}`)}>
                {state === 'ready' && <CircleCheck width={13} height={13} strokeWidth={2} aria-hidden />}
                {state === 'loading' ? tr('models.map.loading', { percent: formatPercent(percent) }) : tr(`models.map.${state}`)}
              </span>
            </button>
          </li>
        )
      })}
    </ul>
  )
}

type Scope = 'all' | 'installed' | 'stars' | 'compare' | 'hub'

type Ask =
  | { kind: 'remove'; model: Model }
  | { kind: 'switch'; model: Model }
  | { kind: 'cancel'; model: Model }
  | { kind: 'license'; model: Model }

function Catalog({ list, hw, replace, reload, goal, onGoal }: {
  list: ModelList
  hw: Hardware | null
  replace: (m: Model) => void
  reload: () => Promise<ModelList | null>
  /** Purpose to show first; `onGoal` once it is shown. */
  goal: ModelPurpose | null
  onGoal: () => void
}) {
  const tr = useT()
  const lang = useLang()
  const toast = useToast()
  const announce = useAnnounce()
  const [pending, setPending] = useState<Record<string, ActionId | 'license'>>({})
  const [rowError, setRowError] = useState<Record<string, string>>({})
  const [ask, setAsk] = useState<Ask | null>(null)
  const [askBusy, setAskBusy] = useState(false)
  const [askError, setAskError] = useState<string | null>(null)
  const byId = new Map(list.models.map((m) => [m.id, m]))
  const activeModel = list.active.chat ? byId.get(list.active.chat) ?? null : null
  const status = useStudio().status
  const managed = status?.enterprise
  const noDrive = status?.models?.drive_missing
  const [scope, setScope] = useState<Scope>('all')
  const noChat = !list.models.some((m) => m.roles.includes('chat') && m.state === 'installed')
  const suggested = useMemo(() => suggestedModels(list.models, lang), [list.models, lang])
  const [showFilters, setShowFilters] = useState(false)
  const [query, setQuery] = useState('')
  /** Looked for in the catalog without a hit: the search on Hugging Face starts with it. */
  const [elsewhere, setElsewhere] = useState('')
  const [maxGB, setMaxGB] = useState('')
  const [goodFit, setGoodFit] = useState(false)
  const [picked, setPicked] = useState(false)
  const [level, setLevel] = useState('')
  const [facets, setFacets] = useState({publisher:'',licenseFilter:'',variantFilter:''})
  const filters = {
    publisher: (m: Model) => hubRepository(m).split('/')[0],
    licenseFilter: (m: Model) => licenseName(m.license.name),
    variantFilter: (m: Model) => m.variant,
  }
  const keys = Object.keys(filters) as (keyof typeof filters)[]
  const [role, setRole] = useState('')
  const [favorites, setFavorites] = useState<string[]>(() => {
    try {
      const ids = JSON.parse(localStorage.getItem('studio.favorites') || '[]')
      return Array.isArray(ids) ? ids : []
    } catch { return [] }
  })
  const chosen = [level, role, maxGB, goodFit, picked, ...Object.values(facets)].filter(Boolean).length
  const clearFilters = () => {
    setLevel(''); setRole(''); setGoodFit(false); setPicked(false); setMaxGB('')
    setFacets({publisher:'',licenseFilter:'',variantFilter:''})
  }
  const [comparison, setComparison] = useState<string[]>([])
  const toggle = (ids: string[], id: string) => ids.includes(id) ? ids.filter(x => x !== id) : [...ids, id]
  const here = (m: Model) => m.install !== 'missing' || m.state !== 'not_installed'
  // favorites and the comparison only show up once there is something in them
  const scopes: [Scope, string, number | null][] = [
    ['all', tr('models.library.all'), null],
    ['installed', tr('models.library.installed'), list.models.filter(here).length],
    ...(favorites.length || scope === 'stars' ? [['stars', tr('models.library.stars'), favorites.length] as [Scope, string, number]] : []),
    ...(comparison.length || scope === 'compare' ? [['compare', tr('models.library.compare'), comparison.length] as [Scope, string, number]] : []),
    ...(managed ? [] : [['hub', tr('models.library.hubTab'), null] as [Scope, string, null]]),
  ]
  const marked = (m: Model) => m.recommended || suggested.includes(m.id)
  const bestHere = (m: Model) => m.fit?.fit === 'good' || m.fit?.reason === 'cpu_small' || (!!m.fit && marked(m))
  const found = list.models.filter(m => {
    if (scope === 'hub') return m.id.startsWith('hf-')
    if (scope === 'compare') return comparison.includes(m.id)
    if (scope === 'stars' && !favorites.includes(m.id)) return false
    if (scope === 'installed' && !here(m)) return false
    if (picked && !m.recommended) return false
    if (level && m.compatibility?.level !== level) return false
    if (goodFit && !bestHere(m)) return false
    if (maxGB && m.size_bytes > Number(maxGB) * 1e9) return false
    if (role && roleText(m) !== role) return false
    if (keys.some(key => facets[key] && filters[key](m) !== facets[key])) return false
    return true
  })
  const index = (m: Model) => [m.name, m.variant, m.source?.repo, m.license.name, m.license.id, m.backend, m.description, roleText(m), modelWords(m),
    m.vision && tr('models.badge.vision')].join(' ')
  const hits = found.filter(m => scope === 'hub' || scope === 'compare' || query === m.id || matchScore(index(m), query) > 0)
  // the heading of a group is no name of a model, but people read it and type it
  const visible = hits.length ? hits : found.filter(m => matchScore(tr(`models.group.${groupOf(m)}`), query) > 0)
  const groups = groupModels(visible)
  // a search or filter shows its hits as one list: nothing hides behind a disclosure then
  const filtering = scope !== 'all' || !!(query.trim() || level || goodFit || picked || maxGB || role) || keys.some(key => facets[key])
  const [openRest, setOpenRest] = useState<readonly GroupId[]>([])
  // rows that stand first. A row only moves up while its disclosure is closed, and never back
  // down: otherwise it would jump away under the pointer and take the focus with it.
  const [first, setFirst] = useState<ReadonlySet<string>>(() => new Set([...suggested, ...list.models.filter(showsFirst).map(m => m.id)]))
  const risen = list.models.filter(m => !first.has(m.id) && showsFirst(m) && !openRest.includes(groupOf(m)))
  if (risen.length) setFirst(new Set([...first, ...risen.map(m => m.id)]))
  const free = list.disk_free_bytes

  // say it when a download or check ends (the bar and its text are not a live region)
  const prev = useRef<Map<string, { state: string; kind: string | null }>>(new Map())
  useEffect(() => {
    const before = prev.current
    const now = new Map(list.models.map((m) => [m.id, { state: m.state as string, kind: m.job?.kind ?? before.get(m.id)?.kind ?? null }]))
    for (const m of list.models) {
      const was = before.get(m.id)?.state
      if (!was || was === m.state) continue
      if (m.state === 'installed' && (was === 'downloading' || was === 'verifying' || was === 'installing' || was === 'queued')) {
        toast(translate(before.get(m.id)?.kind === 'verify' ? 'models.done.checked' : 'models.done.downloaded', { name: m.name }))
      } else if (m.state === 'failed' && was !== 'failed') {
        announce(`${m.name}: ${jobErrorText(m.job?.error) ?? stateLabel(m)}`)
      } else if (m.state === 'paused' && was !== 'paused') {
        announce(translate('models.done.paused', { name: m.name }))
      }
    }
    prev.current = now
  }, [list.models, toast, announce])

  const setErr = (id: string, text: string | null) =>
    setRowError((e) => {
      const next = { ...e }
      if (text) next[id] = text
      else delete next[id]
      return next
    })

  // The row the keyboard is in. Its buttons change with every state (Download, Cancel, Check again):
  // when the focused one goes, the focus would fall to the page.
  const focused = useRef<string | null>(null)
  // The person scrolled that row out of sight: a download that ends must not pull the page back to it
  const away = useRef(false)
  const stayWith = (id: string) => {
    focused.current = id
    away.current = false
  }
  useEffect(() => {
    const look = () => {
      const at = focused.current && document.querySelector(`[data-model-id="${CSS.escape(focused.current)}"]`)
      if (!at) return
      const { top, bottom } = at.getBoundingClientRect()
      away.current = bottom < 0 || top > window.innerHeight
    }
    document.addEventListener('scroll', look, { capture: true, passive: true })
    return () => document.removeEventListener('scroll', look, { capture: true })
  }, [])
  /** Only when the person goes elsewhere: not when the window loses the focus, or when the button is
   *  removed or disabled (WebKit sends the event for that too, for example when an import starts). */
  const leaveRow = (e: FocusEvent<HTMLElement>) => {
    const usable = e.target.isConnected && !e.target.matches(':disabled')
    if (document.hasFocus() && (e.relatedTarget || usable)) focused.current = null
  }
  const placeFocus = (id: string) => {
    const at = document.querySelector<HTMLElement>(`[data-model-id="${CSS.escape(id)}"]`)
    const button = at?.querySelector<HTMLElement>('.mm-row__actions button:not([aria-disabled="true"])')
      ?? at?.querySelector<HTMLElement>('.mm-row__actions button') ?? at?.querySelector<HTMLElement>('.mm-more > summary')
    // a control in a closed disclosure cannot take the focus
    const rest = button?.closest<HTMLDetailsElement>('.mm-rest')
    if (rest) rest.open = true
    button?.focus({ preventScroll: away.current })
  }
  const focusRow = (id: string) => {
    stayWith(id)
    requestAnimationFrame(() => placeFocus(id))
  }
  useEffect(() => {
    if (focused.current && document.activeElement === document.body) placeFocus(focused.current)
  })
  /** Shows the models for one purpose: everything that hides them goes, then the page scrolls there. */
  const [there, setThere] = useState<{ id: GroupId } | null>(null)
  const go = (id: GroupId) => {
    clearFilters()
    setQuery('')
    setScope('all')
    setThere({ id })
  }
  useEffect(() => {
    const at = there && document.getElementById('catalog-' + there.id)
    at?.focus({ preventScroll: true })
    at?.scrollIntoView?.({ block: 'start', behavior: window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' })
  }, [there])
  const goRef = useRef(go)
  goRef.current = go
  const goalDone = useRef(onGoal)
  goalDone.current = onGoal
  useEffect(() => {
    if (!goal) return
    // after the page put the focus on its heading: this effect runs before the page's own
    const frame = requestAnimationFrame(() => requestAnimationFrame(() => {
      goRef.current(goal)
      goalDone.current()
    }))
    return () => cancelAnimationFrame(frame)
  }, [goal])
  const importFile = async (m: Model, index: number, file: File) => {
    const part = m.files[index]
    if (file.size !== part.size) return toast(tr('models.workspace.wrongSize'), 'error')
    if (!window.confirm([file.name, '→ ' + m.name + ' / ' + part.path, licenseName(m.license.name), licenseNotice(m), tr('models.workspace.importApprove')].filter(Boolean).join('\n'))) return
    stayWith(m.id) // the button just pressed is disabled during the import
    try {
      if (m.license.requires_acceptance && !m.license.accepted) await modelsApi.acceptLicense(m.id, true)
      await request('/api/models/import/' + encodeURIComponent(m.id) + '/' + index, { method: 'POST', body: file, headers: { 'Content-Type': 'application/octet-stream' } })
    } catch (e) {
      toast(errorText(e), e instanceof ApiError && e.code === 'import_canceled' ? undefined : 'error')
    }
    await reload()
    // on to the next missing file, else to the row's main button; not if the person went elsewhere
    if (focused.current !== m.id) return
    requestAnimationFrame(() => {
      const next = document.querySelector<HTMLElement>(`[data-model-id="${CSS.escape(m.id)}"] .local-import[open] .file-field button:not(:disabled)`)
      if (next) next.focus({ preventScroll: away.current })
      else placeFocus(m.id)
    })
  }

  const run = useCallback(
    async (m: Model, action: ActionId | 'license', fn: () => Promise<{ model?: Model } | Model | unknown>) => {
      setPending((p) => ({ ...p, [m.id]: action }))
      setErr(m.id, null)
      try {
        const res = await fn()
        const fresh = res && typeof res === 'object' && 'model' in res ? (res as { model: Model }).model : res && typeof res === 'object' && 'id' in res && 'state' in res ? (res as Model) : null
        if (fresh) replace(fresh)
        return true
      } catch (err) {
        if (err instanceof ApiError && err.code === 'license_required') {
          setAsk({ kind: 'license', model: m })
          return false
        }
        setErr(m.id, errorText(err))
        return false
      } finally {
        setPending((p) => {
          const next = { ...p }
          delete next[m.id]
          return next
        })
      }
    },
    [replace],
  )

  const startDownload = async (m: Model, acceptLicense = false) => {
    const ok = await run(m, 'download', () => modelsApi.download(m.id, acceptLicense))
    if (ok) {
      announce(translate('models.done.queued', { name: m.name }))
      void reload()
    }
    return ok
  }

  const onAction = async (m: Model, a: ActionId) => {
    switch (a) {
      case 'download':
      case 'downloadAgain':
      case 'downloadEngine': // the model itself is complete: only its engine is queued
        if (m.license.requires_acceptance && !m.license.accepted) {
          setAskError(null)
          setAsk({ kind: 'license', model: m })
          return
        }
        await startDownload(m)
        return
      case 'downloadRest':
      case 'resume':
      case 'retry':
        if (await run(m, a, () => modelsApi.resume(m.id))) void reload()
        return
      case 'pause':
        await run(m, a, () => modelsApi.pause(m.id))
        return
      case 'cancel': {
        const done = m.job?.bytes_done ?? m.size_bytes - m.remaining_bytes
        if (done > 0 && !m.job?.importing) {
          setAskError(null)
          setAsk({ kind: 'cancel', model: m })
          return
        }
        if (await run(m, a, () => modelsApi.cancel(m.id))) focusRow(m.id)
        return
      }
      case 'verify':
        await run(m, a, () => modelsApi.verify(m.id))
        return
      case 'useForImages':
        if (await run(m, a, () => modelsApi.setActiveImage(m.id))) {
          toast(translate('platform.models.switchedImage', { name: m.name }))
          void reload()
          focusRow(m.id)
        }
        return
      case 'remove':
      case 'useForChat':
        setAskError(null)
        setAsk({ kind: a === 'remove' ? 'remove' : 'switch', model: m })
        return
    }
  }

  /** Takes a community model off the list; the button goes with it, so the focus moves to `next`. */
  const unregister = async (id: string, name: string, next: string, done: 'removed' | 'trashed' = 'removed') => {
    try {
      await modelsApi.unregister(id)
      await reload()
      toast(translate(`models.registration.${done}`, { name }))
      requestAnimationFrame(() => (document.getElementById(next) ?? document.getElementById('mm-active-title'))?.focus())
    } catch (e) {
      toast(errorText(e), 'error')
    }
  }

  const confirmAsk = async () => {
    if (!ask) return
    const m = ask.model
    setAskBusy(true)
    setAskError(null)
    try {
      if (ask.kind === 'remove') {
        const res = await modelsApi.remove(m.id)
        replace(res.model)
        // notice: the files went to a Studio .trash folder (Windows), which frees no space by itself
        toast(res.notice || translate('models.done.removed', { name: m.name }))
        setAsk(null)
        void reload()
        focusRow(m.id)
      } else if (ask.kind === 'switch') {
        const res = await modelsApi.setActiveChat(m.id)
        replace(res.model)
        toast(translate('models.done.switched', { name: m.name }))
        setAsk(null)
        void reload()
        focusRow(m.id)
      } else if (ask.kind === 'cancel') {
        const res = await modelsApi.cancel(m.id)
        replace(res)
        announce(translate('models.done.canceled', { name: m.name }))
        setAsk(null)
        focusRow(m.id)
      } else {
        setAsk(null)
        // The Download button is gone by now: on to the row's new main button
        if (await startDownload(m, true)) focusRow(m.id)
      }
    } catch (err) {
      setAskError(errorText(err))
    } finally {
      setAskBusy(false)
    }
  }

  const lowDisk = free != null && free < LOW_DISK_BYTES
  // stable-diffusion.cpp (Windows/Linux) has several image models; Draw Things (Mac) has one
  const sdImages = list.models.filter((m) => m.role === 'image' && m.backend === 'sdcpp')
  const activeImage = list.active.image ? byId.get(list.active.image) ?? null : null
  /** What an installed model is for: the button that uses it. */
  const applyFor = (m: Model) => {
    if (!m.verified || m.retired) return null
    const waits = !m.requires.every((r) => r.installed)
    if (m.role === 'embedding' && !m.active) return (
      <button type="button" className="btn btn--secondary btn--sm" disabled={waits} onClick={async () => {
        if (!window.confirm(tr('models.library.reindexWarning'))) return
        try { await modelsApi.setEmbedding(m.id); await reload() }
        catch (e) { toast(errorText(e), 'error') }
      }}>{tr('models.library.useEmbedding')}</button>)
    if (m.role === 'dictation' && !m.active) return (
      <button type="button" className="btn btn--secondary btn--sm" onClick={async () => {
        try { await modelsApi.setDictation(m.id); await reload() }
        catch (e) { toast(errorText(e), 'error') }
      }}>{tr('models.library.dictate')}</button>)
    if (!m.supported || m.state !== 'installed' || !(m.render_target || ['singing', 'tts', 'asr', 'music', 'diarization'].includes(m.role))) return null
    const clip = m.role === 'video' && m.backend !== 'wav2lip'
    return (
      <button type="button" className="btn btn--secondary btn--sm"
        aria-describedby={waits ? 'needs-' + m.id : undefined}
        disabled={(m.id !== 'realesrgan' && waits) || (m.license.requires_acceptance && !m.license.accepted)}
        onClick={() => clip ? newVideo() : window.dispatchEvent(new CustomEvent('studio:workspace', { detail: m }))}>
        {tr(clip ? 'models.use.video' : 'models.workspace.useModel')}
      </button>)
  }
  const names = new Map<string, number>()
  for (const m of list.models) names.set(m.name, (names.get(m.name) ?? 0) + 1)
  const row = (m: Model, level: 3 | 4 = 3) => (
    <ModelRow
      key={m.id}
      use={applyFor(m)}
      twin={(names.get(m.name) ?? 0) > 1}
      suggested={m.recommended || (suggested.includes(m.id) && (m.fit?.fit === 'good' || m.fit?.fit === 'tight')) ? 'recommended' : suggested.includes(m.id) ? 'best' : null}
      held={heldBack(m, list.models)}
      controls={<>
        {m.can_import && m.supported && !m.retired && m.role!=='engine' && m.compatibility?.level!=='incompatible' && (!m.job || m.job.importing) && m.files.some(f=>f.state==='missing') &&
          <details className="local-import">
            <summary>{tr('models.workspace.localImport')}</summary>
            <p>{tr('models.workspace.importHint')}</p>
            <div className="local-import__files">{m.files.map((part,index)=>part.state==='missing' &&
              <FileField key={part.path} label={part.path+' · '+formatBytes(part.size)} files={[]} disabled={!!m.job}
                onFiles={([file])=>void importFile(m,index,file)}/>)}</div>
          </details>}
        {m.id.startsWith('hf-') && m.source?.repo && m.source.revision &&
          <Versions model={m} models={list.models} reload={reload}/>}
        {m.id.startsWith('hf-') && m.install === 'missing' && !m.job &&
          <button className="btn btn--secondary btn--sm" onClick={() => void unregister(m.id, fullName(m), 'catalog-' + groupOf(m))}>
            {tr('models.registration.remove')}
          </button>}
        <button type="button" className="btn btn--ghost btn--sm mm-star" aria-pressed={favorites.includes(m.id)}
          aria-label={tr('models.library.stars') + ' · ' + fullName(m)}
          onClick={() => {
            const ids = toggle(favorites, m.id)
            setFavorites(ids)
            localStorage.setItem('studio.favorites', JSON.stringify(ids))
          }}><Star width={16} height={16} strokeWidth={1.75} aria-hidden /> {tr('models.library.star')}</button>
        <label><input type="checkbox" checked={comparison.includes(m.id)}
          onChange={() => setComparison(toggle(comparison, m.id))} /> {tr('models.library.compare')}</label>
      </>}
      model={m}
      byId={byId}
      memory={hw}
      free={free}
      pending={pending[m.id] ?? null}
      error={rowError[m.id] ?? null}
      onAction={(a) => void onAction(m, a)}
      onFocus={() => stayWith(m.id)}
      onBlur={leaveRow}
      level={level}
    />
  )

  const setBytes = list.models.filter((m) => m.recommended && m.state !== 'installed').reduce((n, m) => n + m.remaining_bytes, 0)
  const setCount = list.models.filter((m) => m.recommended && m.role !== 'engine').length
  const missingChat = noDrive ? tr('backup.drive.text', { path: noDrive }) : !noChat ? tr('models.active.noneChosen')
    : tr(!managed ? 'models.active.none' : status.protection?.mode === 'offline' ? 'models.active.noneOffline'
      : list.models.some((m) => m.roles.includes('chat') && status.protection?.downloads.includes(m.id)) ? 'models.active.noneApproved' : 'models.active.noneEnterprise')
  /** Which model works for this purpose now, or why none does. */
  const inUse = (id: GroupId) => {
    if (id === 'chat')
      return <>
        {activeModel && !noDrive ? (
          <p className="mm-active"><span className="dot dot--ok" aria-hidden /><span>{tr('models.active.current', { name: fullName(activeModel) })}</span></p>
        ) : (
          <p className="mm-active mm-active--none"><TriangleAlert width={15} height={15} strokeWidth={1.75} aria-hidden /><span>{missingChat}</span></p>
        )}
        {list.active.source === 'env' && <p className="set-sec__intro">{tr('models.active.fromEnv')}</p>}
      </>
    // Windows, Linux: several image models, one renders. A Mac names it in the composer.
    if (id === 'image' && sdImages.some((m) => m.state === 'installed'))
      return activeImage
        ? <p className="mm-active"><span className="dot dot--ok" aria-hidden /><span>{tr('platform.models.activeImage', { name: fullName(activeImage) })}</span></p>
        : <p className="mm-active mm-active--none"><TriangleAlert width={15} height={15} strokeWidth={1.75} aria-hidden /><span>{tr('platform.models.activeImageNone')}</span></p>
    return null
  }

  return (
    <>
      <section className="set-sec mm-start" aria-labelledby="mm-active-title">
        <h2 className="set-sec__title" id="mm-active-title" tabIndex={-1}>{tr('models.map.title')}</h2>
        <PurposeMap models={list.models} onGo={go} />
        {noChat && !managed && !noDrive && setCount > 1 && setBytes > 0 && (
          <div className="mm-set">
            <Download width={18} height={18} strokeWidth={1.75} aria-hidden />
            <p>{tr('models.library.set', { count: setCount, size: formatBytes(setBytes) })}</p>
            <button type="button" className="btn btn--primary btn--sm" onClick={() => window.dispatchEvent(new Event(SETUP_EVENT))}>{tr('models.library.setOpen')}</button>
          </div>
        )}
        {!!list.unusable?.length && (
          <div className="mm-warn" role="note">
            <TriangleAlert width={15} height={15} strokeWidth={1.75} aria-hidden />
            <div>
              <p>{tr('models.registration.unusable', { count: list.unusable.length })} {tr('models.registration.unusableHint')}</p>
              {list.unusable.map((id) => (
                <p key={id}>
                  <code>{id}</code>{' '}
                  <button type="button" className="btn btn--secondary btn--sm" aria-label={tr('models.registration.removeNamed', { name: id })}
                    onClick={() => void unregister(id, id, 'mm-active-title')}>
                    {tr('models.registration.remove')}
                  </button>
                </p>
              ))}
            </div>
          </div>
        )}
        {!!list.unlisted?.length && (
          <div className="mm-warn" role="note">
            <TriangleAlert width={15} height={15} strokeWidth={1.75} aria-hidden />
            <div>
              <p>{tr('models.registration.unlisted', { count: list.unlisted.length })} {tr('models.registration.unlistedHint')}</p>
              {list.unlisted.map(({ id, size_bytes }) => (
                <p key={id}>
                  <code>{id}</code> · {formatBytes(size_bytes)}{' '}
                  <button type="button" className="btn btn--secondary btn--sm" aria-label={tr('models.registration.trashNamed', { name: id })}
                    onClick={() => void unregister(id, id, 'mm-active-title', 'trashed')}>
                    {tr('models.registration.trash')}
                  </button>
                </p>
              ))}
            </div>
          </div>
        )}
        {lowDisk && (
          <p className="mm-warn" role="note">
            <TriangleAlert width={15} height={15} strokeWidth={1.75} aria-hidden />
            <span>{tr('models.disk.low', { free: formatBytes(free), need: formatBytes(LOW_DISK_BYTES) })}</span>
          </p>
        )}
      </section>

      <div className="mm-tools">
      <div className="library-tools mm-scopes" role="group" aria-label={tr('models.library.show')}>
        {scopes.map(([id, title, count]) =>
          <button type="button" key={id} className="btn btn--sm btn--ghost" aria-pressed={scope === id}
            onClick={() => { setElsewhere(''); setScope(id) }}>{title}{count != null && count > 0 && <span className="mm-scope__count"> {count}</span>}</button>)}
      </div>
      {scope === 'hub' ? <HubSearch start={elsewhere} platform={list.platform} reload={reload} models={list.models}
        show={m => {
          clearFilters()
          setQuery(m.id); setScope('all')
          requestAnimationFrame(() => document.getElementById('catalog-' + groupOf(m))?.focus())
        }} /> : scope === 'compare' ? (
        <div className="library-table">
          <table>
            <thead><tr>{(['name', 'size', 'fit', 'kind', 'license'] as const).map((k) => <th key={k} scope="col">{tr(`models.facts.${k}`)}</th>)}</tr></thead>
            <tbody>{visible.map(m => <tr key={m.id}><th scope="row">{fullName(m)}</th>
            <td>{formatBytes(m.size_bytes)}</td><td>{runsHere(m)?.text}</td>
            <td>{roleText(m)} {m.vision && tr('models.badge.vision')}</td><td>{licenseName(m.license.name)}</td>
          </tr>)}</tbody></table>
        </div>
      ) : <div className="mm-filters">
        <input type="search" aria-label={tr('models.library.search')} placeholder={tr('models.library.searchExample')}
          value={query} onChange={e => setQuery(e.target.value)} />
        <button type="button" className="btn btn--secondary" aria-expanded={showFilters} aria-controls="mm-filters-more"
          onClick={() => setShowFilters(!showFilters)}>
          <SlidersHorizontal width={16} height={16} strokeWidth={1.75} aria-hidden />
          {tr('models.library.filters')}
          {chosen > 0 && <span className="mm-count"><span className="sr-only">{tr('models.library.filtersOn', { count: chosen })}</span><span aria-hidden>{chosen}</span></span>}
        </button>
        <div id="mm-filters-more" className="mm-filters__more" hidden={!showFilters}>
        <label><input type="checkbox" checked={goodFit} onChange={e => setGoodFit(e.target.checked)} /> {tr('models.library.fit')}</label>
        <label><input type="checkbox" checked={picked} onChange={e => setPicked(e.target.checked)} /> {tr('models.library.picked')}</label>
        <select aria-label={tr('look.models.allTypes')} value={role} onChange={e => setRole(e.target.value)}>
          <option value="">{tr('look.models.allTypes')}</option>
          {[...new Set(list.models.map(roleText))].map(r => <option key={r}>{r}</option>)}
        </select>
        <select aria-label={tr('models.compatibility.filter')} value={level} onChange={e => setLevel(e.target.value)}>
          <option value="">{tr('models.compatibility.filter')}</option>
          {(['tested','compatible','experimental','limited','incompatible'] as const).map(key =>
            <option key={key} value={key}>{tr(`models.compatibility.${key}`)}</option>)}
        </select>
        {keys.map(key => <select key={key} aria-label={tr(`models.workspace.${key}`)} value={facets[key]}
          onChange={e => setFacets({...facets,[key]:e.target.value})}>
          <option value="">{tr(`models.workspace.${key}`)}</option>
          {[...new Set(list.models.map(filters[key]).filter(Boolean))].sort().map(v =>
            <option key={v} value={v}>{v}</option>)}
        </select>)}
        <input type="number" min="0" placeholder={tr('models.library.max')} aria-label={tr('models.library.max')}
          value={maxGB} onChange={e => setMaxGB(e.target.value)} />
        <button type="button" className="btn btn--ghost btn--sm" disabled={!chosen} onClick={clearFilters}>{tr('models.library.filtersClear')}</button>
        </div>
      </div>}
      {scope === 'installed' && visible.length > 0 && <p className="set-sec__intro">{tr('models.library.used', { size: formatBytes(visible.reduce((n, m) => n + m.size_bytes - m.remaining_bytes, 0)) })}</p>}
      {!visible.length && scope !== 'hub' && <div role="status">
        <p className="set-sec__intro">{tr(scope === 'installed' && !query ? 'models.library.nothingHere' : 'models.library.empty')}</p>
        {query.trim() && !managed && <button type="button" className="btn btn--secondary btn--sm" onClick={() => { setElsewhere(query.trim()); setScope('hub') }}>{tr('models.library.hubFor', { query: query.trim() })}</button>}
      </div>}
      </div>
      {scope !== 'compare' && scope !== 'hub' && groups.map((g) => {
        if (g.models.length === 0) return null
        // engines with several builds per program (Windows, Linux): one sub-list per program
        const sub = g.id === 'engines' ? engineGroups(g.models) : null
        // the rest starts with models that work on their own; those that only steer another one come last
        const alone = (list: Model[]) => [...list.filter((m) => m.role !== 'control'), ...list.filter((m) => m.role === 'control')]
        const rows = (show: (m: Model) => boolean, rest = false) =>
          sub
            ? sub.map((eg) => {
                const own = eg.models.filter(show)
                return own.length > 0 && <EngineSubgroup key={eg.backend} backend={eg.backend}>{own.map((m) => row(m, 4))}</EngineSubgroup>
              })
            : <ul className="mm-list">{(rest ? alone(g.models) : g.models).filter(show).map((m) => row(m))}</ul>
        // engines come with the model that needs them: nobody has to choose one
        const top = (m: Model) => filtering || (first.has(m.id) && (g.id !== 'engines' || here(m)))
        const more = g.models.filter((m) => !top(m)).length
        return (
          <Group key={g.id} id={g.id}>
            {!filtering && inUse(g.id)}
            {more < g.models.length && rows(top)}
            {more > 0 && (
              <details
                className="mm-rest"
                open={openRest.includes(g.id)}
                onToggle={(e) => {
                  // React also hands over the toggle of a disclosure inside a row
                  if (e.target !== e.currentTarget) return
                  const open = e.currentTarget.open
                  setOpenRest((was) => (open ? [...was.filter((id) => id !== g.id), g.id] : was.filter((id) => id !== g.id)))
                }}
              >
                <summary>{more < g.models.length ? tr(`models.rest.${g.id}`, { count: more }) : tr('models.library.showAll', { count: more })}</summary>
                {rows((m) => !top(m), true)}
              </details>
            )}
          </Group>
        )
      })}

      <ConfirmDialog
        open={!!ask && ask.kind !== 'license'}
        title={
          !ask
            ? ''
            : ask.kind === 'remove'
              ? tr('models.confirm.removeTitle', { name: fullName(ask.model) })
              : ask.kind === 'switch'
                ? tr('models.confirm.switchTitle', { name: fullName(ask.model) })
                : ask.kind === 'cancel'
                  ? tr('models.confirm.cancelTitle', { name: fullName(ask.model) })
                  : ''
        }
        confirmLabel={
          ask?.kind === 'remove' ? tr('models.confirm.removeConfirm') : ask?.kind === 'switch' ? tr('models.confirm.switchConfirm') : tr('models.confirm.cancelConfirm')
        }
        cancelLabel={ask?.kind === 'cancel' ? tr('models.confirm.keepDownloading') : undefined}
        danger={ask?.kind === 'remove' || ask?.kind === 'cancel'}
        busy={askBusy}
        error={askError}
        onCancel={() => {
          setAsk(null)
          setAskError(null)
        }}
        onConfirm={() => void confirmAsk()}
      >
        {ask?.kind === 'remove' && (
          <p>
            {tr(list.platform.startsWith('windows') ? 'platform.models.removeBodyWindows' : 'models.confirm.removeBody', {
              size: formatBytes(ask.model.size_bytes - ask.model.remaining_bytes),
            })}
          </p>
        )}
        {ask?.kind === 'remove' && ask.model.active && (ask.model.roles.includes('chat') || ask.model.role === 'image') && (
          <p>{tr(ask.model.role === 'image' ? 'models.confirm.removeLastImage' : 'models.confirm.removeLastChat')}</p>
        )}
        {ask?.kind === 'remove' && activeModel?.requires.some((r) => r.id === ask.model.id) && (
          <p>{tr('models.confirm.removeEngine', { name: fullName(activeModel) })}</p>
        )}
        {ask?.kind === 'switch' && (
          <p>
            {activeModel
              ? tr('models.confirm.switchBody', { current: fullName(activeModel), name: fullName(ask.model) })
              : tr('models.confirm.switchBodyNone', { name: fullName(ask.model) })}
          </p>
        )}
        {ask?.kind === 'cancel' && (
          <p>{tr('models.confirm.cancelBody')}</p>
        )}
      </ConfirmDialog>

      <LicenseDialog
        model={ask?.kind === 'license' ? ask.model : null}
        busy={askBusy}
        error={askError}
        onCancel={() => {
          setAsk(null)
          setAskError(null)
        }}
        onAccept={() => void confirmAsk()}
      />
    </>
  )
}

/** "Qwen3.5 4B (GGUF Q4_K_M)": two catalog entries may share a name. */
function fullName(m: Pick<Model, 'name' | 'variant'>): string {
  return m.variant ? `${m.name} (${m.variant})` : m.name
}

function Group({ id, children }: { id: GroupId; children: ReactNode }) {
  const tr = useT()
  const headingId = useId()
  return (
    <section id={'catalog-' + id} tabIndex={-1} className="set-sec mm-group" aria-labelledby={headingId}>
      <h2 className="set-sec__title" id={headingId}>{tr(`models.group.${id}`)}</h2>
      <p className="set-sec__intro">{tr(`models.group.${id}Hint`)}</p>
      {children}
    </section>
  )
}

/** One engine program with its builds (llama.cpp: CPU, Vulkan, CUDA …). */
function EngineSubgroup({ backend, children }: { backend: string; children: ReactNode }) {
  const headingId = useId()
  return (
    <div className="mm-sub" role="group" aria-labelledby={headingId}>
      <h3 className="mm-sub__title" id={headingId}>
        {engineGroupTitle(backend)}
      </h3>
      <ul className="mm-list">{children}</ul>
    </div>
  )
}

function ModelRow({
  use,
  twin,
  suggested,
  held,
  controls,
  model: m,
  byId,
  memory,
  free,
  pending,
  error,
  onAction,
  onFocus,
  onBlur,
  level = 3,
}: {
  /** The button that puts an installed model to work. */
  use: ReactNode
  /** Another model has the same name: the variant belongs to it then. */
  twin: boolean
  /** The one to take for its purpose on this computer; "best": none runs well here, this one comes closest. */
  suggested: 'recommended' | 'best' | null
  /** In use: it cannot go before another one is chosen. */
  held: boolean
  controls: ReactNode
  model: Model
  byId: Map<string, Model>
  memory: Hardware | null
  free: number | null
  pending: ActionId | 'license' | null
  error: string | null
  onAction: (a: ActionId) => void
  onFocus: () => void
  onBlur: (e: FocusEvent<HTMLElement>) => void
  /** Heading level of the name: 4 inside an engine program's sub-list. */
  level?: 3 | 4
}) {
  const Name = level === 4 ? 'h4' : 'h3'
  const tr = useT()
  const nameId = useId()
  const spaceId = useId()
  const heldId = useId()
  const status = useStudio().status
  const managed = status?.enterprise && !status.protection?.downloads.includes(m.id)
  const all = actionsFor(m).filter(a => !managed || !['download', 'downloadEngine', 'downloadAgain', 'downloadRest', 'retry', 'resume'].includes(a))
  // checking the files again is a rare thing: it waits in the details
  const actions = all.filter((a) => a !== 'verify' || m.state !== 'installed')
  const busy = isBusy(m)
  const frac = jobFraction(m.job)
  const showBar = busy || m.state === 'paused'
  const needsSpace = (m.state === 'not_installed' || m.state === 'partial' || m.state === 'paused' || m.state === 'failed') && lacksSpace(m, free)
  // a retired model (no longer used) shows no fit: it is not offered any more
  const fit = m.retired ? null : m.fit
  const tone = stateTone(m)
  const jobError = m.state === 'failed' ? jobErrorText(m.job?.error) : null
  const missingEngines = m.requires.filter((r) => !r.installed).map((r) => byId.get(r.id)).filter((x): x is Model => !!x)
  const usedEngines = m.requires.filter((r) => r.installed).map((r) => byId.get(r.id)).filter((x): x is Model => !!x)
  const runs = fit ? runsHere(m) : null
  const reason = fit ? fitReason(m) : null
  const need = fit && m.role !== 'engine' ? memoryNeed(fit, memory) : null
  const action = (a: ActionId, i: number) => (
    <ActionButton
      key={a}
      action={a}
      model={m}
      primary={
        i === 0 && (a === 'download' || a === 'downloadEngine' || a === 'resume' || a === 'retry' || a === 'downloadRest' || a === 'downloadAgain' || a === 'useForChat' || a === 'useForImages')
      }
      pending={pending === a || (pending === 'download' && (a === 'downloadAgain' || a === 'downloadEngine'))}
      blocked={!!pending || (a === 'remove' && held) || ((a === 'download' || a === 'downloadRest' || a === 'resume' || a === 'retry' || a === 'downloadAgain') && needsSpace)}
      describedBy={[nameId, needsSpace && spaceId, a === 'remove' && held && heldId].filter(Boolean).join(' ')}
      onClick={() => onAction(a)}
    />
  )
  const fact = (name: string, value: ReactNode) => value ? <div><dt>{name}</dt><dd>{value}</dd></div> : null

  return (
    <li className={cx('mm-row', m.active && 'is-active')} data-model-id={m.id} onFocus={onFocus} onBlur={onBlur}>
      <div className="mm-row__main">
        <div className="mm-row__head">
          <Name className="mm-row__name" id={nameId}>
            {m.name}
            {m.variant && (twin || m.role === 'engine') && <span className="mm-row__variant"> · {m.variant}</span>}
          </Name>
          <span className="mm-row__badges">
            {m.active && <span className="mm-badge mm-badge--active">{tr('models.badge.active')}</span>}
            {suggested && !m.active && <span className="mm-badge mm-badge--active">{tr(`models.badge.${suggested}`)}</span>}
          </span>
        </div>
        {m.description && <p className="mm-row__desc">{m.description}</p>}
        <p className="mm-row__meta">
          <span className="mm-row__size">{formatBytes(m.size_bytes)}</span>
          {runs && <span className={cx('mm-row__runs', `is-${runs.tone}`)}><span className={cx('dot', runs.tone === 'ok' && 'dot--ok', runs.tone === 'wait' && 'dot--warn', runs.tone === 'err' && 'dot--err')} aria-hidden />{runs.text}</span>}
          {m.vision && m.role === 'chat' && <span>{tr('models.badge.vision')}</span>}
          {m.role !== 'chat' && m.role !== 'image' && m.role !== 'engine' && <span>{roleText(m)}</span>}
          {m.license.requires_acceptance && !m.license.accepted && <span>{tr('models.license.needed')}</span>}
        </p>
        {reason && fit && fitTone(fit.fit) === 'err' && <p className={cx('mm-row__fit', `mm-row__fit--${fitTone(fit.fit)}`)}>{reason}</p>}
        {missingEngines.length > 0 && (m.state === 'installed' || !managed) && (
          <p className="mm-row__note" id={'needs-' + m.id}>
            {formatList(missingEngines.map((e) => tr(m.state === 'installed' ? 'models.meta.engineMissing' : 'models.meta.needs', { name: e.name, size: formatBytes(e.size_bytes) })))}
          </p>
        )}

        {(m.state !== 'not_installed' || m.retired) && <p className={cx('mm-state', `mm-state--${tone}`)}>
          <span className={cx('dot', tone === 'ok' && 'dot--ok', tone === 'wait' && 'dot--warn', tone === 'err' && 'dot--err', tone === 'busy' && 'mm-dot--busy')} aria-hidden />
          <span className="mm-state__label">{stateLabel(m)}</span>
          {m.state === 'partial' && m.remaining_bytes > 0 && <span className="mm-state__sub">{tr('models.meta.missing', { size: formatBytes(m.remaining_bytes) })}</span>}
          {m.job && (busy || m.state === 'paused') && <span className="mm-state__sub">{progressLine(m)}</span>}
        </p>}
        {showBar && (
          <div
            className={cx('bar', 'mm-bar', frac == null && 'bar--indeterminate', m.state === 'paused' && 'mm-bar--paused')}
            role="progressbar"
            aria-label={m.job?.kind === 'verify' ? tr('models.progress.ariaCheck', { name: m.name }) : tr('models.progress.aria', { name: m.name })}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={frac == null ? undefined : Math.round(frac * 100)}
            aria-valuetext={frac == null ? stateLabel(m) : `${formatPercent(frac)} · ${progressLine(m) || stateLabel(m)}`}
          >
            <i style={frac == null ? undefined : { transform: `scaleX(${frac})` }} />
          </div>
        )}
        {jobError && <ErrorNote>{jobError}</ErrorNote>}
        {needsSpace && (
          <p className="mm-row__fit mm-row__fit--err" id={spaceId}>
            {tr('models.disk.notEnough', { need: formatBytes(m.missing_bytes), free: formatBytes(free) })}
          </p>
        )}
        {held && actions.includes('remove') && <p className="mm-row__note" id={heldId}>{tr('models.meta.held')}</p>}
        {error && <ErrorNote>{error}</ErrorNote>}
      </div>
      {(actions.length > 0 || use) && (
        <div className="mm-row__actions">
          {actions[0] === 'remove' ? <>{use}{actions.map(action)}</> : <>{actions.slice(0, 1).map(action)}{use}{actions.slice(1).map((a) => action(a, 1))}</>}
        </div>
      )}
      <details className="mm-more">
        <summary><span className="sr-only">{m.name}: </span>{tr('models.facts.more')}</summary>
        <dl className="mm-facts">
          {fact(tr('models.facts.variant'), m.variant)}
          {fact(tr('models.facts.kind'), <>{roleText(m)}{m.roles.includes('chat') && m.role !== 'chat' && <> · {tr('models.badge.alsoChat')}</>}</>)}
          {fact(tr('models.facts.runsWith'), m.role !== 'engine' && m.backend && <>{backendText(m.backend)}{m.state === 'installed' && usedEngines.length > 0 && m.role === 'chat' && <> · {tr('models.meta.needsInstalled', { name: usedEngines.map((e) => e.name).join(', ') })}</>}</>)}
          {fact(tr('models.facts.memory'), need && <span className="mm-mem">
            <span className="mm-mem__bar" aria-hidden><i className={`is-${fit?.fit === 'cpu' ? 'ok' : fitTone(fit?.fit)}`} style={{ width: `${need.share * 100}%` }} /></span>
            <span>{tr(need.graphics ? 'models.meta.graphicsNeed' : 'models.meta.memoryNeed', { need: formatMemory(need.needed), total: formatRam(need.total) })}</span>
          </span>)}
          {fact(tr('models.facts.speed'), reason && fit && fit.fit !== 'good' && fitTone(fit.fit) !== 'err' && reason)}
          {fact(tr('models.facts.license'), <><LicenseLink license={m.license} plain />{m.license.requires_acceptance && m.license.accepted && <> · {tr('models.meta.licenseAccepted')}</>}</>)}
          {fact(tr('models.compatibility.filter'), m.compatibility && !m.retired && <CompatibilityFacts value={m.compatibility} />)}
        </dl>
        <div className="library-tools mm-row__more">
          {all.filter((a) => a === 'verify' && m.state === 'installed').map(action)}
          {controls}
        </div>
        {m.state === 'installed' && m.path && <ModelLocation model={m} shared={sharesFolder(m, byId)} />}
      </details>
    </li>
  )
}

function ActionButton({
  action,
  model,
  primary,
  pending,
  blocked,
  describedBy,
  onClick,
}: {
  action: ActionId
  model: Model
  primary: boolean
  pending: boolean
  blocked: boolean
  describedBy: string
  onClick: () => void
}) {
  const tr = useT()
  const label =
    action === 'download'
      ? tr('models.action.download')
      : action === 'downloadRest'
        ? tr('models.action.downloadRest')
        : action === 'pause'
          ? tr('models.action.pause')
          : action === 'resume'
            ? tr('models.action.resume')
            : action === 'cancel'
              ? tr('models.action.cancel')
              : action === 'retry'
                ? tr('models.action.retry')
                : action === 'downloadEngine'
                  ? tr('models.action.downloadEngine')
                : action === 'downloadAgain'
                  ? tr('models.action.downloadAgain')
                  : action === 'verify'
                    ? model.state === 'installed' && model.verified
                      ? tr('models.action.verifyAgain')
                      : tr('models.action.verify')
                    : action === 'remove'
                      ? tr('models.action.remove')
                      : action === 'useForImages'
                        ? tr('platform.models.useForImages')
                        : tr('models.action.useForChat')
  const kind = action === 'remove' ? 'btn--ghost' : primary ? 'btn--secondary mm-btn--main' : action === 'cancel' ? 'btn--ghost' : 'btn--secondary'
  return (
    <button
      type="button"
      className={cx('btn', 'btn--sm', kind)}
      aria-describedby={describedBy}
      aria-disabled={blocked || undefined}
      aria-busy={pending || undefined}
      onClick={() => {
        if (blocked) return
        onClick()
      }}
    >
      {pending && <Spinner size={13} />}
      {label}
    </button>
  )
}

export function LicenseLink({ license, plain }: { license: Pick<ModelLicense, 'name' | 'url'>; /** Only the name: a row beside it already says what it is. */ plain?: boolean }) {
  const tr = useT()
  const label = plain ? licenseName(license.name) : tr('models.meta.license', { name: licenseName(license.name) })
  if (!license.url) return <span>{label}</span>
  return (
    <a className="mm-link" href={license.url} target="_blank" rel="noopener noreferrer" aria-label={tr('models.meta.licenseOpens', { name: label })}>
      {label}
      <ExternalLink width={12} height={12} strokeWidth={1.75} aria-hidden />
    </a>
  )
}

/** All image and video models of Draw Things lie in one folder: say so once there is more than one. */
const sharesFolder = (m: Model, byId: Map<string, Model>) =>
  m.backend === 'drawthings' && m.role !== 'engine' &&
  [...byId.values()].some((x) => x.id !== m.id && x.state === 'installed' && x.role !== 'engine' && x.path === m.path)

/** Where an installed model lies on disk: the folder and its files, as selectable text. */
function ModelLocation({ model: m, shared }: { model: Model; shared: boolean }) {
  const tr = useT()
  const files = (
    <ul className="mm-loc__files">
      {m.files.map((f) => (
        <li key={f.path}>
          <code>{f.path}</code> · {formatBytes(f.size)}
        </li>
      ))}
    </ul>
  )
  return (
    <div className="mm-loc">
      <p>
        {tr('models.meta.location')}: <code>{m.folder ?? m.path}</code>
      </p>
      {shared && <p>{tr('models.meta.locationShared')}</p>}
      {m.files.length > 3 ? (
        <details>
          <summary>{tr('models.meta.locationFiles', { count: m.files.length })}</summary>
          {files}
        </details>
      ) : (
        m.files.length > 0 && files
      )}
    </div>
  )
}

/** How sure Studio is that this model works here, and why. */
function CompatibilityFacts({ value }: { value: Compatibility }) {
  const tr = useT()
  const check = value.check
  return <span className="model-compatibility">
    <span className={cx('mm-badge', 'compat-' + value.level)}>{tr(`models.compatibility.${value.level}`)}</span>
    {' '}{value.architecture && value.architecture + '. '}{tr(`models.compatibility.${value.reason === 'experimental' ? 'untried' : value.reason}`)}
    {(check === 'checked' || check === 'mapped' || check === 'deferred') && ' ' + tr(`models.compatibility.${check}`)}
    {!!value.download_bytes && ` ${tr('models.compatibility.total')}: ${formatBytes(value.download_bytes)}.`}
    {!!value.dependencies.length && ` ${tr('models.compatibility.needs')}: ${value.dependencies.join(', ')}.`}
  </span>
}

function CompatibilityInfo({value}: {value: Compatibility}) {
  const tr = useT()
  const check = value.check
  return <details className="model-compatibility">
    <summary><span className={cx('mm-badge', 'compat-' + value.level)}>{tr(`models.compatibility.${value.level}`)}</span>
      {' '}{backendText(value.engine)} {value.architecture && ' · ' + value.architecture}</summary>
    <p>{tr(`models.compatibility.${value.reason === 'experimental' ? 'untried' : value.reason}`)}</p>
    {(check === 'checked' || check === 'mapped' || check === 'deferred') && <p>{tr(`models.compatibility.${check}`)}</p>}
    {!!value.download_bytes && <p>{tr('models.compatibility.total')} · {formatBytes(value.download_bytes)}</p>}
    {!!value.dependencies.length && <p>{tr('models.compatibility.needs')} · {value.dependencies.join(', ')}</p>}
  </details>
}

function Versions({model,models,reload}:{model:Model;models:Model[];reload:()=>Promise<ModelList|null>}) {
  const t=useT()
  const [updates,set]=useState<HubFile[]>()
  const [busy,working]=useState(false)
  const [error,fail]=useState('')
  if (useStudio().status?.enterprise) return null
  const repo=model.source!.repo!
  const versions=models.filter(m=>m.source?.repo===repo && m.role===model.role && m.variant===model.variant)
  async function check(file?:HubFile) {
    working(true);fail('')
    try {
      if(file) {
        await modelsApi.registerHub(file)
        await reload()
        set(undefined)
      } else {
        const mode=model.id.startsWith('hf-dt-') ? 'drawthings' : ({singing:'diffsinger',tts:'piper',music:'stems',asr:'asr',dictation:'whisper',lora:'lora',embedding:'embedding',image:'image'} as Record<string,string>)[model.role] || model.format
        const res=await modelsApi.searchHub(repo,mode)
        if(!res.files.length) throw Error(t('models.compatibility.components'))
        set(res.files.filter(f=>f.revision!==model.source?.revision))
      }
    } catch(e){fail(errorText(e))}
    finally{working(false)}
  }
  return <details>
    <summary>{t('models.workspace.revision')} · {model.source!.revision!.slice(0,10)}</summary>
    <p>{t('models.workspace.versionHint')}</p>
    {versions.map(v=><p key={v.id}><code>{v.source?.revision}</code> · {stateLabel(v)}</p>)}
    <button className="btn btn--secondary btn--sm" disabled={busy} onClick={()=>void check()}>{t('models.workspace.checkRevision')}</button>
    {updates && !updates.length && <p role="status">{t('models.workspace.sameRevision')}</p>}
    {updates?.map((f,i)=><div key={i}>
      <p>{f.filename} · {licenseName(f.license)} · {f.revision.slice(0,10)}</p>
      <button className="btn btn--secondary btn--sm" disabled={busy || f.compatibility?.level==='incompatible'}
        onClick={()=>void check(f)}>{t('models.library.add')}</button>
    </div>)}
    {error && <p role="alert">{error}</p>}
  </details>
}

function HubSearch({ start, reload, platform, models, show }: { /** What was looked for in the catalog without a hit. */ start: string; models: Model[]; show: (model: Model) => void; platform: string; reload: () => Promise<ModelList | null> }) {
  const tr = useT()
  const [query, setQuery] = useState(start)
  const [format, setFormat] = useState('auto')
  const local = format === 'video' && !query.trim() ? models.filter(m => m.role === 'video' && m.supported && !m.retired) :
    catalogMatches(models, query).filter(m => format === 'auto' || (format === 'video' && m.role === 'video'))
  const [results, setResults] = useState<HubResults>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const status = useRef<HTMLParagraphElement>(null)
  // The answer to an older search must not replace what was typed or chosen since
  const run = useRef(0)
  const changed = () => { run.current++; setResults(undefined); setBusy(false) }
  async function search(value: string, file?: HubFile) {
    if (busy) return
    const mine = ++run.current
    setBusy(true)
    setError('')
    try {
      if (file) {
        const { id } = await modelsApi.registerHub(file)
        const added = (await reload())?.models.find(m => m.id === id)
        if (added) show(added) // the new row, with its Download button
        else setResults(undefined)
      } else {
        setQuery(value)
        const found = await modelsApi.searchHub(value, format)
        if (mine === run.current) setResults(found)
      }
    } catch (e) {
      if (mine === run.current) {
        setError(errorText(e))
        // results of an earlier search would look like the answer to this one
        if (!file) setResults(undefined)
      }
    } finally {
      if (mine === run.current) setBusy(false)
    }
  }
  return <section className="set-sec">
    <p className="set-sec__intro">{tr('models.library.hint')}</p>
    <form className="library-tools" onSubmit={e => { e.preventDefault(); void search(query) }}>
      <select value={format} aria-label={tr('models.library.format')}
        onChange={e => { setFormat(e.target.value); changed() }}>
        <option value="auto">{tr('models.compatibility.auto')}</option>
        <option value="gguf">GGUF</option>
        <option value="embedding">Qwen3 Embedding · GGUF</option>
        <option value="diffsinger">DiffSinger · ONNX</option>
        <option value="piper">Piper · VITS</option>
        <option value="stems">Spleeter · ONNX</option>
        <option value="asr">Whisper · sherpa-onnx</option>
        {platform === 'macos-arm64' ? <><option value="drawthings">Draw Things · Hugging Face</option><option value="video">{tr('models.group.video')} · {tr('models.workspace.catalog')}</option><option value="mlx">MLX</option><option value="whisper">Whisper MLX</option><option value="lora">Qwen Image 2.1 LoRA · .ckpt</option></>
          : platform.endsWith("-x64") && <option value="image">Z-Image / FLUX.2</option>}
      </select>
      <input type="search" required maxLength={300} value={query} aria-label="Hugging Face"
        onChange={e => { setQuery(e.target.value); changed() }} />
      <button className="btn btn--primary" aria-disabled={busy || undefined}>{busy && <Spinner size={14} />}{tr('models.library.hub')}</button>
    </form>
    {error && <ErrorNote>{error}</ErrorNote>}
    {format === 'video' && <p>{tr('models.workspace.pinnedVideo')}</p>}
    {!!local.length && <div className="library-tools">
      <strong>{tr('models.workspace.catalog')}</strong>
      {local.map(m => <button key={m.id} disabled={busy} className="btn btn--secondary btn--sm"
        onClick={() => show(m)}>{fullName(m)} · {formatBytes(m.size_bytes)}</button>)}
    </div>}
    {format === 'video' && !local.length && !results && <p role="status">{tr('models.library.empty')}</p>}
    <p role="status" tabIndex={-1} ref={status}>{busy ? tr('models.library.searching') : !results ? ''
      : results.files.length ? tr('models.library.packages', { count: results.files.length })
      : results.repos.length ? tr('models.library.repos', { count: results.repos.length })
      : tr(`models.compatibility.${results.issue ?? 'components'}`)}</p>
    {results?.repos.map(repo => <p key={repo}><button className="link-btn"
      onClick={() => { status.current?.focus(); void search(repo) }}>{repo}</button></p>)}
    {results?.files.map(file => <div key={file.filename + file.projector?.filename} className="library-tools">
      {file.compatibility && <CompatibilityInfo value={file.compatibility} />}
      <details>
        <summary>{file.filename} {file.projector && `+ ${file.projector.filename}`} · {formatBytes(file.size + (file.shards ?? []).reduce((n,s) => n+s.size, 0) + (file.projector?.size ?? 0))} · {licenseName(file.license)}</summary>
        <p>{file.repo} · {file.revision}</p>
        {(file.parts ?? [{ ...file, size: file.weight_size ?? file.size }, ...(file.shards ?? []), ...(file.projector ? [file.projector] : []), ...(file.components || [])]).map(part =>
          <p key={part.filename}>{part.filename} · {formatBytes(part.size)}<br/><code>{part.sha256}</code></p>)}
      </details>
      <button className="btn btn--secondary btn--sm" aria-disabled={busy || undefined} disabled={file.compatibility?.level === "incompatible"}
        onClick={() => void search(query, file)}>{tr('models.library.add')}</button>
    </div>)}
  </section>
}
