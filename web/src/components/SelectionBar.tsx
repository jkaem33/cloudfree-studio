import { useEffect, useEffectEvent, useLayoutEffect, useRef, useState } from 'react'
import { MessageCircleQuestion, Quote, SquarePen } from 'lucide-react'
import { pressed } from '../lib/shortcuts'
import { useT } from '../i18n'
import { useNameWithKeys } from './ShortcutKeys'
import { useMediaQuery, COARSE_QUERY } from './ui'
import './chat-flow.css'

const IN = '.msg__bubble, .msg__body .md'
const MOST = 8_000

/** Marked text inside one message of the chat, or null. */
function marked(scroller: HTMLElement): { text: string; rect: DOMRect } | null {
  const s = window.getSelection()
  if (!s || s.isCollapsed || !s.rangeCount) return null
  const range = s.getRangeAt(0)
  const of = (node: Node | null) => (node instanceof Element ? node : node?.parentElement)?.closest(IN)
  const from = of(s.anchorNode)
  if (!from || !scroller.contains(from) || !of(s.focusNode)) return null
  const text = s.toString().trim()
  return text ? { text: text.slice(0, MOST), rect: range.getBoundingClientRect() } : null
}

/** Beside marked text: quote it, ask about it in between, or start a chat of its own. */
export function SelectionBar({ scroller, onQuote, onAside, onChat }: {
  scroller: React.RefObject<HTMLElement | null>
  onQuote: (text: string) => void
  onAside: ((text: string) => void) | null
  onChat: (text: string) => void
}) {
  const t = useT()
  const named = useNameWithKeys()
  const coarse = useMediaQuery(COARSE_QUERY)
  const [at, setAt] = useState<{ text: string; rect: DOMRect } | null>(null)
  const bar = useRef<HTMLDivElement>(null)
  const down = useRef(false)

  const look = useEffectEvent(() => {
    const el = scroller.current
    if (el && !down.current) setAt(marked(el))
  })
  const onKey = useEffectEvent((e: KeyboardEvent) => {
    if (e.key === 'Escape' && at && !e.defaultPrevented) {
      e.preventDefault()
      window.getSelection()?.removeAllRanges()
      return setAt(null)
    }
    if (!scroller.current || !pressed(e, 'chat.quote')) return
    const now = marked(scroller.current)
    if (!now) return
    e.preventDefault()
    take(onQuote, now.text)
  })
  useEffect(() => {
    let timer = 0
    const soon = () => { window.clearTimeout(timer); timer = window.setTimeout(look, 160) }
    const press = (e: PointerEvent) => { down.current = !bar.current?.contains(e.target as Node); if (down.current) setAt(null) }
    const up = () => { down.current = false; soon() }
    const key = (e: KeyboardEvent) => onKey(e)
    const gone = () => setAt(null)
    const el = scroller.current
    document.addEventListener('selectionchange', soon)
    document.addEventListener('pointerdown', press)
    document.addEventListener('pointerup', up)
    document.addEventListener('pointercancel', up)
    window.addEventListener('keydown', key, true)
    window.addEventListener('resize', gone)
    el?.addEventListener('scroll', soon, { passive: true })
    return () => {
      window.clearTimeout(timer)
      document.removeEventListener('selectionchange', soon)
      document.removeEventListener('pointerdown', press)
      document.removeEventListener('pointerup', up)
      document.removeEventListener('pointercancel', up)
      window.removeEventListener('keydown', key, true)
      window.removeEventListener('resize', gone)
      el?.removeEventListener('scroll', soon)
    }
  }, [scroller])
  // above the text, below it where a finger has its own menu above; always inside the chat
  useLayoutEffect(() => {
    const el = bar.current
    const box = scroller.current?.getBoundingClientRect()
    if (!el || !at || !box) return
    const w = el.offsetWidth
    const h = el.offsetHeight
    const above = !coarse && at.rect.top - h - 8 > box.top
    const top = above ? at.rect.top - h - 8 : at.rect.bottom + (coarse ? 28 : 8)
    const out = at.rect.bottom < box.top || at.rect.top > box.bottom
    el.style.visibility = out ? 'hidden' : ''
    el.style.left = `${Math.round(Math.min(Math.max(box.left + 8, at.rect.left + at.rect.width / 2 - w / 2), box.right - w - 8))}px`
    el.style.top = `${Math.round(Math.min(Math.max(box.top + 8, top), box.bottom - h - 8))}px`
  }, [at, coarse, scroller])

  if (!at) return null
  const take = (go: (text: string) => void, text = at.text) => {
    window.getSelection()?.removeAllRanges()
    setAt(null)
    go(text)
  }
  const icon = { width: 14, height: 14, strokeWidth: 1.75, 'aria-hidden': true } as const
  return (
    // the text stays marked while a button is pressed
    <div ref={bar} className="pop mark-bar" role="toolbar" aria-label={t('flow.select.label')} onPointerDown={(e) => e.preventDefault()}>
      <button type="button" className="mark-bar__btn" title={named('flow.select.quoteTitle', 'chat.quote')} onClick={() => take(onQuote)}>
        <Quote {...icon} /> {t('flow.select.quote')}
      </button>
      {onAside && (
        <button type="button" className="mark-bar__btn" title={t('flow.select.asideTitle')} onClick={() => take(onAside)}>
          <MessageCircleQuestion {...icon} /> {t('flow.select.aside')}
        </button>
      )}
      <button type="button" className="mark-bar__btn" title={t('flow.select.chatTitle')} onClick={() => take(onChat)}>
        <SquarePen {...icon} /> {t('flow.select.chat')}
      </button>
    </div>
  )
}
