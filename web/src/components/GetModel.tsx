import { useState, type ReactNode } from 'react'
import { Download } from 'lucide-react'
import { modelsApi, type Model } from '../api/models'
import { useT } from '../i18n'
import type { ModelPurpose } from '../lib/modelPurpose'
import { fitReason, formatBytes, formatPercent, isBusy, jobErrorText, lacksSpace, progressLine, runsHere, setProgress } from '../lib/models'
import type { useModelList } from '../state/models'
import { errorText, useStudio } from '../state/studio'
import { LicenseDialog } from './LicenseDialog'
import { ModelsButton } from './ModelsButton'
import { ErrorNote, Spinner } from './ui'

const total = (models: Model[], what: 'remaining_bytes' | 'missing_bytes') => models.reduce((sum, m) => sum + m[what], 0)

/**
 * What a function still needs, right where it is needed: names, size, whether it fits, and one
 * button that loads all of it. Nothing is shown once everything is there.
 */
export function GetModel({ ids, catalog: { list, reload }, purpose, children }: {
  ids: string[]
  catalog: Pick<ReturnType<typeof useModelList>, 'list' | 'reload'>
  purpose: ModelPurpose
  /** What it is for, in a sentence. */
  children?: ReactNode
}) {
  const t = useT()
  const { status } = useStudio()
  const [ask, setAsk] = useState<{ model: Model; accepted: string[] } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const find = (id: string) => list?.models.find((m) => m.id === id)
  const wanted = ids.map(find).filter((m): m is Model => !!m)
  const missing = wanted.filter((m) => m.state !== 'installed')
  if (!missing.length) return null

  // the program a model runs with is loaded before it, without being asked for
  const engines = missing.flatMap((m) => m.requires).filter((r) => !r.installed).map((r) => find(r.id)).filter((m): m is Model => !!m)
  const all = [...new Set([...engines, ...missing])]
  const size = total(all, 'remaining_bytes')
  const room = total(all, 'missing_bytes')
  const managed = status?.enterprise && missing.some((m) => !status.protection?.downloads.includes(m.id))
  const working = all.find((m) => isBusy(m) && m.state !== 'queued') ?? all.find(isBusy)
  const stopped = missing.some((m) => m.state === 'paused' || m.state === 'failed' || m.state === 'partial')
  const fraction = setProgress(all, all.map((m) => m.id)).fraction
  const free = list?.disk_free_bytes
  const noSpace = !working && lacksSpace({ missing_bytes: room }, free)
  // It would load for nothing: the Models page still has it
  const hopeless = missing.some((m) => m.fit?.fit === 'too_large' || m.fit?.fit === 'unsupported')
  const slow = missing.find((m) => m.guide_seconds)
  const heavy = missing.find((m) => ['wait', 'err'].includes(runsHere(m)?.tone ?? ''))
  const problem = error ?? all.map((m) => jobErrorText(m.job?.error)).find(Boolean)

  const load = async (accepted: string[]) => {
    // agreeing to the terms of a model is the person's own step, one model at a time
    const next = missing.find((m) => m.license.requires_acceptance && !m.license.accepted && !accepted.includes(m.id))
    setAsk(next ? { model: next, accepted } : null)
    if (next) return
    setBusy(true)
    setError(null)
    try {
      for (const m of missing.filter((x) => !isBusy(x)))
        await (m.state === 'not_installed' ? modelsApi.download(m.id, accepted.includes(m.id)) : modelsApi.resume(m.id))
      await reload()
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="get-model">
      {children && <p>{children}</p>}
      <p className="get-model__names">{missing.map((m) => `${m.name} · ${formatBytes(m.size_bytes)}`).join(' + ')}</p>
      {heavy ? <p>{fitReason(heavy)}</p> : slow && <p>{runsHere(slow)?.text}.</p>}
      {noSpace && <p>{t('models.disk.notEnough', { need: formatBytes(room), free: formatBytes(free) })}</p>}
      {working && (
        <>
          <div className="bar" role="progressbar" aria-label={t('models.get.progress')} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(fraction * 100)}>
            <i style={{ transform: `scaleX(${fraction})` }} />
          </div>
          <p>{t('models.get.loading', { percent: formatPercent(fraction) })} {all.length === 1 && progressLine(working)}</p>
        </>
      )}
      {problem && !working && <ErrorNote>{problem}</ErrorNote>}
      <div className="get-model__ways">
        {!managed && !working && !hopeless && (
          <button type="button" className="btn btn--secondary btn--sm" disabled={busy || noSpace} onClick={() => void load([])}>
            {busy ? <Spinner size={14} /> : <Download width={14} height={14} strokeWidth={1.75} aria-hidden />}
            {stopped ? t('models.get.resume') : t('models.get.load', { size: formatBytes(size) })}
          </button>
        )}
        {(managed || working || noSpace || hopeless) && <ModelsButton purpose={purpose} />}
      </div>
      <LicenseDialog
        model={ask?.model ?? null}
        busy={busy}
        error={null}
        onCancel={() => setAsk(null)}
        onAccept={() => { if (ask) void load([...ask.accepted, ask.model.id]) }}
      />
    </div>
  )
}
