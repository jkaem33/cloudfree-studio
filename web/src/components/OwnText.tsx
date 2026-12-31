import { useLayoutEffect, useRef, useState } from 'react'
import { ChevronDown } from 'lucide-react'
import { quoteParts } from '../lib/quotes'
import { useT } from '../i18n'
import { cx } from './ui'

/** A longer own message is folded, so that its answer begins on the same screen. Always more than what stays visible. */
const LONG = 900
const LINES = 14
const isLong = (text: string) => text.length > LONG || text.split('\n').length > LINES

/** Opens the own message a search hit stands in, unless the hit shows anyway. */
export function unfoldOwnText(hit: Range | undefined) {
  const bubble = hit?.startContainer.parentElement?.closest('.msg__bubble.is-folded')
  const box = bubble?.querySelector('.own-text')
  if (hit && box && hit.getBoundingClientRect().bottom > box.getBoundingClientRect().bottom - 24) bubble?.querySelector<HTMLElement>('.own-more')?.click()
}

/** The bubble of an own message: quotes set off, a long text folded. */
export function OwnText({ text }: { text: string }) {
  const t = useT()
  const [open, setOpen] = useState(false)
  const more = useRef<HTMLButtonElement>(null)
  /** Where the button stood when it folded the text: it stays there, or the page would jump by the height of the text. */
  const stood = useRef<number | null>(null)
  const long = isLong(text)
  useLayoutEffect(() => {
    const scroller = more.current?.closest('.conv-scroll, .cb-scroll')
    if (stood.current != null && scroller) scroller.scrollTop += more.current!.getBoundingClientRect().top - stood.current
    stood.current = null
  }, [open])
  return (
    <div className={cx('msg__bubble', long && !open && 'is-folded')}>
      <div className="own-text">
        {quoteParts(text).map((part, i) => (part.quote ? <blockquote key={i}>{part.text}</blockquote> : <p key={i}>{part.text}</p>))}
      </div>
      {long && (
        <button ref={more} type="button" className="own-more" aria-expanded={open} onClick={() => {
          stood.current = open ? more.current!.getBoundingClientRect().top : null
          setOpen(!open)
        }}>
          <ChevronDown width={14} height={14} strokeWidth={1.75} aria-hidden />
          {t(open ? 'chatView.own.less' : 'chatView.own.all')}
        </button>
      )}
    </div>
  )
}
