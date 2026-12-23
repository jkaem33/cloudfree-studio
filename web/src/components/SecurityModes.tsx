import { useState } from 'react'
import { CheckCircle2, LockKeyhole, ShieldCheck, WifiOff } from 'lucide-react'
import { api } from '../api/client'
import type { ProtectionAction as Action, Status } from '../api/types'
import { formatDate, tDynamic, useT } from '../i18n'
import { ConfirmDialog } from './ui'
import './security-modes.css'

type State = NonNullable<Status['protection']>
const modes = ['standard', 'offline', 'enterprise'] as const
const icons = [CheckCircle2, WifiOff, LockKeyhole]
type Native = Window & { webkit?: { messageHandlers?: { studioMode?: {postMessage: (action: Action) => void} } } }

export function SecurityModes({ state }: { state: State }) {
  const t = useT()
  const native = (window as Native).webkit?.messageHandlers?.studioMode
  const bridge = !!native || !!state.by_page
  const [asked, setAsked] = useState<Action | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const send = async (action: Action) => {
    setBusy(true)
    setError(null)
    try {
      await api.changeMode(action) // then the app closes this window
    } catch (e) {
      setBusy(false)
      setError(e instanceof Error ? e.message : String(e))
    }
  }
  // The Mac app asks for a confirmation itself. Locking needs none, but shows its error in the same place.
  const choose = (action: Action) => {
    if (native) return native.postMessage(action)
    setAsked(action)
    if (action === 'lock') void send(action)
  }
  const managed = state.mode === 'enterprise'
  return <section className="set-sec security-modes" aria-labelledby="security-title">
    <h2 className="set-sec__title" id="security-title"><ShieldCheck size={18} aria-hidden />{t('models.workspace.securityTitle')}</h2>
    <div className="security-choices">
      {modes.map((mode, index) => {
        const Icon = icons[index]
        return <button type="button" key={mode} aria-pressed={mode === state.mode}
          disabled={!state.switchable || !bridge || state.pinned || mode === state.mode}
          onClick={() => choose(mode)}>
          <Icon size={18} aria-hidden />
          <strong>{t(`models.workspace.mode_${mode}`)}</strong>
          <span>{t(`models.workspace.hint_${mode}`)}</span>
        </button>
      })}
    </div>
    <p>{t(state.pinned ? 'models.workspace.pinnedMode' : bridge ? 'models.workspace.restartMode' : 'models.workspace.browserMode')}</p>
    {state.mode !== 'standard' && <dl>
      <dt>{t('models.workspace.lastCheck')}</dt><dd>{state.sample ? formatDate(state.sample * 1000, { timeStyle: 'medium' }) : '…'}</dd>
      <dt>{t('models.workspace.violations')}</dt><dd>{state.violations}</dd>
      {managed && <>
        <dt>{t('models.workspace.encryption')}</dt><dd>AES-256</dd>
        {state.idle && <><dt>{t('models.workspace.autoLock')}</dt><dd>{t('models.workspace.minutes', { count: state.idle })}</dd></>}
        <dt>{t('models.workspace.approvedDownloads')}</dt><dd>{state.downloads.length}</dd>
        {state.retention > 0 && <><dt>{t('models.workspace.rotation')}</dt><dd>{t('models.workspace.rotationDays', { count: state.retention })}</dd></>}
        <dt>{t('models.workspace.policyLabel')}</dt><dd>{tDynamic(`models.workspace.policy_${state.profile}`, undefined, state.profile)}</dd>
        <dt>{t('models.workspace.toolsAllowed')}</dt>
        <dd>{state.tools.map(tool => tDynamic(`models.workspace.tool_${tool}`, undefined, tool)).join(', ') || t('models.workspace.toolsNone')}</dd>
      </>}
    </dl>}
    {!!state.last_violation && <p className="result-error" role="alert">{t('models.workspace.violationWarning', {
      time: formatDate(state.last_violation * 1000, { dateStyle: 'medium', timeStyle: 'short' }) })}</p>}
    {managed && state.switchable && bridge && <div className="library-tools">
      <button type="button" className="btn btn--secondary" onClick={()=>choose('lock')}>{t('models.workspace.lockNow')}</button>
      {state.backup && <button type="button" className="btn btn--secondary" onClick={()=>choose('backup')}>{t('models.workspace.vaultBackup')}</button>}
      <button type="button" className="btn btn--secondary" onClick={()=>choose('restore')}>{t('models.workspace.vaultRestore')}</button>
    </div>}
    <ConfirmDialog open={!!asked} busy={busy} error={error}
      title={asked ? t(`models.workspace.ask_${asked}`) : ''}
      confirmLabel={asked ? t(`models.workspace.do_${asked}`) : ''}
      onConfirm={() => { if (asked) void send(asked) }} onCancel={() => { setAsked(null); setError(null) }}>
      <p>{t(asked === 'standard' && managed ? 'models.workspace.askLeave' : 'models.workspace.askRestart')}</p>
    </ConfirmDialog>
  </section>
}
