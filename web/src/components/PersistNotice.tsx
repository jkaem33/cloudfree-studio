import { useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { CircleAlert, CircleCheck } from 'lucide-react'
import { backupApi, type RestoreResult } from '../api/backup'
import { useT } from '../i18n'
import { onPersistProblem, persistProblem } from '../lib/persist'
import { useStudio } from '../state/studio'
import './backup.css'

const pageStart = Date.now()

/** An open modal makes the page behind it inert: a notice has to be inside the topmost one. */
const topmost = () => [...document.querySelectorAll('dialog[open]')].at(-1) ?? document.body

function Notice({ tone, title, children, action, onAction }: {
  tone: 'ok' | 'warn'
  title?: string
  children: ReactNode
  action?: string
  onAction?: () => void
}) {
  const [host, setHost] = useState(topmost)
  useEffect(() => {
    // Dialogs come and go without telling anyone; a second later is soon enough
    const timer = window.setInterval(() => setHost(topmost()), 1000)
    return () => window.clearInterval(timer)
  }, [])
  const Icon = tone === 'ok' ? CircleCheck : CircleAlert
  return createPortal(
    <div className={`notice notice--${tone}`} role="alert">
      <Icon width={18} height={18} aria-hidden className="notice__icon" />
      <div className="notice__text">
        {title && <strong>{title}</strong>}
        {children}
      </div>
      {action && (
        <button type="button" className="btn btn--secondary btn--sm" onClick={onAction}>
          {action}
        </button>
      )}
    </div>,
    host,
  )
}

/**
 * What a person must know about their saved content: it arrived late, it was replaced by a
 * restore, a change is not saved, or how the restore at the last start went.
 */
export function PersistNotice() {
  const t = useT()
  const { connection } = useStudio()
  const problem = useSyncExternalStore(onPersistProblem, persistProblem)
  const [restored, setRestored] = useState<RestoreResult | null>(null)
  const reloading = useRef(false)

  useEffect(() => {
    if (connection !== 'online') return
    const controller = new AbortController()
    backupApi
      .state(controller.signal)
      .then((view) => {
        if (view.restored?.ok && Date.parse(view.restored.at) > pageStart && !reloading.current) {
          // Studio restarted under this page: everything it shows is the old content
          reloading.current = true
          window.location.reload()
        } else setRestored(view.restored)
      })
      .catch(() => undefined) // older server, or gone again: nothing to tell
    return () => controller.abort()
  }, [connection])

  return (
    <>
      {problem && (
        <Notice
          tone="warn"
          action={problem.kind === 'failed' ? undefined : t('backup.notice.reload')}
          onAction={() => window.location.reload()}
        >
          <p>{t(`backup.notice.${problem.kind}`)}</p>
          {problem.kind === 'failed' && problem.detail && <p>{problem.detail}</p>}
        </Notice>
      )}
      {!problem && restored && (
        <Notice
          tone={restored.ok ? 'ok' : 'warn'}
          title={t(restored.ok ? 'backup.notice.restored' : 'backup.notice.notRestored')}
          action={t('backup.notice.ok')}
          onAction={() => {
            setRestored(null)
            void backupApi.seen().catch(() => undefined) // shown again at the next start then
          }}
        >
          {restored.ok ? (
            <>
              {restored.kept && <p>{t('backup.notice.restoredKept', { path: restored.kept })}</p>}
              <p>{t('backup.notice.restoredSchedules')}</p>
            </>
          ) : (
            <p>{restored.detail}</p>
          )}
        </Notice>
      )}
    </>
  )
}
