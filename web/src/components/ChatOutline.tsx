import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { ListTree } from 'lucide-react'
import { calm } from '../lib/chatView'
import { ownWords } from '../lib/quotes'
import { ariaKeys } from '../lib/shortcuts'
import { clearView } from '../lib/underlap'
import type { UiMessage } from '../state/chats'
import { useT } from '../i18n'
import { useNameWithKeys, useShortcutText } from './ShortcutKeys'
import { IconButton, cx, useAnnounce } from './ui'

interface Question {
  key: string
  text: string
}

/** The piece of a turn that stands first on the page (attachments lie above the bubble). */
function topOf(bubble: HTMLElement): HTMLElement {
  return bubble.parentElement?.querySelector<HTMLElement>(':scope > :not(.sr-only)') ?? bubble
}

/** Jumping from question to question, by keys and from the list. */
export function useQuestions(scroller: React.RefObject<HTMLElement | null>, messages: UiMessage[]) {
  const t = useT()
  const announce = useAnnounce()
  const questions = useMemo<Question[]>(
    () => messages.filter((m) => m.role === 'user').map((m) => ({ key: m.key, text: ownWords(m.content) })),
    [messages],
  )
  const texts = useMemo(() => messages.filter((m) => m.role === 'user').map((m) => m.content.trim()), [messages])
  const bubbles = useCallback(() => {
    const el = scroller.current
    return questions.map((q) => el?.querySelector<HTMLElement>(`[data-turn="${CSS.escape(q.key)}"]`) ?? null)
  }, [scroller, questions])

  /** Index of the question the page is at: the last one whose top has reached the top of the view. */
  const current = useCallback(() => {
    const el = scroller.current
    if (!el) return -1
    const top = clearView(el).top + 24
    return bubbles().findLastIndex((b) => !!b && topOf(b).getBoundingClientRect().top <= top)
  }, [scroller, bubbles])

  /** Where the last jump went: near the end of a chat a question cannot reach the top of the view. */
  const last = useRef<{ index: number; top: number; until: number } | null>(null)
  const jump = useCallback((index: number, focus = false) => {
    const el = scroller.current
    const bubble = bubbles()[index]
    if (!el || !bubble) return
    const top = el.scrollTop + topOf(bubble).getBoundingClientRect().top - clearView(el).top - 16
    const target = Math.max(0, Math.min(top, el.scrollHeight - el.clientHeight))
    last.current = { index, top: target, until: Date.now() + 900 }
    el.scrollTo({ top: target, behavior: calm() ? 'auto' : 'smooth' })
    const text = bubble.querySelector<HTMLElement>('.msg__bubble')
    if (focus && text) {
      text.tabIndex = -1
      text.focus({ preventScroll: true })
    }
    bubble.classList.add('is-found')
    window.setTimeout(() => bubble.classList.remove('is-found'), 1600)
    announce(`${t('chatView.outline.at', { n: index + 1, total: questions.length })}: ${questions[index].text.slice(0, 120)}`)
  }, [scroller, bubbles, questions, announce, t])

  const step = useCallback((by: 1 | -1) => {
    const el = scroller.current
    if (!el || !questions.length) return
    const jumped = last.current
    const stay = !!jumped && (Date.now() < jumped.until || Math.abs(el.scrollTop - jumped.top) < 4)
    const at = stay ? jumped.index : current()
    const own = at >= 0 && !stay ? bubbles()[at] : null
    // in the middle of an answer the way back leads to its own question first
    const past = !!own && topOf(own).getBoundingClientRect().top < clearView(el).top - 8
    const next = by < 0 ? (past ? at : at - 1) : at + 1
    // someone who reads from question to question with the focus on them keeps it there; a half-written message keeps it too
    const reading = !!document.activeElement?.closest('.msg__bubble')
    if (next < 0) return jump(0, reading)
    if (next < questions.length) return jump(next, reading)
    last.current = null
    el.scrollTo({ top: el.scrollHeight, behavior: calm() ? 'auto' : 'smooth' })
    announce(t('chatView.outline.end'))
  }, [scroller, questions, current, bubbles, jump, announce, t])

  return { questions, texts, current, jump, step }
}

export type Questions = ReturnType<typeof useQuestions>

/** The questions of this chat as a list; a click goes there. */
export function ChatOutline({ questions, onClose }: {
  questions: Questions
  /** `picked`: a question was chosen, it has the focus now. */
  onClose: (picked: boolean) => void
}) {
  const t = useT()
  const keys = useShortcutText()
  const box = useRef<HTMLElement>(null)
  const [at] = useState(() => Math.max(0, questions.current()))
  useLayoutEffect(() => {
    const row = box.current?.querySelectorAll<HTMLElement>('.chat-outline__item')[at]
    row?.focus({ preventScroll: true })
    row?.scrollIntoView?.({ block: 'center' })
  }, [at])
  const close = useRef(onClose)
  close.current = onClose
  useEffect(() => {
    const away = (e: PointerEvent) => {
      const target = e.target as Element
      if (!box.current?.contains(target) && !target.closest('[data-outline-opener]')) close.current(false)
    }
    document.addEventListener('pointerdown', away)
    return () => document.removeEventListener('pointerdown', away)
  }, [])
  const list = questions.questions
  const [previous, next] = [keys('chat.previousQuestion'), keys('chat.nextQuestion')]
  return (
    <nav ref={box} className="pop chat-outline" aria-label={t('chatView.outline.open')}
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          e.preventDefault()
          e.stopPropagation()
          onClose(false)
          return
        }
        const rows = [...(box.current?.querySelectorAll<HTMLElement>('.chat-outline__item') ?? [])]
        const i = rows.indexOf(document.activeElement as HTMLElement)
        const to = { ArrowDown: Math.min(rows.length - 1, i + 1), ArrowUp: Math.max(0, i - 1), Home: 0, End: rows.length - 1 }[e.key]
        if (to === undefined || e.metaKey || e.ctrlKey || e.altKey) return
        e.preventDefault()
        rows[to]?.focus()
      }}>
      <h2 className="chat-outline__title">{t('chatView.outline.title', { count: list.length })}</h2>
      <ol className="chat-outline__list">
        {list.map((q, i) => (
          <li key={q.key}>
            <button type="button" className={cx('chat-outline__item', i === at && 'is-on')} aria-current={i === at || undefined}
              onClick={() => {
                onClose(true)
                questions.jump(i, true)
              }}>
              <span className="chat-outline__n" aria-hidden>{i + 1}</span>
              <span className="chat-outline__text">{q.text.slice(0, 200)}</span>
            </button>
          </li>
        ))}
      </ol>
      {previous && next && <p className="chat-outline__hint">{t('chatView.outline.hint', { previous, next })}</p>}
    </nav>
  )
}

/** Opens the list from the header. */
export function OutlineButton({ open, onToggle }: { open: boolean; onToggle: () => void }) {
  const named = useNameWithKeys()
  const t = useT()
  return (
    <IconButton label={named('shell.word.withKeys', 'chat.outline', { label: t('chatView.outline.open') })} data-outline-opener aria-expanded={open}
      aria-keyshortcuts={ariaKeys('chat.outline')} onClick={onToggle}>
      <ListTree width={18} height={18} strokeWidth={1.75} aria-hidden />
    </IconButton>
  )
}
