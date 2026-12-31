import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { ChevronDown, ChevronUp, Search, X } from 'lucide-react'
import { MAX_HITS, canPaint, clearPaint, findAll, findHits, hitBoxes, paint, type Box, type Hit } from '../lib/chatFind'
import { reveal, useShownView } from '../lib/chatView'
import { clearView } from '../lib/underlap'
import type { UiMessage } from '../state/chats'
import { integer } from '../lib/format'
import { useT } from '../i18n'
import { sourceName } from './Knowledge'
import { unfoldOwnText } from './OwnText'
import { IconButton } from './ui'

/** The text looked for last, for the next time the bar opens. */
let lastQuery = ''

/** One line of selected text in the chat: what the person wants to look for. */
function selected(root: HTMLElement | null): string {
  const now = window.getSelection()
  const text = now && !now.isCollapsed && root?.contains(now.anchorNode) ? now.toString().trim() : ''
  return text && text.length <= 100 && !text.includes('\n') ? text : ''
}

/** The hit stands in thinking or sources, which can be folded. */
const inFold = (hit: Hit) => !!hit.range.startContainer.parentElement?.closest('.think__text, .msg-source')

/** A long code block or own message that is folded opens for the hit in it. */
export function openFor(hit: Range | undefined) {
  hit?.startContainer.parentElement?.closest('.md-code.is-folded')?.querySelector<HTMLElement>('.md-code__more')?.click()
  unfoldOwnText(hit)
}

function bringIntoView(range: Range, scroller: HTMLElement) {
  if (typeof range.getBoundingClientRect !== 'function') return
  // long code and tables scroll by themselves
  for (let box = range.startContainer.parentElement; box && box !== scroller; box = box.parentElement) {
    const [hit, frame] = [range.getBoundingClientRect(), box.getBoundingClientRect()]
    if (box.scrollWidth > box.clientWidth + 1 && (hit.left < frame.left || hit.right > frame.right)) box.scrollLeft += hit.left - frame.left - frame.width / 3
    if (box.scrollHeight > box.clientHeight + 1 && box.clientHeight && (hit.top < frame.top || hit.bottom > frame.bottom)) box.scrollTop += hit.top - frame.top - frame.height / 3
  }
  const hit = range.getBoundingClientRect()
  const view = clearView(scroller)
  if (hit.top < view.top + 16 || hit.bottom > view.bottom - 24) scroller.scrollTop += hit.top - view.top - view.height * 0.35
}

/** Search in the open chat (⌘F): hits counted and marked, Enter goes on, Shift+Enter back, Escape closes. */
export function ChatFind({ scroller, messages, seq, onClose }: {
  scroller: React.RefObject<HTMLElement | null>
  messages: UiMessage[]
  /** New each time the search is asked for: the field takes the focus again. */
  seq: number
  onClose: () => void
}) {
  const t = useT()
  const input = useRef<HTMLInputElement>(null)
  const bar = useRef<HTMLDivElement>(null)
  const [query, setQuery] = useState(() => selected(scroller.current) || lastQuery)
  const [found, setFound] = useState({ total: 0, now: -1, inFolds: 0 })
  const [open, setOpen] = useState(false)
  const [boxes, setBoxes] = useState<Box[]>([])
  const hits = useRef<Hit[]>([])
  const now = useRef(-1)
  /** Go to the first hit below the top of the page once the hits of a new text are there. */
  const start = useRef(true)

  // the bar lies over the top of the chat: that much more room there, or a hit in the first question stays under it
  useLayoutEffect(() => {
    const [el, own] = [scroller.current, bar.current]
    if (!el || !own) return
    const room = (px: number) => {
      const top = () => parseFloat(getComputedStyle(el).paddingTop) || 0
      const before = top()
      el.style.setProperty('--find-h', `${px}px`)
      el.scrollTop += top() - before // what is being read stays where it is
    }
    const measure = () => room(own.offsetHeight + 8)
    measure()
    const size = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure)
    size?.observe(own)
    return () => {
      size?.disconnect()
      room(0)
    }
  }, [scroller])

  const show = useCallback((index: number, jump: boolean) => {
    now.current = index
    paint(hits.current, index)
    const area = scroller.current?.querySelector<HTMLElement>('.conv')
    if (!canPaint() && area && typeof hits.current[0]?.range.getClientRects === 'function') setBoxes(hitBoxes(hits.current, index, area))
    setFound({ total: hits.current.length, now: index, inFolds: hits.current.filter(inFold).length })
    const hit = hits.current[index]
    const el = scroller.current
    if (!jump || !hit || !el) return
    openFor(hit.range)
    requestAnimationFrame(() => bringIntoView(hit.range, el))
  }, [scroller])

  const scan = useCallback((text: string) => {
    const el = scroller.current
    const area = el?.querySelector<HTMLElement>('.conv')
    hits.current = area ? findHits(area, text) : []
    if (!hits.current.length) {
      clearPaint()
      setBoxes([])
      now.current = -1
      return setFound({ total: 0, now: -1, inFolds: 0 })
    }
    if (!start.current && now.current >= 0) return show(Math.min(now.current, hits.current.length - 1), false)
    start.current = false
    const top = el ? clearView(el).top : 0
    const below = hits.current.findIndex((h) => typeof h.range.getBoundingClientRect === 'function' && h.range.getBoundingClientRect().bottom >= top)
    show(Math.max(0, below), true)
  }, [scroller, show])

  useEffect(() => {
    lastQuery = query
    start.current = true
    scan(query)
  }, [query, scan])

  const view = useShownView()
  const seenIn = useRef(view)
  // the chat goes on while the bar is open: an answer is written, code gets its colours, parts open
  useEffect(() => {
    const area = scroller.current?.querySelector('.conv')
    if (!area) return
    let timer = 0
    const again = () => {
      window.clearTimeout(timer)
      timer = window.setTimeout(() => scan(query), 150)
    }
    const watch = new MutationObserver((list) => {
      if (list.some((m) => !(m.target instanceof Element && m.target.closest('.find-boxes')))) again()
    })
    watch.observe(area, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['open'] })
    if (seenIn.current !== view) again()
    seenIn.current = view
    const size = typeof ResizeObserver === 'undefined' || canPaint() ? null : new ResizeObserver(again)
    size?.observe(area)
    return () => {
      window.clearTimeout(timer)
      watch.disconnect()
      size?.disconnect()
    }
  }, [scroller, query, scan, view])

  useLayoutEffect(() => {
    input.current?.focus()
    input.current?.select()
  }, [seq])
  useEffect(() => () => {
    clearPaint()
    reveal(false)
  }, [])

  // thinking and sources are folded: say how many hits wait there, and open them on request
  const folded = useMemo(() => {
    if (open || !query.trim()) return 0
    const texts = messages.flatMap((m) => [
      ...(m.role === 'assistant' && m.thinking ? [m.thinking] : []),
      ...(m.wissen ?? []).flatMap((p) => [sourceName(p), p.text]),
    ])
    return texts.reduce((n, text) => n + findAll(text, query).length, 0)
  }, [open, query, messages])
  const closed = Math.max(0, folded - found.inFolds)

  const go = (by: 1 | -1) => {
    const total = hits.current.length
    if (total) show((now.current + by + total) % total, true)
  }
  const area = scroller.current?.querySelector('.conv')
  return (
    <div ref={bar} className="pop chat-find" role="search" aria-label={t('chatView.find.label')}
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          e.preventDefault()
          e.stopPropagation()
          onClose()
        }
      }}>
      <div className="chat-find__row">
        <Search width={15} height={15} strokeWidth={1.75} aria-hidden className="chat-find__icon" />
        <input
          ref={input}
          className="chat-find__input"
          type="text"
          value={query}
          aria-label={t('chatView.find.label')}
          placeholder={t('chatView.find.placeholder')}
          autoComplete="off"
          spellCheck={false}
          enterKeyHint="search"
          maxLength={200}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key !== 'Enter' || e.nativeEvent.isComposing) return
            e.preventDefault()
            go(e.shiftKey ? -1 : 1)
          }}
        />
        <span className="chat-find__count" role="status">
          {!query.trim() ? '' : found.total
            ? t('chatView.find.count', { n: integer(found.now + 1), total: integer(found.total) + (found.total >= MAX_HITS ? '+' : '') })
            : t('chatView.find.none')}
        </span>
        <IconButton label={t('chatView.find.previous')} size="sm" disabled={!found.total} onClick={() => go(-1)}>
          <ChevronUp width={16} height={16} strokeWidth={1.75} aria-hidden />
        </IconButton>
        <IconButton label={t('chatView.find.next')} size="sm" disabled={!found.total} onClick={() => go(1)}>
          <ChevronDown width={16} height={16} strokeWidth={1.75} aria-hidden />
        </IconButton>
        <IconButton label={t('chatView.find.close')} size="sm" onClick={onClose}>
          <X width={16} height={16} strokeWidth={1.75} aria-hidden />
        </IconButton>
      </div>
      {closed > 0 && (
        <p className="chat-find__closed">
          <span>{t('chatView.find.closed', { count: closed })}</span>
          <button type="button" className="link-btn" onClick={() => {
            setOpen(true)
            reveal(true)
            // the first of them is the one the person wants to see
            const before = hits.current.length
            window.setTimeout(() => {
              scan(query)
              const first = hits.current.length > before ? hits.current.findIndex(inFold) : -1
              if (first >= 0) show(first, true)
              input.current?.focus()
            }, 60)
          }}>
            {t('chatView.find.open')}
          </button>
        </p>
      )}
      {area && boxes.length > 0 && createPortal(
        <div className="find-boxes" aria-hidden>
          {boxes.map((b, i) => <i key={i} className={b.now ? 'is-now' : undefined} style={{ top: b.top, left: b.left, width: b.width, height: b.height }} />)}
        </div>,
        area,
      )}
    </div>
  )
}
