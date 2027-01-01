import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { Download, ExternalLink, RefreshCw } from 'lucide-react'
import { api } from '../api/client'
import type { UpdateReason, UpdateStep, UpdateView } from '../api/types'
import { errorText } from '../state/studio'
import { startCommand } from '../lib/platform'
import { formatDate, formatRelativeTime, useT, type MessageKey } from '../i18n'
import { ConfirmDialog, ErrorNote, Spinner, useAnnounce } from './ui'
import { Section } from './Settings'
import { StartHint } from './StartHint'

const REASON: Record<UpdateReason, MessageKey> = {
  not_git: 'shell.settings.about.reason.not_git',
  no_git: 'shell.settings.about.reason.no_git',
  not_on_release: 'shell.settings.about.reason.not_on_release',
  dirty: 'shell.settings.about.reason.dirty',
  no_script: 'shell.settings.about.reason.no_script',
  unsupported: 'shell.settings.about.reason.unsupported',
}

const STEP: Record<UpdateStep, MessageKey> = {
  fetch: 'shell.settings.about.step.fetch',
  checkout: 'shell.settings.about.step.checkout',
  python: 'shell.settings.about.step.python',
  web: 'shell.settings.about.step.web',
}
const STEP_INDEX: Record<UpdateStep, number> = { fetch: 1, checkout: 2, python: 3, web: 4 }

/** Only links below the release page are opened (the server checks this too). */
function safeReleaseUrl(url: string | null | undefined, releases: string): string | null {
  if (!url || !releases) return null
  return url.startsWith(`${releases}/`) || url === releases ? url : null
}

/** "v2.1.1" → "2.1.1" for the texts; the tag stays for the request. */
function plainVersion(v: string | null | undefined): string {
  return (v ?? '').replace(/^v/, '')
}

/**
 * Settings › "About & updates" (2.1). The version and how Studio was installed come from
 * GET /api/update, which never touches the network. Only the button "Check for updates" asks
 * GitHub (POST /api/update/check): never on opening the page, on an interval or on focus.
 * A failed check shows the error, never "up to date". A git install on a release tag with a
 * clean tree can update itself in two confirmed steps: install, then restart. After a failure
 * there are three ways on: once more, back, or the restart, which completes it or goes back.
 * A ready-made app gets its one file of the release and the steps for this system.
 */
export function UpdateSection({
  active,
  version,
  applyState: statusApply,
  os,
}: {
  active: boolean
  /** status.version, shown until /api/update answered. */
  version?: string | null
  /** status.update.apply: an update started elsewhere (another tab) shows up here too. */
  applyState?: string | null
  /** status.features.platform.os */
  os?: string | null
}) {
  const tr = useT()
  const announce = useAnnounce()
  const [view, setView] = useState<UpdateView | null>(null)
  const [loadFailed, setLoadFailed] = useState(false)
  const [checking, setChecking] = useState(false)
  const [checkError, setCheckError] = useState<string | null>(null)
  /** The version a dialog asks about: the new one, or the one to go back to. */
  const [askApply, setAskApply] = useState<string | null>(null)
  const [applying, setApplying] = useState(false)
  const [applyError, setApplyError] = useState<string | null>(null)
  const [askRestart, setAskRestart] = useState(false)
  const [restarting, setRestarting] = useState(false)
  const [restartError, setRestartError] = useState<string | null>(null)
  const [restarted, setRestarted] = useState<'auto' | 'manual' | null>(null)
  const logRef = useRef<HTMLPreElement>(null)
  const id = useId()

  const load = useCallback(async () => {
    try {
      const v = await api.update()
      setView(v)
      setLoadFailed(false)
      return v
    } catch {
      setLoadFailed(true)
      return null
    }
  }, [])

  // the page opened: what is installed (local only, no network)
  useEffect(() => {
    if (active) void load()
  }, [active, load])

  // while an update runs: follow it once a second (local only)
  const applyState = view?.apply.state
  useEffect(() => {
    if (!active || applyState !== 'running') return
    const timer = window.setInterval(() => {
      void load().then((v) => {
        if (v && v.apply.state === 'done') announce(tr('shell.settings.about.done', { version: plainVersion(v.apply.target) }))
        if (v && v.apply.state === 'failed') announce(tr('shell.settings.about.failed'))
      })
    }, 1000)
    return () => window.clearInterval(timer)
  }, [active, applyState, load, announce, tr])

  // another tab or window started an update: when the status says so, look again (once per change)
  const seenApply = useRef(statusApply)
  useEffect(() => {
    if (seenApply.current === statusApply) return
    seenApply.current = statusApply
    if (active && statusApply) void load()
  }, [active, statusApply, load])

  // keep the newest output line in sight
  const tailLength = view?.apply.log_tail.length ?? 0
  useEffect(() => {
    const el = logRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [tailLength])

  /** The only place that asks GitHub: a click on "Check for updates". */
  const check = async () => {
    if (checking) return
    setChecking(true)
    setCheckError(null)
    try {
      const v = await api.checkUpdate()
      setView(v)
      const c = v.check
      if (c?.state === 'ok') {
        announce(c.newer ? tr('shell.settings.about.newer', { version: plainVersion(c.latest) }) : tr('shell.settings.about.upToDate', { version: v.current }))
      }
    } catch (err) {
      setCheckError(errorText(err))
    } finally {
      setChecking(false)
    }
  }

  const apply = async (tag: string | null | undefined) => {
    if (!tag || applying) return
    setApplying(true)
    setApplyError(null)
    try {
      setView(await api.applyUpdate(tag))
      setAskApply(null)
      announce(tr('shell.settings.about.running', { version: plainVersion(tag) }))
    } catch (err) {
      setApplyError(errorText(err))
    } finally {
      setApplying(false)
    }
  }

  const restart = async () => {
    if (restarting) return
    setRestarting(true)
    setRestartError(null)
    try {
      const r = await api.restartForUpdate()
      setAskRestart(false)
      setRestarted(r.mode)
      announce(r.mode === 'auto' ? tr('shell.settings.about.restartingAuto') : tr('shell.settings.about.restartingManual', { command: startCommand() }))
    } catch (err) {
      setRestartError(errorText(err))
    } finally {
      setRestarting(false)
    }
  }

  const current = view?.current ?? version ?? null
  const check_ = view?.check ?? null
  const releases = view?.releases_url ?? ''
  const releaseUrl = safeReleaseUrl(check_?.url, releases)
  const install = view?.install
  const run = view?.apply
  // the "::" lines are marks for Studio itself; the steps among them are said in words
  const log = (run?.log_tail ?? []).flatMap((line) => {
    if (!line.startsWith('::')) return line
    const step = STEP[line.replace('::step ', '') as UpdateStep]
    return step ? tr(step) : []
  })
  const latest = plainVersion(check_?.latest)
  const busyApplying = run?.state === 'running'
  const canOffer = !!install?.can_apply && check_?.state === 'ok' && check_.newer && !!check_.tag && check_.tag !== run?.retry
  const back = install?.can_apply ? run?.back : null
  const again = install?.package === 'mac' || install?.shell === 'mac-app' ? tr('shell.settings.about.again.mac') : os === 'windows' ? tr('shell.settings.about.again.windows') : ''
  const goingBack = askApply !== null && askApply === back
  const notesId = `${id}-notes`

  const installText = !install
    ? null
    : install.kind === 'archive'
      ? tr('shell.settings.about.installArchive')
      : install.head
        ? tr('shell.settings.about.installGit', { tag: install.head })
        : tr('shell.settings.about.installGitDev')

  return (
    <Section title={tr('shell.settings.about.title')}>
      <dl className="set-facts">
        <div>
          <dt>{tr('shell.settings.about.version')}</dt>
          <dd>{current ? `Cloudfree Studio ${current}` : '–'}</dd>
        </div>
        {installText && (
          <div>
            <dt>{tr('shell.settings.about.install')}</dt>
            <dd>{installText}</dd>
          </div>
        )}
      </dl>
      {loadFailed && !view && <ErrorNote onRetry={() => void load()}>{tr('shell.settings.about.loadFailed')}</ErrorNote>}

      <div className="set-row">
        <div className="set-row__text">
          <span className="set-row__label" id={`${id}-l`}>
            {tr('shell.settings.about.updates')}
          </span>
          <p className="set-row__hint" id={`${id}-h`}>
            {tr('shell.settings.about.updatesHint')}
          </p>
        </div>
        <div className="set-row__control">
          <button
            type="button"
            className="btn btn--secondary btn--sm"
            aria-describedby={`${id}-h`}
            aria-busy={checking || undefined}
            aria-disabled={checking || busyApplying || undefined}
            onClick={() => {
              if (!busyApplying) void check()
            }}
          >
            {checking ? <Spinner size={13} /> : <RefreshCw width={14} height={14} aria-hidden />}
            {checking ? tr('shell.settings.about.checking') : tr('shell.settings.about.check')}
          </button>
        </div>
      </div>

      <div className="upd" aria-busy={checking || undefined}>
        {/* a refused click (too soon, already running) or no answer from the server */}
        {checkError && <ErrorNote onRetry={() => void check()}>{checkError}</ErrorNote>}

        {/* the check ran but failed: the error, never "up to date" */}
        {!checkError && check_?.state === 'error' && (
          <ErrorNote onRetry={() => void check()}>
            <p className="upd__line">{tr('shell.settings.about.checkFailed')}</p>
            {check_.error?.detail && <p className="upd__line upd__muted">{check_.error.detail}</p>}
          </ErrorNote>
        )}

        {!checkError && check_?.state === 'ok' && !check_.newer && (
          <p className="upd__ok">
            {tr('shell.settings.about.upToDate', { version: current ?? latest })}{' '}
            <span className="upd__muted">{tr('shell.settings.about.checkedAt', { when: formatRelativeTime(check_.checked_at) })}</span>
          </p>
        )}

        {!checkError && check_?.state === 'ok' && check_.newer && (
          <div className="upd__new">
            <p className="upd__title">{tr('shell.settings.about.newer', { version: latest })}</p>
            <p className="upd__muted">
              {check_.published_at && `${tr('shell.settings.about.published', { date: formatDate(check_.published_at) })} `}
              {tr('shell.settings.about.checkedAt', { when: formatRelativeTime(check_.checked_at) })}
            </p>
            {install?.package && <PackageSteps kind={install.package} version={latest} file={check_.file ?? null} again={again} />}
            <h3 className="upd__notes-title" id={`${notesId}-t`}>
              {tr('shell.settings.about.notes')}
            </h3>
            {/* plain text on purpose: no Markdown, no remote images, nothing that loads */}
            <div
              className="upd__notes"
              role="region"
              tabIndex={0}
              id={notesId}
              aria-label={tr('shell.settings.about.notesLabel', { version: latest })}
            >
              {check_.notes.trim() ? check_.notes : tr('shell.settings.about.noNotes')}
            </div>
            <div className="upd__actions">
              {canOffer && !busyApplying && run?.state !== 'done' && (
                <button type="button" className="btn btn--primary btn--sm" onClick={() => setAskApply(check_.tag)}>
                  {tr('shell.settings.about.applyButton')}
                </button>
              )}
              {releaseUrl && <ReleaseLink href={releaseUrl} label={tr('shell.settings.about.releasePage')} />}
            </div>
          </div>
        )}

        {/* why Studio cannot update itself, with or without a check (archive install, changed files …) */}
        {install && !install.can_apply && install.reason && !busyApplying && (
          <div className="upd__cannot">
            <p className="upd__muted upd__reason">
              {install.package ? tr('shell.settings.about.packageNote') : tr('shell.settings.about.cannotApply', { reason: tr(REASON[install.reason]) })}
            </p>
            {!releaseUrl && releases && <ReleaseLink href={releases} label={tr('shell.settings.about.releasesPage')} />}
          </div>
        )}

        {install?.shell && !install.package && check_?.state === 'ok' && <p className="upd__muted upd__shell">{tr('shell.settings.about.shellNote', { again })}</p>}

        {run && run.state !== 'idle' && (
          <div className="upd__run">
            {run.state === 'running' && (
              <>
                <p className="upd__title">
                  <Spinner size={14} /> {tr('shell.settings.about.running', { version: plainVersion(run.target) })}
                </p>
                <div
                  className="upd__progress"
                  role="progressbar"
                  aria-label={tr('shell.settings.about.running', { version: plainVersion(run.target) })}
                  aria-valuemin={0}
                  aria-valuemax={4}
                  aria-valuenow={run.step ? STEP_INDEX[run.step] - 1 : 0}
                  aria-valuetext={run.step ? tr(STEP[run.step]) : tr('shell.settings.about.stepStart')}
                >
                  <i style={{ transform: `scaleX(${run.step ? (STEP_INDEX[run.step] - 0.5) / 4 : 0.04})` }} />
                </div>
                <p className="upd__muted">{run.step ? tr(STEP[run.step]) : tr('shell.settings.about.stepStart')}</p>
              </>
            )}
            {run.state === 'done' && !restarted && (
              <div className="upd__done">
                <p className="upd__ok">{tr('shell.settings.about.done', { version: plainVersion(run.target) })}</p>
                {run.locked && <p className="upd__muted">{tr('shell.settings.about.lockedNote')}</p>}
                {run.restart_needed !== false && (
                  <button type="button" className="btn btn--primary btn--sm" onClick={() => setAskRestart(true)}>
                    {tr('shell.settings.about.restart')}
                  </button>
                )}
              </div>
            )}
            {run.state === 'failed' && (
              <ErrorNote>
                <p className="upd__line">{tr('shell.settings.about.failed')}</p>
                {run.error && <p className="upd__line">{run.error}</p>}
                <p className="upd__line upd__muted">
                  {tr(run.locked ? 'shell.settings.about.lockedFailedNote' : run.back ? 'shell.settings.about.unfinishedNote' : 'shell.settings.about.failedHint')}
                </p>
                {applyError && !askApply && <p className="upd__line">{applyError}</p>}
                <div className="upd__actions">
                  {install?.can_apply && run.retry && (
                    <button type="button" className="btn btn--primary btn--sm" aria-disabled={applying || undefined} onClick={() => void apply(run.retry)}>
                      {tr('shell.settings.about.retry')}
                    </button>
                  )}
                  {back && (
                    <button type="button" className="btn btn--secondary btn--sm" onClick={() => setAskApply(back)}>
                      {tr('shell.settings.about.back')}
                    </button>
                  )}
                  {run.locked && !restarted && (
                    <button type="button" className="btn btn--secondary btn--sm" onClick={() => setAskRestart(true)}>
                      {tr('shell.settings.about.restartFailed')}
                    </button>
                  )}
                </div>
              </ErrorNote>
            )}
            {log.length > 0 && (
              <pre className="upd__log" role="log" aria-label={tr('shell.settings.about.log')} tabIndex={0} ref={logRef}>
                {log.join('\n')}
              </pre>
            )}
          </div>
        )}

        {restarted && (
          <p className="upd__ok" role="status">
            {restarted === 'auto' ? tr('shell.settings.about.restartingAuto') : <StartHint text="shell.settings.about.restartingManual" />}
          </p>
        )}
      </div>

      <ConfirmDialog
        open={askApply !== null}
        title={tr(goingBack ? 'shell.settings.about.backTitle' : 'shell.settings.about.applyTitle', { version: plainVersion(askApply) })}
        confirmLabel={tr(goingBack ? 'shell.settings.about.backConfirm' : 'shell.settings.about.applyConfirm')}
        busy={applying}
        error={applyError}
        onCancel={() => {
          setAskApply(null)
          setApplyError(null)
        }}
        onConfirm={() => void apply(askApply)}
      >
        <p>{tr(goingBack ? 'shell.settings.about.backBody' : 'shell.settings.about.applyBody')}</p>
        <p>{tr('shell.settings.about.applyNet')}</p>
      </ConfirmDialog>
      <ConfirmDialog
        open={askRestart}
        title={tr('shell.settings.about.restartTitle')}
        confirmLabel={tr('shell.settings.about.restartConfirm')}
        busy={restarting}
        error={restartError}
        onCancel={() => {
          setAskRestart(false)
          setRestartError(null)
        }}
        onConfirm={() => void restart()}
      >
        <p>{install?.restart === 'auto' ? tr('shell.settings.about.restartAuto') : <StartHint text="shell.settings.about.restartManual" />}</p>
        {run?.state === 'failed' && <p>{tr('shell.settings.about.restartFinish')}</p>}
      </ConfirmDialog>
    </Section>
  )
}

/** What a person does with the file, per system. */
function PackageSteps({ kind, version, file, again }: {
  kind: NonNullable<UpdateView['install']['package']>
  version: string
  file: { name: string; url: string } | null
  again: string
}) {
  const tr = useT()
  const id = useId()
  const steps: ReactNode[] =
    kind === 'mac' ? [tr('shell.settings.about.steps.mac'), tr('shell.settings.about.steps.macOpen', { again })]
    : kind === 'deb' ? [tr('shell.settings.about.steps.deb', { command: `sudo apt install ./${file?.name ?? 'Cloudfree-Studio_….deb'}` }), tr('shell.settings.about.steps.open')]
    : kind === 'appimage' ? [tr('shell.settings.about.steps.appimage'), tr('shell.settings.about.steps.appimageOpen')]
    : [tr('shell.settings.about.steps.windows', { again }), tr('shell.settings.about.steps.open')]
  return (
    <div className="upd__steps">
      <h3 className="upd__notes-title" id={id}>{tr('shell.settings.about.steps.title', { version })}</h3>
      <ol aria-labelledby={id}>
        <li>
          {file ? (
            <>
              {tr('shell.settings.about.steps.load')}{' '}
              <a className="mm-link upd__link" href={file.url} target="_blank" rel="noopener noreferrer" aria-label={tr('shell.settings.about.opensInBrowser', { label: file.name })}>
                <Download width={13} height={13} strokeWidth={1.75} aria-hidden />
                {file.name}
              </a>
            </>
          ) : tr('shell.settings.about.steps.loadAny')}
        </li>
        {steps.map((text, i) => <li key={i}>{text}</li>)}
      </ol>
      <p className="upd__muted">{tr('shell.settings.about.steps.keep')}</p>
    </div>
  )
}

function ReleaseLink({ href, label }: { href: string; label: string }) {
  const tr = useT()
  return (
    <a className="mm-link upd__link" href={href} target="_blank" rel="noopener noreferrer" aria-label={tr('shell.settings.about.opensInBrowser', { label })}>
      {label}
      <ExternalLink width={12} height={12} strokeWidth={1.75} aria-hidden />
    </a>
  )
}
