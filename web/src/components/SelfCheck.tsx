import { useCallback, useEffect, useRef, useState } from 'react'
import { Check, CircleAlert, CircleCheck, Copy, Info, RotateCw, ShieldCheck, TriangleAlert, Wrench } from 'lucide-react'
import { api, json } from '../api/client'
import type { SecurityStatus } from '../api/types'
import { dateFormat, t, useT } from '../i18n'
import { micBlockedText } from '../lib/dictation'
import { redactDraft } from '../lib/redact'
import { shellApp } from '../lib/shellApp'
import { openSettingsAt } from '../state/more'
import { openModelsPage } from '../state/models'
import { errorText } from '../state/studio'
import type { ModelPurpose } from '../lib/modelPurpose'
import { MoreDialog } from './MoreDialog'
import { ConfirmDialog, ErrorNote, Spinner, copyText, cx, useCopyAllowed } from './ui'

export interface CheckFix {
  id: string
  label: string
  /** A question before it runs. */
  ask: string | null
  /** The page where a person decides, instead of a repair. */
  open: 'models' | 'backup' | 'knowledge' | null
  harmless: boolean
}

export interface CheckFinding {
  id: string
  check: string
  level: 'hint' | 'problem'
  title: string
  detail: string | null
  steps: string | null
  fixes: CheckFix[]
}

export interface CheckView {
  at: string
  checks: { id: string; name: string; state: 'ok' | 'hint' | 'problem' }[]
  findings: CheckFinding[]
  models_check: SecurityStatus['integrity']['models']
}

/** Only the browser knows this: the person or the system has forbidden the microphone. Nothing is asked. */
async function microphone(view: CheckView): Promise<CheckFinding[]> {
  if (view.findings.some((f) => f.id === 'dictation') || !navigator.permissions?.query) return []
  try {
    const { state } = await navigator.permissions.query({ name: 'microphone' as PermissionName })
    if (state !== 'denied') return []
    return [{ id: 'microphone', check: 'speech', level: 'hint', title: t('appMore.check.mic'), detail: null, steps: shellApp() ? micBlockedText() : t('appMore.check.micSteps'), fixes: [] }]
  } catch {
    return [] // this browser does not tell
  }
}

async function complete(view: CheckView): Promise<CheckView> {
  const own = await microphone(view)
  return {
    ...view,
    findings: [...view.findings, ...own],
    checks: view.checks.map((c) => (c.state === 'ok' && own.some((f) => f.check === c.id) ? { ...c, state: 'hint' } : c)),
  }
}

/** The result as text: names of parts, models and folders of Studio, never content of the person. */
export function checkReport(view: CheckView, version: string): string {
  const lines = [
    t('appMore.check.reportHead', { version, date: dateFormat({ dateStyle: 'medium', timeStyle: 'short' }).format(new Date(view.at)) }),
    '',
    ...view.checks.map((c) => `${c.name}: ${t(`appMore.check.state.${c.state}`)}`),
  ]
  for (const f of view.findings) {
    lines.push('', `${t(`appMore.check.state.${f.level}`)}: ${f.title}`)
    if (f.detail) lines.push(f.detail)
    if (f.steps) lines.push(f.steps)
  }
  return redactDraft(lines.join('\n'))
}

/** The Models page opens where the missing model is. */
const PURPOSES: Record<string, ModelPurpose> = {
  dictation: 'voice', image_engine: 'image', chat: 'chat', chat_engine: 'chat', chat_size: 'chat', vision: 'chat', describe: 'chat', knowledge_model: 'knowledge',
}
const purposeOf = (finding?: CheckFinding) => PURPOSES[finding?.id ?? '']

const LEVEL_ICON = { problem: TriangleAlert, hint: Info, ok: CircleCheck } as const

export function SelfCheck({ version, onClose }: { version: string; onClose: () => void }) {
  const tr = useT()
  const mayCopy = useCopyAllowed()
  const [view, setView] = useState<CheckView | null>(null)
  const [error, setError] = useState<string | null>(null)
  /** Id of the repair that runs, "look" while looking, "all" for the harmless ones together. */
  const [busy, setBusy] = useState<string | null>('look')
  const [ask, setAsk] = useState<CheckFix | null>(null)
  const [said, setSaid] = useState('')
  const [copied, setCopied] = useState(false)
  const alive = useRef(true)
  const summary = useRef<HTMLParagraphElement>(null)

  const take = useCallback(async (from: Promise<CheckView>) => {
    try {
      const next = await complete(await from)
      if (!alive.current) return null
      setView(next)
      setError(null)
      return next
    } catch (err) {
      if (alive.current) setError(errorText(err))
      return null
    }
  }, [])

  const look = useCallback(async () => {
    setBusy('look')
    await take(json<CheckView>('/api/self-check'))
    if (alive.current) setBusy(null)
  }, [take])

  useEffect(() => {
    alive.current = true
    void look()
    return () => { alive.current = false }
  }, [look])

  // a check of all files, a download or a check of one model runs on: the list follows it
  const files = view?.models_check
  const running = files?.state === 'prueft'
  useEffect(() => {
    if (!running || busy) return
    const timer = window.setTimeout(() => void take(json<CheckView>('/api/self-check')), 2000)
    return () => window.clearTimeout(timer)
  }, [running, busy, view, take])

  const repair = async (fix: CheckFix, finding?: CheckFinding) => {
    if (fix.open) {
      onClose()
      if (fix.open === 'models') openModelsPage(purposeOf(finding))
      else openSettingsAt(t(fix.open === 'backup' ? 'backup.title' : 'chat.knowledge.title'))
      return
    }
    setAsk(null)
    setBusy(fix.id)
    setSaid('')
    const next = await take(json<CheckView>('/api/self-check/fix', { method: 'POST', body: JSON.stringify({ id: fix.id }) }))
    if (!alive.current) return
    setBusy(null)
    if (next) setSaid(t(fix.id.startsWith('download:') ? 'appMore.check.loading' : 'appMore.check.repaired'))
    // the row with the button is gone: the summary takes the focus
    requestAnimationFrame(() => { if (!document.activeElement || document.activeElement === document.body) summary.current?.focus() })
  }

  const harmless = view?.findings.flatMap((f) => f.fixes.filter((x) => x.harmless)) ?? []
  const repairAll = async () => {
    setBusy('all')
    setSaid('')
    let done = 0
    for (const fix of harmless) if (await take(json<CheckView>('/api/self-check/fix', { method: 'POST', body: JSON.stringify({ id: fix.id }) }))) done++
    if (!alive.current) return
    setBusy(null)
    if (done) setSaid(t('appMore.check.repairedCount', { count: done }))
    requestAnimationFrame(() => summary.current?.focus())
  }

  const checkFiles = async () => {
    setBusy('files')
    try {
      await api.verifyModels()
    } catch (err) {
      setError(errorText(err))
    }
    await take(json<CheckView>('/api/self-check'))
    if (alive.current) setBusy(null)
  }

  const problems = view?.findings.filter((f) => f.level === 'problem').length ?? 0
  const hints = (view?.findings.length ?? 0) - problems
  const text = !view
    ? tr('appMore.check.looking')
    : problems
      ? [tr('appMore.check.problems', { count: problems }), hints ? tr('appMore.check.hints', { count: hints }) : ''].filter(Boolean).join(', ')
      : hints
        ? tr('appMore.check.onlyHints', { count: hints })
        : tr('appMore.check.fine')
  const Icon = problems ? TriangleAlert : hints ? Info : CircleCheck

  return (
    <MoreDialog
      title={tr('appMore.check.title')}
      onClose={onClose}
      foot={
        <>
          <button type="button" className="link-btn link-btn--muted" onClick={() => void look()} disabled={!!busy}>
            {busy === 'look' ? <Spinner size={13} /> : <RotateCw width={13} height={13} aria-hidden />} {tr('appMore.check.again')}
          </button>
          <button
            type="button"
            className="link-btn"
            hidden={!mayCopy}
            disabled={!view}
            onClick={async () => {
              if (view && (await copyText(checkReport(view, version)))) {
                setCopied(true)
                window.setTimeout(() => setCopied(false), 1600)
              }
            }}
          >
            {copied ? <Check width={13} height={13} aria-hidden /> : <Copy width={13} height={13} aria-hidden />}
            {copied ? tr('common.state.copied') : tr('appMore.check.copy')}
          </button>
        </>
      }
    >
      <div className={cx('sc-sum', view && (problems ? 'is-problem' : hints ? 'is-hint' : 'is-ok'))}>
        {view ? <Icon width={20} height={20} strokeWidth={1.75} aria-hidden /> : <Spinner size={18} />}
        <p ref={summary} tabIndex={-1} role="status">{said ? `${said} ${text}` : text}</p>
        {harmless.length > 1 && (
          <button type="button" className="btn btn--primary btn--sm" disabled={!!busy} onClick={() => void repairAll()}>
            {busy === 'all' ? <Spinner size={14} /> : <Wrench width={15} height={15} aria-hidden />}
            {tr('appMore.check.fixAll', { count: harmless.length })}
          </button>
        )}
      </div>
      {error && <ErrorNote onRetry={view ? undefined : () => void look()}>{error}</ErrorNote>}

      {!!view?.findings.length && (
        <ul className="sc-list" aria-label={tr('appMore.check.findings')}>
          {view.findings.map((f) => {
            const Mark = LEVEL_ICON[f.level]
            return (
              <li key={f.id} className={`sc-item is-${f.level}`}>
                <Mark width={17} height={17} strokeWidth={1.75} aria-hidden />
                <div className="sc-item__body">
                  <h3>
                    <span className="sr-only">{tr(`appMore.check.state.${f.level}`)}: </span>
                    {f.title}
                  </h3>
                  {f.detail && <p>{f.detail}</p>}
                  {f.steps && <p className="sc-item__steps">{f.steps}</p>}
                  {f.fixes.length > 0 && (
                    <div className="sc-item__fixes">
                      {f.fixes.map((fix, i) => (
                        <button
                          key={fix.id}
                          type="button"
                          className={cx('btn btn--sm', i ? 'btn--ghost' : 'btn--secondary')}
                          disabled={!!busy}
                          onClick={() => (fix.ask ? setAsk(fix) : void repair(fix, f))}
                        >
                          {busy === fix.id && <Spinner size={14} />}
                          {fix.label}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              </li>
            )
          })}
        </ul>
      )}

      {view && (
        <>
          <section className="bt-sec">
            <h3 className="bt-sec__title">{tr('appMore.check.parts')}</h3>
            <ul className="sc-parts">
              {view.checks.map((c) => {
                const Mark = c.state === 'problem' ? CircleAlert : LEVEL_ICON[c.state]
                return (
                  <li key={c.id} className={`is-${c.state}`}>
                    <Mark width={15} height={15} strokeWidth={1.75} aria-hidden />
                    <span>{c.name}</span>
                    <span className="sc-parts__state">{tr(`appMore.check.state.${c.state}`)}</span>
                  </li>
                )
              })}
            </ul>
          </section>
          {files && files.state !== 'leer' && (
            <section className="bt-sec">
              <h3 className="bt-sec__title">{tr('appMore.check.files')}</h3>
              <p className="bt-sub">{tr('appMore.check.filesHint')}</p>
              {running ? (
                <div className="sc-files" role="status">
                  <progress max={1} value={files.progress ?? undefined} aria-label={tr('appMore.check.files')} />
                  <span>{tr('appMore.check.filesRun', { percent: Math.round((files.progress ?? 0) * 100) })}</span>
                </div>
              ) : (
                <div className="sc-files">
                  <button type="button" className="btn btn--secondary btn--sm" disabled={!!busy} onClick={() => void checkFiles()}>
                    {busy === 'files' ? <Spinner size={14} /> : <ShieldCheck width={15} height={15} aria-hidden />}
                    {tr('appMore.check.filesGo', { count: files.files })}
                  </button>
                  {files.last_full_check && (
                    <span className="bt-sub">
                      {tr('appMore.check.filesLast', { date: dateFormat({ dateStyle: 'medium' }).format(new Date(files.last_full_check)) })}
                    </span>
                  )}
                </div>
              )}
            </section>
          )}
          <p className="bt-rule">{tr('appMore.check.rule')}</p>
        </>
      )}

      <ConfirmDialog
        open={!!ask}
        title={ask?.label ?? ''}
        confirmLabel={ask?.label ?? ''}
        danger
        onConfirm={() => { if (ask) void repair(ask) }}
        onCancel={() => setAsk(null)}
      >
        {ask?.ask}
      </ConfirmDialog>
    </MoreDialog>
  )
}
