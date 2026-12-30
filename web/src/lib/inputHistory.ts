/**
 * Arrow up in the empty message field brings back what was asked before, arrow down goes forward again,
 * as in a shell: first the questions of this chat, then those of other chats opened in this window.
 *
 * What is being written is never replaced: it starts only in an empty field, and a text that was brought
 * back and then changed counts as written. Inside a longer text the arrows move the caret as always.
 * Nothing is stored for it, and nothing from a temporary chat turns up in another chat.
 */
import { useEffect, useMemo, useRef } from 'react'

const MOST = 100

/** Questions of the chats seen in this window, by chat; the chat used last comes last. */
const seen = new Map<string, string[]>()

export function rememberQuestions(chat: string, questions: string[]) {
  if (!questions.length) return
  seen.delete(chat)
  seen.set(chat, questions.slice(-MOST))
}
/** Of a deleted chat; without one, of all. */
export const forgetQuestions = (chat?: string) => void (chat === undefined ? seen.clear() : seen.delete(chat))

/** Newest first; a text that comes several times stands where it was used last. */
export function questionList(chat: string | null, own: string[]): string[] {
  const others = [...seen].filter(([id]) => id !== chat).toReversed().flatMap(([, list]) => list.toReversed())
  return [...new Set([...own.toReversed(), ...others].map((q) => q.trim()).filter(Boolean))].slice(0, MOST)
}

/** Is the caret on the first (last) line as it is shown, wrapped lines included? */
export function caretLines(field: HTMLTextAreaElement): { first: boolean; last: boolean } {
  const { selectionStart: at, selectionEnd: end, value } = field
  if (at !== end) return { first: false, last: false }
  if (!value) return { first: true, last: true }
  const style = getComputedStyle(field)
  const twin = document.createElement('div')
  for (const name of ['boxSizing', 'width', 'padding', 'borderWidth', 'font', 'letterSpacing', 'wordSpacing', 'lineHeight', 'tabSize', 'textIndent'] as const) twin.style[name] = style[name]
  Object.assign(twin.style, { position: 'absolute', visibility: 'hidden', whiteSpace: 'pre-wrap', overflowWrap: 'break-word', top: '0', left: '-9999px', height: 'auto' })
  const mark = () => {
    const span = document.createElement('span')
    span.textContent = '\u200b'
    return span
  }
  const [start, caret, stop] = [mark(), mark(), mark()]
  twin.append(start, value.slice(0, at), caret, value.slice(at), stop)
  document.body.append(twin)
  const [top, own, bottom] = [start.offsetTop, caret.offsetTop, stop.offsetTop]
  twin.remove()
  // without a layout (tests) every line lies at 0: then the line breaks decide
  if (top === bottom) return { first: !value.slice(0, at).includes('\n'), last: !value.slice(at).includes('\n') }
  return { first: own <= top, last: own >= bottom }
}

interface Options {
  /** Name of the unsent message: another one starts anew. */
  home: string
  chat: string | null
  temporary: boolean
  /** Own messages of this chat, oldest first. */
  questions: string[]
  text: string
  setText: (text: string) => void
}

/** Returns the key handler of the message field: true when it brought something back. */
export function useInputHistory({ home, chat, temporary, questions, text, setText }: Options) {
  const place = useRef<{ home: string; index: number; shown: string } | null>(null)
  useEffect(() => {
    if (chat && !temporary) rememberQuestions(chat, questions)
  }, [chat, temporary, questions])
  const state = useRef({ home, chat, questions, text, setText })
  state.current = { home, chat, questions, text, setText }

  return useMemo(() => (e: React.KeyboardEvent<HTMLTextAreaElement>): boolean => {
    if ((e.key !== 'ArrowUp' && e.key !== 'ArrowDown') || e.shiftKey || e.altKey || e.metaKey || e.ctrlKey || e.nativeEvent.isComposing) return false
    const now = state.current
    const field = e.currentTarget
    let at = place.current
    // sent, changed or another chat: what stands there now is the person's own text
    if (at && (at.home !== now.home || at.shown !== now.text)) at = place.current = null
    const up = e.key === 'ArrowUp'
    if (!at && (now.text !== '' || !up)) return false
    const lines = caretLines(field)
    if (up ? !lines.first : !lines.last) return false
    const list = questionList(now.chat, now.questions)
    const index = (at?.index ?? -1) + (up ? 1 : -1)
    if (index >= list.length) {
      if (at) e.preventDefault() // the oldest one stays
      return !!at
    }
    e.preventDefault()
    const shown = index < 0 ? '' : list[index]
    place.current = index < 0 ? null : { home: now.home, index, shown }
    now.setText(shown)
    // up: the caret goes to the start of a long text, so that the next arrow up goes on
    requestAnimationFrame(() => {
      if (field.value !== shown) return
      const caret = up && !caretLines(field).first ? 0 : shown.length
      field.setSelectionRange(caret, caret)
    })
    return true
  }, [])
}
