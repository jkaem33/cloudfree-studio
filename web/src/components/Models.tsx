import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { ChevronLeft, CircleCheck, Cpu, ExternalLink, HardDrive, Menu, ShieldCheck, TriangleAlert } from 'lucide-react'
import { ApiError } from '../api/client'
import { modelsApi, type Hardware, type Model, type ModelLicense, type ModelList } from '../api/models'
import { errorText, useStudio } from '../state/studio'
import { useModelList } from '../state/models'
import {
  LOW_DISK_BYTES,
  actionsFor,
  backendText,
  fitLabel,
  fitReason,
  fitTone,
  formatBytes,
  formatPercent,
  formatRam,
  groupModels,
  isBusy,
  jobErrorText,
  jobFraction,
  lacksSpace,
  progressLine,
  roleText,
  stateLabel,
  stateTone,
  type ActionId,
  type GroupId,
} from '../lib/models'
import { engineGroupTitle, engineGroups } from '../lib/platform'
import { ConfirmDialog, ErrorNote, IconButton, Spinner, cx, useAnnounce, useToast } from './ui'
import { formatList, t as translate, useT } from '../i18n'
import '../styles/models.css'

/**
 * Models (/models): the in-app model manager. Lists the catalog for this computer grouped by
 * role, with size, license, hardware fit and install state; downloads (pause, resume, cancel),
 * checks against the catalog's sha256, moves models to the Trash and switches the chat model.
 * The network is only used for a download the person clicks (SPEC.md "Model manager").
 */
export function ModelsPage({
  active,
  showMenuButton,
  onOpenDrawer,
  drawerOpen,
  onBack,
}: {
  active: boolean
  showMenuButton: boolean
  onOpenDrawer: (e?: React.MouseEvent) => void
  drawerOpen?: boolean
  onBack: () => void
}) {
  const tr = useT()
  const { connection } = useStudio()
  const { list, error, reload, replace } = useModelList(active)
  const [hw, setHw] = useState<Hardware | null>(null)
  const [hwFailed, setHwFailed] = useState(false)
  const headingRef = useRef<HTMLHeadingElement>(null)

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
        <button type="button" className="btn btn--ghost btn--sm mm-back" onClick={onBack} aria-label={tr('models.page.backToSettingsLabel')}>
          <ChevronLeft width={16} height={16} strokeWidth={1.75} aria-hidden />
          {tr('models.page.backToSettings')}
        </button>
        <h1 className="pane-head__title" ref={headingRef} tabIndex={-1}>
          {tr('models.page.title')}
        </h1>
      </header>
      <div className="settings__scroll">
        <div className="settings__body mm__body">
          <p className="mm__intro">{tr('models.page.intro')}</p>
          <NetworkNote hosts={list?.catalog.hosts ?? null} />
          <HardwareSection hw={hw} failed={hwFailed} diskFree={list?.disk_free_bytes ?? hw?.disk_free_bytes ?? null} />
          {!list && !error && (
            <p className="settings__loading">
              <Spinner size={16} /> {tr('models.page.loading')}
            </p>
          )}
          {!list && error && <ErrorNote onRetry={() => void reload()}>{tr('models.page.loadFailed')} {error}</ErrorNote>}
          {list && <Catalog list={list} replace={replace} reload={reload} />}
        </div>
      </div>
    </main>
  )
}

function NetworkNote({ hosts }: { hosts: string[] | null }) {
  const tr = useT()
  const shown = hosts && hosts.length ? hosts : ['huggingface.co', 'github.com', 'static.libnnc.org']
  return (
    <section className="mm-note" aria-labelledby="mm-net-title">
      <ShieldCheck className="mm-note__icon" width={18} height={18} strokeWidth={1.75} aria-hidden />
      <div>
        <h2 className="mm-note__title" id="mm-net-title">
          {tr('models.network.title')}
        </h2>
        <p className="mm-note__body">{tr('models.network.body', { hosts: formatList(shown) })}</p>
      </div>
    </section>
  )
}

function HardwareSection({ hw, failed, diskFree }: { hw: Hardware | null; failed: boolean; diskFree: number | null }) {
  const tr = useT()
  const gpu = hw?.gpus.find((g) => g.vendor !== 'apple' && g.vram_bytes) ?? null
  return (
    <section className="set-sec" aria-labelledby="mm-hw-title">
      <h2 className="set-sec__title" id="mm-hw-title">
        {tr('models.hardware.title')}
      </h2>
      {failed && !hw && <p className="set-sec__intro">{tr('models.hardware.unknown')}</p>}
      {!failed && !hw && (
        <p className="settings__loading">
          <Spinner size={14} /> {tr('common.state.loading')}
        </p>
      )}
      {hw && (
        <ul className="mm-hw">
          <li>
            <Cpu width={15} height={15} strokeWidth={1.75} aria-hidden />
            <span>
              {[hw.cpu || hw.gpus[0]?.name || hw.arch, hw.unified_memory ? tr('models.hardware.unified', { size: formatRam(hw.ram_bytes) }) : tr('models.hardware.memory', { size: formatRam(hw.ram_bytes) })]
                .filter(Boolean)
                .join(' · ')}
            </span>
          </li>
          {gpu && (
            <li>
              <Cpu width={15} height={15} strokeWidth={1.75} aria-hidden />
              <span>{tr('models.hardware.gpu', { name: gpu.name, size: formatRam(gpu.vram_bytes) })}</span>
            </li>
          )}
          <li>
            <HardDrive width={15} height={15} strokeWidth={1.75} aria-hidden />
            <span>{diskFree != null ? tr('models.hardware.free', { size: formatBytes(diskFree) }) : tr('models.hardware.freeUnknown')}</span>
          </li>
          <li>
            <CircleCheck width={15} height={15} strokeWidth={1.75} aria-hidden />
            <span>{tr('models.hardware.backend', { backend: backendText(hw.recommended_backend) })}</span>
          </li>
        </ul>
      )}
    </section>
  )
}

type Ask =
  | { kind: 'remove'; model: Model }
  | { kind: 'switch'; model: Model }
  | { kind: 'cancel'; model: Model }
  | { kind: 'license'; model: Model }

function Catalog({ list, replace, reload }: { list: ModelList; replace: (m: Model) => void; reload: () => Promise<ModelList | null> }) {
  const tr = useT()
  const toast = useToast()
  const announce = useAnnounce()
  const [pending, setPending] = useState<Record<string, ActionId | 'license'>>({})
  const [rowError, setRowError] = useState<Record<string, string>>({})
  const [ask, setAsk] = useState<Ask | null>(null)
  const [askBusy, setAskBusy] = useState(false)
  const [askError, setAskError] = useState<string | null>(null)
  const byId = new Map(list.models.map((m) => [m.id, m]))
  const activeModel = list.active.chat ? byId.get(list.active.chat) ?? null : null
  const groups = groupModels(list.models)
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

  const focusRow = (id: string) =>
    requestAnimationFrame(() =>
      document.querySelector<HTMLElement>(`[data-model-id="${CSS.escape(id)}"] .mm-row__actions button:not([aria-disabled="true"])`)?.focus(),
    )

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
        const done = m.job?.bytes_done ?? m.size_bytes - m.missing_bytes
        if (done > 0) {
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
        await startDownload(m, true)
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
  const row = (m: Model, level: 3 | 4 = 3) => (
    <ModelRow
      key={m.id}
      model={m}
      byId={byId}
      free={free}
      pending={pending[m.id] ?? null}
      error={rowError[m.id] ?? null}
      onAction={(a) => void onAction(m, a)}
      level={level}
    />
  )

  return (
    <>
      <section className="set-sec" aria-labelledby="mm-active-title">
        <h2 className="set-sec__title" id="mm-active-title">
          {tr('models.active.title')}
        </h2>
        {activeModel ? (
          <p className="mm-active">
            <span className="dot dot--ok" aria-hidden />
            <span>
              {tr('models.active.current', { name: fullName(activeModel) })}{' '}
              {tr('models.active.via', { backend: backendText(activeModel.backend) })}
            </span>
          </p>
        ) : (
          <p className="mm-active mm-active--none">
            <TriangleAlert width={15} height={15} strokeWidth={1.75} aria-hidden />
            <span>{list.models.some((m) => m.roles.includes('chat') && m.state === 'installed') ? tr('models.active.noneChosen') : tr('models.active.none')}</span>
          </p>
        )}
        {list.active.source === 'env' && <p className="set-sec__intro">{tr('models.active.fromEnv')}</p>}
        {lowDisk && (
          <p className="mm-warn" role="note">
            <TriangleAlert width={15} height={15} strokeWidth={1.75} aria-hidden />
            <span>{tr('models.disk.low', { free: formatBytes(free), need: formatBytes(LOW_DISK_BYTES) })}</span>
          </p>
        )}
      </section>

      {sdImages.length > 0 && (
        <section className="set-sec" aria-labelledby="mm-image-title">
          <h2 className="set-sec__title" id="mm-image-title">
            {tr('platform.models.imageTitle')}
          </h2>
          {activeImage ? (
            <p className="mm-active">
              <span className="dot dot--ok" aria-hidden />
              <span>
                {tr('platform.models.activeImage', { name: fullName(activeImage) })}{' '}
                {tr('models.active.via', { backend: backendText(activeImage.backend) })}
              </span>
            </p>
          ) : (
            <p className="mm-active mm-active--none">
              <TriangleAlert width={15} height={15} strokeWidth={1.75} aria-hidden />
              <span>{tr('platform.models.activeImageNone')}</span>
            </p>
          )}
        </section>
      )}

      {groups.map((g) => {
        if (g.models.length === 0) return null
        // engines with several builds per program (Windows, Linux): one sub-list per program
        const sub = g.id === 'engines' ? engineGroups(g.models) : null
        return (
          <Group key={g.id} id={g.id} hint={sub ? tr('platform.models.engineGroupHint') : undefined} plain={!!sub}>
            {sub
              ? sub.map((eg) => <EngineSubgroup key={eg.backend} backend={eg.backend}>{eg.models.map((m) => row(m, 4))}</EngineSubgroup>)
              : g.models.map((m) => row(m))}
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
              size: formatBytes(ask.model.size_bytes - ask.model.missing_bytes),
            })}
          </p>
        )}
        {ask?.kind === 'switch' && (
          <p>
            {activeModel
              ? tr('models.confirm.switchBody', { current: fullName(activeModel), name: fullName(ask.model) })
              : tr('models.confirm.switchBodyNone', { name: fullName(ask.model) })}
          </p>
        )}
        {ask?.kind === 'cancel' && (
          <p>{tr('models.confirm.cancelBody', { size: formatBytes(ask.model.job?.bytes_done ?? ask.model.size_bytes - ask.model.missing_bytes) })}</p>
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

function Group({ id, children, hint: ownHint, plain = false }: { id: GroupId; children: ReactNode; hint?: string; plain?: boolean }) {
  const tr = useT()
  const headingId = useId()
  const title =
    id === 'chat' ? tr('models.group.chat') : id === 'image' ? tr('models.group.image') : id === 'extras' ? tr('models.group.extras') : tr('models.group.engines')
  const hint =
    ownHint ??
    (id === 'chat'
      ? tr('models.group.chatHint')
      : id === 'image'
        ? tr('models.group.imageHint')
        : id === 'extras'
          ? tr('models.group.extrasHint')
          : tr('models.group.enginesHint'))
  return (
    <section className="set-sec mm-group" aria-labelledby={headingId}>
      <h2 className="set-sec__title" id={headingId}>
        {title}
      </h2>
      <p className="set-sec__intro">{hint}</p>
      {plain ? children : <ul className="mm-list">{children}</ul>}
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
  model: m,
  byId,
  free,
  pending,
  error,
  onAction,
  level = 3,
}: {
  model: Model
  byId: Map<string, Model>
  free: number | null
  pending: ActionId | 'license' | null
  error: string | null
  onAction: (a: ActionId) => void
  /** Heading level of the name: 4 inside an engine program's sub-list. */
  level?: 3 | 4
}) {
  const Name = level === 4 ? 'h4' : 'h3'
  const tr = useT()
  const nameId = useId()
  const stateId = useId()
  const spaceId = useId()
  const actions = actionsFor(m)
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
  const reason = fit ? fitReason(m) : null

  return (
    <li className={cx('mm-row', m.active && 'is-active')} data-model-id={m.id}>
      <div className="mm-row__main">
        <div className="mm-row__head">
          <Name className="mm-row__name" id={nameId}>
            {m.name}
            <span className="mm-row__variant"> · {m.variant}</span>
          </Name>
          <span className="mm-row__badges">
            {m.active && <span className="mm-badge mm-badge--active">{tr('models.badge.active')}</span>}
            {m.recommended && !m.active && <span className="mm-badge">{tr('models.badge.recommended')}</span>}
            {fit && <span className={cx('mm-badge', `mm-badge--${fitTone(fit.fit)}`)}>{fitLabel(fit.fit)}</span>}
          </span>
        </div>
        {m.description && <p className="mm-row__desc">{m.description}</p>}
        <p className="mm-row__meta">
          <span className="mm-row__size">{formatBytes(m.size_bytes)}</span>
          <span aria-hidden> · </span>
          <span>{roleText(m)}</span>
          {m.role !== 'engine' && m.backend && (
            <>
              <span aria-hidden> · </span>
              <span>{backendText(m.backend)}</span>
            </>
          )}
          {m.vision && m.role === 'chat' && (
            <>
              <span aria-hidden> · </span>
              <span>{tr('models.badge.vision')}</span>
            </>
          )}
          <span aria-hidden> · </span>
          <LicenseLink license={m.license} />
          {m.license.requires_acceptance && (
            <span className={cx('mm-row__lic', m.license.accepted && 'is-ok')}>
              {' '}
              ({m.license.accepted ? tr('models.meta.licenseAccepted') : tr('models.license.needed')})
            </span>
          )}
        </p>
        {reason && fit && fit.fit !== 'good' && <p className={cx('mm-row__fit', `mm-row__fit--${fitTone(fit.fit)}`)}>{reason}</p>}
        {m.roles.includes('chat') && m.role !== 'chat' && <p className="mm-row__note">{tr('models.badge.alsoChat')}</p>}
        {m.state !== 'installed' && missingEngines.length > 0 && (
          <p className="mm-row__note">
            {formatList(missingEngines.map((e) => tr('models.meta.needs', { name: e.name, size: formatBytes(e.size_bytes) })))}
          </p>
        )}
        {m.state === 'installed' && usedEngines.length > 0 && m.role === 'chat' && (
          <p className="mm-row__note">{tr('models.meta.needsInstalled', { name: usedEngines.map((e) => e.name).join(', ') })}</p>
        )}

        <p className={cx('mm-state', `mm-state--${tone}`)} id={stateId}>
          <span className={cx('dot', tone === 'ok' && 'dot--ok', tone === 'wait' && 'dot--warn', tone === 'err' && 'dot--err', tone === 'busy' && 'mm-dot--busy')} aria-hidden />
          <span className="mm-state__label">{stateLabel(m)}</span>
          {m.state === 'partial' && m.missing_bytes > 0 && <span className="mm-state__sub">{tr('models.meta.missing', { size: formatBytes(m.missing_bytes) })}</span>}
          {m.job && (busy || m.state === 'paused') && <span className="mm-state__sub">{progressLine(m)}</span>}
        </p>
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
        {error && <ErrorNote>{error}</ErrorNote>}
      </div>
      {actions.length > 0 && (
        <div className="mm-row__actions">
          {actions.map((a, i) => (
            <ActionButton
              key={a}
              action={a}
              model={m}
              primary={
                i === 0 && (a === 'download' || a === 'resume' || a === 'retry' || a === 'downloadRest' || a === 'downloadAgain' || a === 'useForChat' || a === 'useForImages')
              }
              pending={pending === a || (pending === 'download' && a === 'downloadAgain')}
              blocked={!!pending || ((a === 'download' || a === 'downloadRest' || a === 'resume' || a === 'retry' || a === 'downloadAgain') && needsSpace)}
              describedBy={`${nameId}${needsSpace ? ` ${spaceId}` : ''}`}
              onClick={() => onAction(a)}
            />
          ))}
        </div>
      )}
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
  const kind = action === 'remove' ? 'btn--ghost-danger' : primary ? 'btn--secondary mm-btn--main' : action === 'cancel' ? 'btn--ghost' : 'btn--secondary'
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

export function LicenseLink({ license }: { license: Pick<ModelLicense, 'name' | 'url'> }) {
  const tr = useT()
  if (!license.url) return <span>{tr('models.meta.license', { name: license.name })}</span>
  return (
    <a className="mm-link" href={license.url} target="_blank" rel="noopener noreferrer" aria-label={tr('models.meta.licenseOpens', { name: tr('models.meta.license', { name: license.name }) })}>
      {tr('models.meta.license', { name: license.name })}
      <ExternalLink width={12} height={12} strokeWidth={1.75} aria-hidden />
    </a>
  )
}

/** The license step: the license is named and linked; the button is the acceptance. */
function LicenseDialog({
  model,
  busy,
  error,
  onCancel,
  onAccept,
}: {
  model: Model | null
  busy: boolean
  error: string | null
  onCancel: () => void
  onAccept: () => void
}) {
  const tr = useT()
  const last = useRef<Model | null>(null)
  if (model) last.current = model
  const m = model ?? last.current
  return (
    <ConfirmDialog
      open={!!model}
      title={m ? tr('models.license.title', { name: m.name }) : ''}
      confirmLabel={tr('models.license.accept')}
      busy={busy}
      error={error}
      onCancel={onCancel}
      onConfirm={onAccept}
    >
      {m && (
        <>
          <p>{tr('models.license.body', { name: m.name, license: m.license.name })}</p>
          <p className="mm-lic__restricted">{tr('models.license.restricted')}</p>
          <p>
            <a className="mm-link" href={m.license.url} target="_blank" rel="noopener noreferrer">
              {tr('models.license.read', { license: m.license.name })}
              <ExternalLink width={12} height={12} strokeWidth={1.75} aria-hidden />
            </a>
          </p>
        </>
      )}
    </ConfirmDialog>
  )
}

