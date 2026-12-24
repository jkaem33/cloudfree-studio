import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { ChevronDown, ArrowUp, ChevronRight, Folder, FolderCheck, X } from 'lucide-react'
import { backupApi, type BackupEvery, type BackupFolders, type BackupKind, type BackupPlan, type BackupView } from '../api/backup'
import { formatDate, useT } from '../i18n'
import { flush } from '../lib/persist'
import { errorText } from '../state/studio'
import { formatBytes } from '../lib/models'
import { fullDate } from '../lib/format'
import { Section } from './Settings'
import { ConfirmDialog, ErrorNote, IconButton, Spinner, cx, useAnnounce, useToastHost } from './ui'
import './backup.css'

const INCLUDED = ['chats', 'images', 'projects', 'workspace', 'schedules', 'settings'] as const
const LEFT_OUT = ['models', 'trash', 'folders', 'rebuilt', 'token'] as const

/**
 * Settings › "Backup": copy everything a person made to a folder, check such a copy, put it back.
 * The work runs on the server; this page only starts it and shows what GET /api/backup says.
 */
export function BackupSection({ active }: { active: boolean }) {
  const t = useT()
  const announce = useAnnounce()
  const id = useId()
  const [view, setView] = useState<BackupView | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [picking, setPicking] = useState<BackupKind | 'auto' | null>(null)
  /** Rhythm chosen before there is a folder: it counts once the folder is chosen. */
  const [wanted, setWanted] = useState<BackupEvery>('day')
  const [plan, setPlan] = useState<{ folder: string; plan: BackupPlan } | null>(null)
  const [ask, setAsk] = useState<string | null>(null)
  const [restarting, setRestarting] = useState(false)
  const planRef = useRef<HTMLHeadingElement>(null)
  const stateRef = useRef<HTMLDivElement>(null)

  const load = useCallback(async (signal?: AbortSignal) => {
    try {
      const next = await backupApi.state(signal)
      if (!signal?.aborted) setView(next)
    } catch (err) {
      if (!signal?.aborted) setError(errorText(err))
    }
  }, [])

  const running = view?.running ?? null
  const waits = !!view?.auto && view.auto.every !== 'off'
  useEffect(() => {
    if (!active) return
    const controller = new AbortController()
    void load(controller.signal)
    // the automatic one starts without a click: look now and then while the page is open
    const every = running ? 700 : waits ? 15_000 : 0
    const timer = every ? window.setInterval(() => void load(controller.signal), every) : undefined
    return () => {
      controller.abort()
      window.clearInterval(timer)
    }
  }, [active, load, running?.kind, running?.path, waits]) // eslint-disable-line react-hooks/exhaustive-deps

  const last = view?.last ?? null
  const result = !last ? '' : !last.ok ? `${t(`backup.failed.${last.kind}`)}. ${last.detail ?? ''}`
    : last.kind === 'restore' ? t('backup.pending.title')
    : t(`backup.done.${last.kind}`, { count: last.files ?? 0 })
  useEffect(() => {
    if (result) announce(result)
  }, [last?.at]) // eslint-disable-line react-hooks/exhaustive-deps

  // The restart can be too quick for the page to notice: wait for its result, then start over
  useEffect(() => {
    if (!restarting) return
    const timer = window.setInterval(() => {
      backupApi.state().then((next) => {
        if (!next.pending) window.location.reload()
      }).catch(() => undefined) // not back yet
    }, 700)
    return () => window.clearInterval(timer)
  }, [restarting])

  // What runs and how it ended stands below the three rows: bring it into view when it changes
  const started = useRef(false)
  useEffect(() => {
    if (started.current) stateRef.current?.scrollIntoView({ block: 'nearest' })
  }, [running?.kind, last?.at])

  useEffect(() => {
    if (plan) planRef.current?.focus()
  }, [plan])

  const act = async (work: () => Promise<BackupView | void>) => {
    setBusy(true)
    setError(null)
    try {
      const next = await work()
      if (next) setView(next)
      return true
    } catch (err) {
      setError(errorText(err))
      return false
    } finally {
      setBusy(false)
    }
  }
  const start = (kind: BackupKind, path: string) =>
    act(async () => {
      started.current = true
      if (kind !== 'verify') await flush() // the last changes of this page belong into the copy
      return backupApi.start(kind, path)
    })

  const choose = async (path: string) => {
    const kind = picking
    setPicking(null)
    if (kind === 'create') await act(async () => setPlan({ folder: path, plan: await backupApi.plan(path) }))
    else if (kind === 'verify') await start('verify', path)
    else if (kind === 'restore') setAsk(path)
    else if (kind === 'auto') await act(() => backupApi.auto({ every: wanted, path }))
  }

  const restart = () =>
    act(async () => {
      await flush()
      await backupApi.restart()
      setRestarting(true)
    })

  if (view && !view.allowed) {
    return (
      <Section title={t('backup.title')}>
        <p className="bk__text">{view.reason}</p>
      </Section>
    )
  }
  const row = (kind: 'create' | 'verify' | 'restore') => (
    <div className="set-row">
      <div className="set-row__text">
        <span className="set-row__label" id={`${id}-${kind}`}>
          {t(`backup.${kind}.label`)}
        </span>
        <p className="set-row__hint" id={`${id}-${kind}-h`}>
          {t(`backup.${kind}.hint`)}
        </p>
      </div>
      <div className="set-row__control">
        <button
          type="button"
          className="btn btn--secondary btn--sm"
          aria-describedby={`${id}-${kind} ${id}-${kind}-h`}
          disabled={!view || !!running || busy || restarting}
          onClick={() => setPicking(kind)}
        >
          {t(`backup.${kind}.action`)}
        </button>
      </div>
    </div>
  )
  const share = running && running.total > 0 ? Math.min(1, running.done / running.total) : 0
  const tight = plan?.plan.free != null && plan.plan.needed > plan.plan.free

  const auto = view?.auto
  const setEvery = (every: BackupEvery) => {
    if (every !== 'off' && !auto?.path) {
      setWanted(every)
      setPicking('auto')
    } else void act(() => backupApi.auto({ every }))
  }

  return (
    <Section title={t('backup.title')}>
      {row('create')}
      {plan && !running && (
        <div className="bk-card">
          <h3 className="bk-card__title" ref={planRef} tabIndex={-1}>
            {t('backup.create.planTitle')}
          </h3>
          <dl className="set-facts">
            <div>
              <dt>{t('backup.create.where')}</dt>
              <dd className="bk__path">{plan.plan.path}</dd>
            </div>
            <div>
              <dt>{t('backup.create.sizeLabel')}</dt>
              <dd>{t('backup.create.size', { count: plan.plan.files, size: formatBytes(plan.plan.bytes) })}</dd>
            </div>
            <div>
              <dt>{t('backup.create.free')}</dt>
              <dd>{formatBytes(plan.plan.free)}</dd>
            </div>
          </dl>
          {plan.plan.same_drive && <p className="bk__text">{t('backup.create.sameDrive')}</p>}
          {tight && <ErrorNote>{t('backup.create.noRoom')}</ErrorNote>}
          <div className="bk-card__actions">
            <button
              type="button"
              className="btn btn--primary btn--sm"
              disabled={busy || tight}
              onClick={async () => {
                if (await start('create', plan.folder)) setPlan(null)
              }}
            >
              {t('backup.create.go')}
            </button>
            <button type="button" className="btn btn--secondary btn--sm" disabled={busy} onClick={() => setPicking('create')}>
              {t('backup.create.elsewhere')}
            </button>
            <button type="button" className="btn btn--ghost btn--sm" disabled={busy} onClick={() => setPlan(null)}>
              {t('common.action.cancel')}
            </button>
          </div>
        </div>
      )}
      {auto && (
        <>
          <div className="set-row">
            <div className="set-row__text">
              <label className="set-row__label" htmlFor={`${id}-every`}>
                {t('backup.auto.label')}
              </label>
              <p className="set-row__hint" id={`${id}-every-h`}>
                {t('backup.auto.hint')}
              </p>
            </div>
            <div className="set-row__control">
              <span className="cs-select-wrap">
                <select
                  id={`${id}-every`}
                  className="input cs-select set-select"
                  aria-describedby={`${id}-every-h`}
                  value={auto.every}
                  disabled={busy || restarting}
                  onChange={(e) => setEvery(e.target.value as BackupEvery)}
                >
                  {(['off', 'day', 'week'] as const).map((every) => (
                    <option key={every} value={every}>
                      {t(`backup.auto.every.${every}`)}
                    </option>
                  ))}
                </select>
                <ChevronDown className="cs-select-wrap__chev" width={15} height={15} strokeWidth={1.75} aria-hidden />
              </span>
            </div>
          </div>
          {auto.every !== 'off' && (
            <div className="bk-card">
              <dl className="set-facts">
                <div>
                  <dt>{t('backup.create.where')}</dt>
                  <dd className="bk__path">{auto.path}</dd>
                </div>
                <div>
                  <dt>{t('backup.auto.last')}</dt>
                  <dd>{auto.last ? fullDate(auto.last) : t('backup.auto.never')}</dd>
                </div>
                <div>
                  <dt>{t('backup.auto.next')}</dt>
                  <dd>
                    {!auto.connected ? t('backup.auto.away')
                      : auto.next && Date.parse(auto.next) > Date.now() ? t('backup.auto.from', { date: fullDate(auto.next) })
                      : t('backup.auto.soon')}
                  </dd>
                </div>
                <div>
                  <dt>
                    <label htmlFor={`${id}-keep`}>{t('backup.auto.keep')}</label>
                  </dt>
                  <dd>
                    <span className="cs-select-wrap">
                      <select
                        id={`${id}-keep`}
                        className="input cs-select"
                        aria-describedby={`${id}-keep-h`}
                        value={auto.keep}
                        disabled={busy || restarting}
                        onChange={(e) => void act(() => backupApi.auto({ every: auto.every, keep: Number(e.target.value) }))}
                      >
                        {auto.keep_choices.map((n) => (
                          <option key={n} value={n}>
                            {t('backup.auto.keepCount', { count: n })}
                          </option>
                        ))}
                      </select>
                      <ChevronDown className="cs-select-wrap__chev" width={15} height={15} strokeWidth={1.75} aria-hidden />
                    </span>
                  </dd>
                </div>
              </dl>
              <p className="bk__text" id={`${id}-keep-h`}>{t('backup.auto.keepHint')}</p>
              {auto.error && <ErrorNote>{t('backup.auto.failed', { reason: auto.error })}</ErrorNote>}
              <div className="bk-card__actions">
                <button
                  type="button"
                  className="btn btn--secondary btn--sm"
                  disabled={busy || restarting}
                  onClick={() => {
                    setWanted(auto.every)
                    setPicking('auto')
                  }}
                >
                  {t('backup.create.elsewhere')}
                </button>
              </div>
            </div>
          )}
        </>
      )}
      <details className="bk-list">
        <summary>{t('backup.included.title')}</summary>
        <h3>{t('backup.included.yes')}</h3>
        <ul>
          {INCLUDED.map((key) => (
            <li key={key}>{t(`backup.included.${key}`)}</li>
          ))}
        </ul>
        <h3>{t('backup.included.no')}</h3>
        <ul>
          {LEFT_OUT.map((key) => (
            <li key={key}>{t(`backup.included.${key}`)}</li>
          ))}
        </ul>
        <p>{t('backup.included.open')}</p>
      </details>
      {row('verify')}
      {row('restore')}

      <div ref={stateRef}>
        {error && <ErrorNote>{error}</ErrorNote>}
        {running && (
          <div className="bk-card">
            <p className="bk-card__title">
              <Spinner size={14} /> {t(`backup.run.${running.kind}`)}
            </p>
            <div
              className="upd__progress"
              role="progressbar"
              aria-label={t(`backup.run.${running.kind}`)}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={Math.round(share * 100)}
            >
              <i style={{ transform: `scaleX(${share})` }} />
            </div>
            {running.total > 0 && (
              <p className="bk__text">{t('backup.run.of', { done: formatBytes(running.done), total: formatBytes(running.total) })}</p>
            )}
            <div className="bk-card__actions">
              <button type="button" className="btn btn--secondary btn--sm" disabled={busy} onClick={() => void act(backupApi.cancel)}>
                {t('common.action.cancel')}
              </button>
            </div>
          </div>
        )}
        {!running && last && !last.ok && (
          <ErrorNote>
            <strong>{t(`backup.failed.${last.kind}`)}</strong>
            <p className="bk__path">{last.detail}</p>
          </ErrorNote>
        )}
        {!running && last?.ok && last.kind !== 'restore' && (
          <div className="bk-card">
            <p>{result}</p>
            <p className="bk__text bk__path">{last.path}</p>
          </div>
        )}
        {view?.pending && !running && (
          <div className="bk-card">
            <h3 className="bk-card__title">{t('backup.pending.title')}</h3>
            {/* A backup of the first 3.0 builds has no date */}
            <p>{view.pending.created_at ? t('backup.pending.made', { date: formatDate(view.pending.created_at) }) : t('backup.pending.madeNoDate')}</p>
            <p className="bk__text bk__path">{view.pending.from}</p>
            {restarting ? (
              <p role="status">
                <Spinner size={14} /> {t('backup.pending.restarting')}
              </p>
            ) : (
              <>
                {view.restart === 'manual' && <p>{t('backup.pending.manual')}</p>}
                <div className="bk-card__actions">
                  {view.restart === 'auto' && (
                    <button type="button" className="btn btn--primary btn--sm" disabled={busy} onClick={() => void restart()}>
                      {t('backup.pending.restart')}
                    </button>
                  )}
                  <button type="button" className="btn btn--secondary btn--sm" disabled={busy} onClick={() => void act(backupApi.cancel)}>
                    {t('backup.pending.giveUp')}
                  </button>
                </div>
              </>
            )}
          </div>
        )}
      </div>
      {!!view?.kept.length && (
        <div className="bk-kept">
          <h3 className="set-row__label">{t('backup.kept.title')}</h3>
          <p className="set-row__hint">{t('backup.kept.hint')}</p>
          <ul>
            {view.kept.map((folder) => (
              <li key={folder.path}>
                <span className="bk__path">{folder.path}</span>
                {folder.ready ? (
                  <button
                    type="button"
                    className="btn btn--secondary btn--sm"
                    disabled={!!running || busy || restarting}
                    aria-label={t('backup.kept.backLabel', { name: folder.name })}
                    onClick={() => setAsk(folder.path)}
                  >
                    {t('backup.kept.back')}
                  </button>
                ) : (
                  <span className="bk__text">{t('backup.kept.notReady')}</span>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}

      <BackupPicker kind={picking} onClose={() => setPicking(null)} onChoose={(path) => void choose(path)} />
      <ConfirmDialog
        open={ask !== null}
        title={t('backup.restore.askTitle')}
        confirmLabel={t('backup.restore.go')}
        busy={busy}
        error={error}
        onCancel={() => {
          setAsk(null)
          setError(null)
        }}
        onConfirm={async () => {
          if (ask && (await start('restore', ask))) setAsk(null)
        }}
      >
        <p className="bk__path">{ask}</p>
        <p>{t('backup.restore.askWhat')}</p>
        <p>{t('backup.restore.askKept')}</p>
        <p>{t('backup.restore.askSchedules')}</p>
      </ConfirmDialog>
    </Section>
  )
}

/** Choose a folder below home or on an external drive (names only, like in Knowledge). */
function BackupPicker({ kind, onClose, onChoose }: { kind: BackupKind | 'auto' | null; onClose: () => void; onChoose: (path: string) => void }) {
  const t = useT()
  const ref = useRef<HTMLDialogElement>(null)
  const listRef = useRef<HTMLUListElement>(null)
  const request = useRef<AbortController | null>(null)
  const titleId = useId()
  const [listing, setListing] = useState<BackupFolders | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  // the texts stay while the dialog closes
  const [shown, setShown] = useState<BackupKind | 'auto'>('create')
  const makes = shown === 'create' || shown === 'auto'
  const open = kind !== null
  if (kind && kind !== shown) setShown(kind)
  useToastHost(ref, open)

  const go = useCallback(async (path: string | null, focusList = false) => {
    request.current?.abort()
    const controller = new AbortController()
    request.current = controller
    setLoading(true)
    setError(null)
    try {
      setListing(await backupApi.folders(path, controller.signal))
      if (focusList) requestAnimationFrame(() => listRef.current?.querySelector('button')?.focus())
      return true
    } catch (err) {
      if (!controller.signal.aborted) setError(errorText(err))
      return false
    } finally {
      if (!controller.signal.aborted) setLoading(false)
    }
  }, [])

  const here = listing?.path ?? null
  useEffect(() => {
    const dialog = ref.current
    if (!dialog) return
    if (open && !dialog.open) {
      dialog.showModal()
      // Where the person was last; home if that drive is gone
      void go(here).then((there) => there || here === null || go(null))
    }
    if (!open && dialog.open) dialog.close()
  }, [open, go]) // eslint-disable-line react-hooks/exhaustive-deps

  const usable = !!listing && !loading && (makes ? listing.writable : listing.backup)
  const note = !listing ? '' : t(
    makes ? (listing.writable ? 'backup.picker.hereNew' : 'backup.picker.noWrite')
      : listing.backup ? 'backup.picker.found' : 'backup.picker.open')

  return (
    <dialog
      ref={ref}
      className="confirm fp-dialog"
      aria-labelledby={titleId}
      onCancel={(e) => {
        e.preventDefault()
        e.stopPropagation()
        onClose()
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') e.stopPropagation()
      }}
      onClick={(e) => {
        if (e.target === ref.current) onClose()
      }}
    >
      <div className="fp-dialog__box">
        <header className="ci-dialog__head">
          <h2 id={titleId} className="ci-dialog__title">
            {t(`backup.picker.${shown}`)}
          </h2>
          <IconButton label={t('common.action.close')} onClick={onClose}>
            <X width={18} height={18} aria-hidden />
          </IconButton>
        </header>
        {!!listing?.places.length && (
          <div className="fp-shortcuts" role="group" aria-label={t('backup.picker.places')}>
            {listing.places.map((place) => (
              <button
                key={place.path}
                type="button"
                className={cx('chip', here === place.path && 'is-on')}
                aria-pressed={here === place.path}
                onClick={() => void go(place.path)}
              >
                {place.name}
              </button>
            ))}
          </div>
        )}
        <div className="fp-where">
          <IconButton
            label={t('backup.picker.up')}
            size="sm"
            disabled={!listing?.parent || loading}
            onClick={() => listing?.parent && void go(listing.parent, true)}
          >
            <ArrowUp width={16} height={16} strokeWidth={1.75} aria-hidden />
          </IconButton>
          <span className="fp-where__path" aria-live="polite">
            {listing?.display ?? '~'}
          </span>
          {loading && <Spinner size={14} label={t('backup.picker.loading')} />}
        </div>
        <ul className="fp-list" ref={listRef} aria-label={t('backup.picker.list', { name: listing?.name ?? '~' })} aria-busy={loading}>
          {listing?.folders.map((folder) => (
            <li key={folder.path}>
              <button type="button" className="fp-item" onClick={() => void go(folder.path, true)}>
                {folder.backup ? (
                  <FolderCheck width={16} height={16} strokeWidth={1.75} aria-hidden />
                ) : (
                  <Folder width={16} height={16} strokeWidth={1.75} aria-hidden />
                )}
                <span className="fp-item__name">{folder.name}</span>
                {folder.backup && <span className="bk-badge">{t('backup.picker.isBackup')}</span>}
                <ChevronRight width={15} height={15} strokeWidth={1.75} aria-hidden className="fp-item__chev" />
              </button>
            </li>
          ))}
          {listing?.folders.length === 0 && <li className="fp-empty">{t('backup.picker.empty')}</li>}
          {!!listing?.more && <li className="fp-empty">{t('backup.picker.more', { count: listing.more })}</li>}
        </ul>
        {error && <ErrorNote>{error}</ErrorNote>}
        <p className="ci-dialog__note" role="status">
          {note}
        </p>
        <div className="confirm__actions">
          <button type="button" className="btn btn--secondary" onClick={onClose}>
            {t('common.action.cancel')}
          </button>
          <button type="button" className="btn btn--primary" disabled={!usable} onClick={() => here && onChoose(here)}>
            {t(makes ? 'backup.picker.choose' : 'backup.picker.use')}
          </button>
        </div>
      </div>
    </dialog>
  )
}
