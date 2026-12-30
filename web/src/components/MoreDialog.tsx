import { useEffect, useId, useRef, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { X } from 'lucide-react'
import { useT } from '../i18n'
import { IconButton, cx, useToastHost } from './ui'
import './more.css'

/** The frame of the self-check, the overview and the packages: title, scrolling body, footer. */
export function MoreDialog({ title, wide, onClose, foot, children }: {
  title: string
  wide?: boolean
  onClose: () => void
  foot?: ReactNode
  children: ReactNode
}) {
  const tr = useT()
  const ref = useRef<HTMLDialogElement>(null)
  useToastHost(ref, true)
  const titleId = useId()
  useEffect(() => {
    const dialog = ref.current
    const back = document.activeElement instanceof HTMLElement ? document.activeElement : null
    if (dialog && !dialog.open) dialog.showModal()
    return () => {
      dialog?.close()
      if (back?.isConnected && back.getClientRects().length) back.focus({ preventScroll: true })
    }
  }, [])
  return createPortal(
    <dialog
      ref={ref}
      className={cx('confirm bt-dialog', wide && 'more-wide')}
      aria-labelledby={titleId}
      onCancel={(e) => {
        if (e.target !== ref.current) return
        e.preventDefault()
        onClose()
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') e.stopPropagation()
      }}
      onClick={(e) => {
        if (e.target === ref.current) onClose()
      }}
    >
      <div className="bt">
        <header className="bt__head">
          <h2 id={titleId} className="confirm__title">{title}</h2>
          <IconButton label={tr('common.action.close')} onClick={onClose} size="sm">
            <X width={16} height={16} aria-hidden />
          </IconButton>
        </header>
        <div className="bt__body">{children}</div>
        {foot && <footer className="bt__foot more-foot">{foot}</footer>}
      </div>
    </dialog>,
    document.body,
  )
}
