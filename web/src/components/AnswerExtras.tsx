import { useEffect, useLayoutEffect, useRef } from 'react'
import { Bookmark, Copy, CornerDownRight, Ellipsis, Eye, FilePenLine, FoldVertical, GitFork, History, SquarePen, X } from 'lucide-react'
import type { AnswerCheck } from '../api/chatView'
import { calm, chatAction } from '../lib/chatView'
import { signsOf } from '../lib/copyAnswer'
import type { Source } from '../lib/knowledgeLinks'
import { useOffers } from '../lib/offers'
import { clearView } from '../lib/underlap'
import { useBookmark } from '../state/chatShelf'
import type { HintsApi } from '../state/chatHints'
import type { UiMessage } from '../state/chats'
import { errorText } from '../state/studio'
import { useT } from '../i18n'
import { MenuButton, NOTHING, type MenuEntry } from './ChatExtras'
import { IconButton, Spinner, copyText, useCopyAllowed, useToast } from './ui'
import './chat-surface.css'

/** What the menu of an answer also offers. */
export interface AnswerMore {
  edit?: () => void
  /** A new chat with everything up to this answer. */
  branch?: () => void
  /** Passages from the folders, for a copy. */
  sources?: Source[]
  /** From working in the chat (useChatFlow): an own chat with this answer, condensing. */
  flow: { topic: MenuEntry; condense: MenuEntry[] }
}

/** At the end of the foot of an answer: the bookmark once it is set, and the menu with everything that is needed less often. */
export function AnswerButtons({ chat, m, hints, more, last }: { chat: string; m: UiMessage; hints: HintsApi; more: AnswerMore; last?: boolean }) {
  const t = useT()
  const toast = useToast()
  const [on, toggle] = useBookmark(chat, m)
  const id = m.id!
  const label = on ? t('chatView.bookmark.remove') : t('chatView.bookmark.add')
  const mark = async () => {
    try {
      if (await toggle()) toast(t('chatView.bookmark.added'), 'neutral', { label: t('chatView.bookmark.show'), onClick: () => chatAction({ do: 'bookmarks' }) })
      else toast(t('chatView.bookmark.removed'))
    } catch (err) {
      toast(t('chatView.bookmark.failed', { error: errorText(err) }), 'error')
    }
  }
  const mayCopy = useCopyAllowed()
  const copySigns = async () => {
    if (await copyText(signsOf(m.content, more.sources))) toast(t('chat.answer.copied'))
    else toast(t('chat.menu.copyFailed'), 'error')
  }
  const icon = { width: 15, height: 15, strokeWidth: 1.75, 'aria-hidden': true } as const
  const items: MenuEntry[] = [
    { key: 'bookmark', label, icon: <Bookmark {...icon} fill={on ? 'currentColor' : 'none'} />, onSelect: () => void mark() },
    ...(more.edit ? [{ key: 'edit', label: t('chatTools.editor.open'), hint: t('chatView.more.editHint'), icon: <FilePenLine {...icon} />, onSelect: more.edit }] : []),
    ...(mayCopy ? [{ key: 'signs', label: t('chatView.more.signs'), hint: t('chatView.more.signsHint'), icon: <Copy {...icon} />, onSelect: () => void copySigns() }] : []),
    {
      key: 'check',
      label: t('chatView.more.check'),
      hint: t('chatView.more.checkHint'),
      icon: <Eye {...icon} />,
      disabled: hints.checks[id]?.state === 'running',
      onSelect: () => void hints.check(id).catch((err) => toast(errorText(err), 'error')),
    },
    { key: 'new', label: t('chatView.more.newChat'), icon: <SquarePen {...icon} />, onSelect: NOTHING, items: [
      more.flow.topic,
      ...(more.branch ? [{ key: 'branch', label: t('chatView.more.branch'), hint: t('chatView.more.branchHint'), icon: <GitFork {...icon} />, onSelect: more.branch }] : []),
    ] },
    ...(more.flow.condense.length ? [{ key: 'shorten', label: t('flow.condense.group'), hint: t('flow.condense.groupHint'), icon: <FoldVertical {...icon} />, onSelect: NOTHING, items: more.flow.condense }] : []),
  ]
  useOffers(last ? 'answer' : null, items)
  return (
    <>
      {on && (
        <button type="button" className="msg__copy is-marked" aria-pressed aria-label={label} title={label} onClick={() => void mark()}>
          <Bookmark {...icon} fill="currentColor" />
        </button>
      )}
      <MenuButton float label={t('chatView.more.label')} className="msg__copy" items={items}>
        <Ellipsis {...icon} />
      </MenuButton>
    </>
  )
}

/**
 * A new note under an answer further up may end below the message field (at the end of the chat: `useStayAtEnd`).
 * Who is at the end of that answer sees it at once, who reads somewhere else keeps the place.
 */
function useInView(what: string) {
  const box = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const el = box.current
    const scroller = el?.closest('.conv-scroll')
    if (!el || !scroller) return
    const view = clearView(scroller)
    const r = el.getBoundingClientRect()
    if (r.top < view.bottom + 48 && r.bottom > view.bottom) scroller.scrollBy({ top: r.bottom - view.bottom + 8, behavior: calm() ? 'auto' : 'smooth' })
  }, [what])
  return box
}

/** Under an answer: what the person may have overlooked. Not part of the history, so it says so. */
export function CheckNote({ id, check, hints }: { id: string; check: AnswerCheck | undefined; hints: HintsApi }) {
  const t = useT()
  const box = useInView(`${check?.state} ${check?.text ?? ''}`)
  // after every longer answer: only when there is something to say
  if (!check || (check.auto && check.state === 'done' && !check.text) || (check.auto && check.state !== 'done')) return null
  return (
    <aside ref={box} className="answer-extra check-note" aria-label={t('chatView.check.title')}>
      <Eye width={15} height={15} strokeWidth={1.75} aria-hidden className="check-note__icon" />
      <div className="check-note__text" role="status">
        {check.state === 'running' ? (
          <span className="check-note__wait"><Spinner size={13} /> {t('chatView.check.running')}</span>
        ) : check.state === 'failed' ? (
          t('chatView.check.failed', { detail: check.detail ?? '' })
        ) : (
          <>
            <strong className="check-note__title">{t('chatView.check.title')}</strong>
            <span>{check.text || t('chatView.check.nothing')}</span>
            <span className="check-note__side">{t('chatView.check.note')}</span>
          </>
        )}
      </div>
      {check.state === 'running' ? (
        <button type="button" className="link-btn" onClick={() => hints.dropCheck(id)}>{t('chatView.check.stop')}</button>
      ) : (
        <IconButton label={t('chatView.check.close')} size="sm" onClick={() => hints.dropCheck(id)}>
          <X width={14} height={14} strokeWidth={1.75} aria-hidden />
        </IconButton>
      )}
    </aside>
  )
}

/** Under the last answer: a click puts one into the message field, nothing is sent. */
export function NextQuestions({ questions, onTake }: { questions: string[]; onTake: (question: string) => void }) {
  const t = useT()
  if (!questions.length) return null
  return (
    <div className="answer-extra next-questions" role="group" aria-label={t('chatView.next.label')}>
      {questions.map((q) => (
        <button key={q} type="button" className="next-questions__item" title={t('chatView.next.take', { question: q })} onClick={() => onTake(q)}>
          <CornerDownRight width={14} height={14} strokeWidth={1.75} aria-hidden />
          <span>{q}</span>
        </button>
      ))}
    </div>
  )
}

/** Above the message field, when the person is back after a break. */
export function RecapNote({ text, onClose }: { text: string; onClose: () => void }) {
  const t = useT()
  const box = useRef<HTMLElement>(null)
  const inside = useRef(false)
  // closed by keyboard: the focus goes on in the message field
  useEffect(() => () => {
    if (inside.current) document.getElementById('composer-input')?.focus({ preventScroll: true })
  }, [])
  return (
    <aside ref={box} className="recap-note" aria-label={t('chatView.recap.label')}>
      <History width={15} height={15} strokeWidth={1.75} aria-hidden />
      <p><strong>{t('chatView.recap.label')}</strong> {text}</p>
      <IconButton label={t('chatView.recap.close')} size="sm" onClick={() => {
        inside.current = !!box.current?.contains(document.activeElement)
        onClose()
      }}>
        <X width={14} height={14} strokeWidth={1.75} aria-hidden />
      </IconButton>
    </aside>
  )
}
