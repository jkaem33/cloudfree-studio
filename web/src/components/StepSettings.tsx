import type { Model } from '../api/models'
import type { SamplerProfile } from '../api/types'
import { formatNumber, useT } from '../i18n'
import { clearTimings, estimate, type Choice, type timings } from '../lib/modelChoice'
import { Collections } from './Collections'
import { More } from './ToolPane'

export interface StepOptions { profile: string; knowledge: boolean; folders?: string[]; choice: Choice; selection: string[]; /** How often an agent checks its goal and goes on. */ rounds: number }

/** What only some people need for steps, goals and workflows: the style, the folders and which model works. */
export function StepSettings({ options, change, open, onToggle, busy, installed, canSwitch, picked, measured, refresh, compares, checks, searches = true, planned = false, kept }: {
  options: StepOptions
  change: (part: Partial<StepOptions>) => void
  open: boolean
  onToggle: (open: boolean) => void
  busy: boolean
  installed: Model[]
  canSwitch: boolean
  /** The model a rule has chosen. */
  picked?: Model
  measured: ReturnType<typeof timings>
  refresh: () => void
  /** Several models may run the same steps. */
  compares: boolean
  /** The work ends with a check of the goal. */
  checks: boolean
  /** The shared folders can be searched for this work. */
  searches?: boolean
  /** It runs by itself later: which model works then has to be said. */
  planned?: boolean
  /** The name of the model it has already (choice 'kept'). */
  kept?: string
}) {
  const t = useT()
  const { profile, knowledge, folders, choice, selection, rounds } = options
  const styles = ['normal', 'praezise', 'kreativ'] as const
  const rules = { auto: 'automatic', speed: 'speedPreset', quality: 'qualityPreset' } as const
  const state = [
    profile !== 'normal' && t(`chat.profile.${profile as SamplerProfile}`),
    searches && knowledge && t('models.workspace.allowKnowledge'),
    choice === 'kept' ? kept : canSwitch && choice !== 'manual' && t(`models.workspace.${rules[choice as keyof typeof rules]}`),
    checks && rounds !== 3 && `${t('agent.folder.rounds')}: ${rounds}`,
    compares && canSwitch && choice === 'manual' && selection.length > 1 && t('work.settings.compared', { count: selection.length }),
  ].filter(Boolean).join(' · ')
  return <More state={state} open={open} onToggle={onToggle}>
    <label>{t('chat.style.free')} <select value={profile} disabled={busy} onChange={event => change({ profile: event.target.value })}>
      {styles.map(key => <option value={key} key={key}>{t(`chat.profile.${key}`)}</option>)}
    </select></label>
    {searches && <label><input type="checkbox" disabled={busy} checked={knowledge} onChange={event => change({ knowledge: event.target.checked })} /> {t('models.workspace.allowKnowledge')}</label>}
    {searches && knowledge && <Collections value={folders} change={ids => change({ folders: ids })} disabled={busy} />}
    {checks && <div>
      <label>{t('agent.folder.rounds')} <select value={rounds} disabled={busy} aria-describedby="agent-rounds" onChange={event => change({ rounds: Number(event.target.value) })}>
        {[1, 2, 3, 4, 5].map(n => <option key={n} value={n}>{n}</option>)}</select></label>
      <p id="agent-rounds" className="tool-note">{t('agent.folder.roundsHint')}</p>
    </div>}
    {(canSwitch || kept) && <>
      <label>{t('models.workspace.chooseModel')} <select value={choice} disabled={busy} onChange={event => change({ choice: event.target.value as Choice })}>
        {kept && <option value="kept">{t('work.settings.kept', { model: kept })}</option>}
        <option value="manual">{t(compares ? 'models.workspace.manualModel' : 'models.workspace.currentModel')}</option>
        {canSwitch && (['auto', 'speed', 'quality'] as const).map(key => <option key={key} value={key}>{t(`models.workspace.${rules[key]}`)}</option>)}
      </select></label>
      {planned && <p>{choice === 'manual' ? t('work.settings.plannedOpen') : t('work.settings.planned', { model: choice === 'kept' ? kept! : picked ? picked.name + ' · ' + picked.variant : t('models.workspace.currentModel') })}</p>}
      {!planned && choice !== 'manual' && <p>{t('models.workspace.routingHint')} <strong>{picked ? picked.name + ' · ' + picked.variant : t('models.workspace.currentModel')}</strong></p>}
      {compares && choice === 'manual' && <fieldset disabled={busy} className="tool-group">
        <legend>{t('work.settings.compare')}</legend>
        <p>{t('models.workspace.switch')}</p>
        {installed.map(model => <label key={model.id}>
          <input type="checkbox" checked={selection.includes(model.id)} onChange={event =>
            change({ selection: event.target.checked ? [...selection, model.id] : selection.filter(id => id !== model.id) })} /> {model.name} · {model.variant}
        </label>)}
      </fieldset>}
    </>}
    {!!measured.length && <details>
      <summary>{t('models.workspace.measured')}</summary>
      <p>{t('models.workspace.metricHint')}</p>
      {installed.map(model => {
        const cost = estimate(model.id, measured)
        return cost && <p key={model.id}>{model.name} {model.variant} · {formatNumber(cost)} s</p>
      })}
      <button type="button" disabled={busy} className="btn btn--secondary btn--sm" onClick={() => { clearTimings(); refresh() }}>{t('models.workspace.resetMetrics')}</button>
    </details>}
  </More>
}
