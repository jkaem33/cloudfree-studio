import { useEffect, useRef } from 'react'
import { useT } from '../i18n'

/** Focus a button in `root` after the next render (never let focus fall to <body>). */
export function useFocusAfterRender() {
  const root = useRef<HTMLElement>(null)
  const pending = useRef<string | null>(null)
  useEffect(() => {
    const sel = pending.current
    if (!sel || !root.current) return
    const el = root.current.querySelector<HTMLElement>(sel)
    if (el) {
      pending.current = null
      el.focus()
    }
  })
  return { root, focusNext: (sel: string) => (pending.current = sel) }
}

/** Inline question before deleting; "No" gets the focus. */
export function DeleteConfirm({ label, busy, onNo, onYes }: { label: string; busy: boolean; onNo: () => void; onYes: () => void }) {
  const t = useT()
  return (
    <div
      className="cs-row__confirm"
      role="group"
      aria-label={label}
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          e.preventDefault()
          e.stopPropagation()
          onNo()
        }
      }}
    >
      <span className="cs-row__ask">{t('chat.settings.deleteAsk')}</span>
      <button type="button" className="btn btn--ghost btn--xs" autoFocus onClick={onNo}>
        {t('common.action.no')}
      </button>
      <button type="button" className="btn btn--danger btn--xs" onClick={onYes} disabled={busy}>
        {t('common.action.delete')}
      </button>
    </div>
  )
}
