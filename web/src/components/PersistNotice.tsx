import { useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { CircleAlert, CircleCheck, Info } from 'lucide-react'
import { backupApi, type RestoreResult } from '../api/backup'
import { api } from '../api/client'
import type { Status } from '../api/types'
import { useT } from '../i18n'
import { fullDate, imagesAndVideos } from '../lib/format'
import { onPersistProblem, persistProblem } from '../lib/persist'
import { openSettingsAt } from '../state/more'
import { errorText, useStudio } from '../state/studio'
import { useToast } from './ui'
import './backup.css'

const pageStart = Date.now()

/** An open modal makes the page behind it inert: a notice has to be inside the topmost one. */
const topmost = () => [...document.querySelectorAll('dialog[open]')].at(-1) ?? document.body

function Notice({ tone, title, children, action, onAction, second, onSecond }: {
  tone: 'ok' | 'warn' | 'info'
  title?: string
  children: ReactNode
  action?: string
  onAction?: () => void
  second?: string
  onSecond?: () => void
}) {
  const [host, setHost] = useState(topmost)
  useEffect(() => {
    // Dialogs come and go without telling anyone; a second later is soon enough
    const timer = window.setInterval(() => setHost(topmost()), 1000)
    return () => window.clearInterval(timer)
  }, [])
  const Icon = tone === 'ok' ? CircleCheck : tone === 'info' ? Info : CircleAlert
  return createPortal(
    <div className={`notice notice--${tone}`} role={tone === 'info' ? 'status' : 'alert'}>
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
      {second && (
        <button type="button" className="btn btn--ghost btn--sm" onClick={onSecond}>
          {second}
        </button>
      )}
    </div>,
    host,
  )
}

/**
 * What a person must know about their saved content: it arrived late, it was replaced by a
 * restore, a change is not saved, how the restore at the last start went, that the trash
 * deadline is about to remove images and videos, that an update did not get to its end, or that nobody
 * has looked for a new version for long.
 */
export function PersistNotice() {
  const t = useT()
  const { connection, status } = useStudio()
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
          action={problem.kind === 'failed' || problem.kind === 'full' ? undefined : t('backup.notice.reload')}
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
      {!problem && !restored && (status?.update?.news ? <UpdateNews news={status.update.news} /> : (
        <TrashNotice due={status?.trash_due ?? null}>{status?.update?.remind && <UpdateNotice />}</TrashNotice>
      ))}
    </>
  )
}

const TRASH_SEEN = 'studio.papierkorbHinweis.v1'

/** The trash deadline takes things away: say so a day ahead, with a way to keep them. `children`: what comes when there is nothing to say. */
function TrashNotice({ due, children }: { due: { count: number; videos?: number; at: string; days: number } | null; children: ReactNode }) {
  const t = useT()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const [seen, setSeen] = useState(() => {
    try {
      return localStorage.getItem(TRASH_SEEN)
    } catch {
      return null
    }
  })
  const videos = due?.videos ?? 0
  const count = (due?.count ?? 0) + videos
  // more of them or another day is news: then the notice comes back
  const key = due ? `${due.at}|${count}` : ''
  if (!due || seen === key) return children
  const what = imagesAndVideos(due.count, videos)
  return (
    <Notice
      tone="warn"
      title={t('backup.notice.trashTitle', { count, what })}
      action={t('backup.notice.trashKeep')}
      onAction={async () => {
        if (busy) return
        setBusy(true)
        try {
          await api.keepTrash()
          toast(t('backup.notice.trashKept', { count, what, days: due.days }))
        } catch (err) {
          toast(t('backup.notice.trashKeepFailed', { error: errorText(err) }), 'error')
        } finally {
          setBusy(false)
        }
      }}
      second={t('backup.notice.ok')}
      onSecond={() => {
        try {
          localStorage.setItem(TRASH_SEEN, key)
        } catch {
          /* private window: hidden until the next reload */
        }
        setSeen(key)
      }}
    >
      <p>{t(!videos ? 'backup.notice.trashText' : due.count ? 'backup.notice.trashBoth' : 'backup.notice.trashVideos', { date: fullDate(due.at) })}</p>
    </Notice>
  )
}

/** Whoever restarted for an update believes that the new version runs: say once that it does not. */
function UpdateNews({ news }: { news: NonNullable<NonNullable<Status['update']>['news']> }) {
  const t = useT()
  const [gone, setGone] = useState(false)
  if (gone) return null
  const close = () => {
    setGone(true)
    void api.updateLater().catch(() => undefined) // shown again at the next start then
  }
  return (
    <Notice
      tone="warn"
      title={t('backup.notice.updateNewsTitle', { version: news.version })}
      action={t('backup.notice.updateSettings')}
      onAction={() => {
        close()
        openSettingsAt(t('shell.settings.about.title'))
      }}
      second={t('backup.notice.ok')}
      onSecond={close}
    >
      <p>{t(news.how === 'back' ? 'backup.notice.updateBack' : 'backup.notice.updateUnfinished', { previous: news.previous })}</p>
    </Notice>
  )
}

/** Studio never asks GitHub by itself: this only says that it has been long, and the button is the click. */
function UpdateNotice() {
  const t = useT()
  const [busy, setBusy] = useState(false)
  const [gone, setGone] = useState(false)
  if (gone) return null
  return (
    <Notice
      tone="info"
      title={t('backup.notice.updateTitle')}
      action={busy ? t('shell.settings.about.checking') : t('backup.notice.updateLook')}
      onAction={async () => {
        if (busy) return
        setBusy(true)
        await api.checkUpdate().catch(() => undefined) // the settings show how it went, and offer to try again
        setGone(true)
        openSettingsAt(t('shell.settings.about.title'))
      }}
      second={t('backup.notice.updateLater')}
      onSecond={() => {
        setGone(true)
        void api.updateLater().catch(() => undefined)
      }}
    >
      <p>{t('backup.notice.updateText')}</p>
    </Notice>
  )
}
