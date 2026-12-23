import { useEffect, useRef, useState } from 'react'
import { api } from '../api/client'
import type { Status } from '../api/types'
import { useT } from '../i18n'
import { ConfirmDialog } from './ui'

const WARNING = 60 // seconds the countdown is visible, at most half of the time

/** Enterprise on Windows and Linux: lock after a time without input. The Mac app does this itself. */
export function IdleLock({ state }: { state: Status['protection'] }) {
  const minutes = state?.mode === 'enterprise' && state.by_page ? state.idle : null
  return minutes ? <Countdown seconds={minutes * 60} /> : null
}

function Countdown({ seconds }: { seconds: number }) {
  const t = useT()
  const last = useRef(0)
  const sent = useRef(false)
  const [left, setLeft] = useState(seconds)
  const [error, setError] = useState<string | null>(null)
  const warning = Math.min(WARNING, seconds / 2)

  const lock = () => {
    if (sent.current) return
    sent.current = true
    api.changeMode('lock').catch((e: unknown) => {
      sent.current = false // the next second tries again
      setError(e instanceof Error ? e.message : String(e))
    })
  }

  useEffect(() => {
    last.current = Date.now()
    // The clock counts, not the ticks: a hidden page or a sleeping computer ticks more slowly.
    // Reaching for a button of the countdown must not close it.
    const input = (event: Event) => {
      const box = event.target instanceof Element && event.target.closest('.confirm__box')
      const pressed = !(event instanceof KeyboardEvent) || ['Tab', 'Enter', ' ', 'Shift'].includes(event.key)
      if (event.isTrusted && !(box && pressed)) last.current = Date.now()
    }
    const names = ['pointermove', 'pointerdown', 'keydown', 'wheel', 'touchstart'] as const
    for (const name of names) window.addEventListener(name, input, { capture: true, passive: true })
    const timer = setInterval(() => {
      const rest = Math.max(0, Math.ceil(seconds - (Date.now() - last.current) / 1000))
      setLeft(rest)
      if (!rest) lock()
    }, 1000)
    return () => {
      clearInterval(timer)
      for (const name of names) window.removeEventListener(name, input, { capture: true })
    }
  }, [seconds])

  const stay = () => {
    last.current = Date.now()
    setLeft(seconds)
  }
  return (
    <ConfirmDialog open={left <= warning} title={t('models.workspace.lockSoon', { count: left })} error={error}
      confirmLabel={t('models.workspace.lockNow')} cancelLabel={t('models.workspace.stayUnlocked')}
      onConfirm={lock} onCancel={stay}>
      <p>{t('models.workspace.lockSoonText')}</p>
    </ConfirmDialog>
  )
}
