import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { CircleAlert, FileText, X } from 'lucide-react'
import { api } from '../api/client'
import type { ChatDocument, ChatDocumentFull } from '../api/types'
import { errorText } from '../state/studio'
import { keptFiles, useKeepFiles } from '../lib/attachments'
import { tokensShort } from '../lib/chatExport'
import { t as translate, useT } from '../i18n'
import { ErrorNote, IconButton, Spinner, cx, useToastHost } from './ui'

/** What the file picker offers; the server checks the content again. */
export const DOC_ACCEPT = '.pdf,.docx,.xlsx,.txt,.md,.markdown,application/pdf,text/plain,text/markdown'
export const DOC_MAX_BYTES = 25 * 1024 * 1024
export const DOC_MAX_COUNT = 5
const DOC_EXT = /\.(pdf|docx|xlsx|txt|text|md|markdown)$/i

/** "12 pages · ≈ 9.4k tokens", or for a text file just the tokens. */
export function docMeta(d: ChatDocument): string {
  const parts: string[] = []
  if (d.kind === 'pdf' && d.pages_total) {
    parts.push(translate('chat.docs.pages', { count: d.pages_total }))
  }
  parts.push(translate('chat.docs.tokens', { n: tokensShort(d.tokens) }))
  return parts.join(' · ')
}

/** Which part of a cut document Qwen got: pages 1..shown of total (PDF), or the beginning. */
function cutInfo(d: ChatDocument): { shown: number; total: number } | 'start' | null {
  if (!d.truncated) return null
  if (d.kind === 'pdf' && d.page_count && d.pages_total && !(d.page_count === 1 && d.pages_total === 1))
    return { shown: d.page_count, total: d.pages_total }
  return 'start'
}

/** Amber, short: only part of the document goes to Qwen ("Only p. 1–19 of 40"). */
export function docCut(d: ChatDocument): string | null {
  const cut = cutInfo(d)
  if (!cut) return null
  return cut === 'start' ? translate('chat.docs.onlyStart') : translate('chat.docs.onlyPages', { shown: String(cut.shown), total: String(cut.total) })
}

/** Chip and card line: the cut (amber) with the tokens, else pages and tokens. */
function docLine(d: ChatDocument): string {
  const cut = docCut(d)
  return cut ? `${cut} · ${translate('chat.docs.tokens', { n: tokensShort(d.tokens) })}` : docMeta(d)
}

export interface DocDraft {
  key: string
  /** Name of the unsent message it belongs to (`chatDraft`): another chat does not show it. */
  chat: string
  name: string
  state: 'uploading' | 'ready' | 'error'
  doc?: ChatDocument
  error?: string
  ctrl?: AbortController
  /** Sent with the message that is being answered: hidden, dropped once the send is through. */
  sending?: boolean
}

let draftSeq = 0

/** Documents attached in the composer of `chat`: uploaded (text extracted) right away, sent with the message. */
export function useDocumentDrafts(chat: string) {
  const [drafts, setDrafts] = useState<DocDraft[]>(() =>
    keptFiles<ChatDocument>('documents').map(({ chat, value }) => ({ key: `d${++draftSeq}`, chat, name: value.name, state: 'ready', doc: value })))
  useKeepFiles('documents', drafts.flatMap((d) => (d.doc && !d.sending ? [{ chat: d.chat, value: d.doc }] : [])))
  const draftsRef = useRef(drafts)
  draftsRef.current = drafts

  const patch = (key: string, fn: (d: DocDraft) => DocDraft) => setDrafts((all) => all.map((d) => (d.key === key ? fn(d) : d)))

  const add = useCallback((files: Iterable<File>) => {
    const list = [...files]
    const room = DOC_MAX_COUNT - draftsRef.current.filter((d) => d.chat === chat && d.state !== 'error' && !d.sending).length
    const next: DocDraft[] = []
    list.forEach((file, i) => {
      const key = `d${++draftSeq}`
      if (i >= room) {
        next.push({ key, chat, name: file.name, state: 'error', error: translate('chat.docs.tooMany', { count: DOC_MAX_COUNT }) })
        return
      }
      if (!DOC_EXT.test(file.name) && file.type !== 'application/pdf' && !file.type.startsWith('text/')) {
        next.push({ key, chat, name: file.name, state: 'error', error: translate('chat.docs.onlyTypes') })
        return
      }
      if (file.size > DOC_MAX_BYTES) {
        next.push({ key, chat, name: file.name, state: 'error', error: translate('chat.docs.tooLarge', { n: DOC_MAX_BYTES / 1024 / 1024 }) })
        return
      }
      const ctrl = new AbortController()
      next.push({ key, chat, name: file.name, state: 'uploading', ctrl })
      api
        .uploadDocument(file, ctrl.signal)
        .then((doc) => patch(key, (d) => ({ ...d, state: 'ready', doc, ctrl: undefined })))
        .catch((err) => {
          if (ctrl.signal.aborted) return
          patch(key, (d) => ({ ...d, state: 'error', error: errorText(err), ctrl: undefined }))
        })
    })
    setDrafts((all) => [...all, ...next])
  }, [chat])

  const remove = useCallback((key: string) => {
    const d = draftsRef.current.find((x) => x.key === key)
    if (!d) return
    d.ctrl?.abort()
    // attached but not sent: the server drops its copy of the text
    if (d.state === 'ready' && d.doc) void api.discardDocument(d.doc.id).catch(() => {})
    setDrafts((all) => all.filter((x) => x.key !== key))
  }, [])

  /**
   * Sending: the documents leave the composer at once (they show on the message), and so do the
   * notes about refused files. Returns `done(sent)`: sent = drop them for good; otherwise (the
   * send failed) they come back.
   */
  const take = useCallback(() => {
    const keys = new Set(draftsRef.current.filter((d) => d.chat === chat && d.state !== 'uploading' && !d.sending).map((d) => d.key))
    setDrafts((all) => all.map((d) => (keys.has(d.key) ? { ...d, sending: true } : d)))
    return (sent: boolean) =>
      setDrafts((all) => (sent ? all.filter((d) => !keys.has(d.key)) : all.map((d) => (keys.has(d.key) ? { ...d, sending: false } : d))))
  }, [chat])

  /** Another chat goes on with the message (see `moveDraft`). */
  const move = useCallback((from: string, to: string) => setDrafts((all) => all.map((d) => (d.chat === from ? { ...d, chat: to } : d))), [])

  const shown = drafts.filter((d) => d.chat === chat && !d.sending)
  return {
    drafts: shown,
    add,
    remove,
    take,
    move,
    ready: shown.filter((d) => d.state === 'ready' && d.doc).map((d) => d.doc as ChatDocument),
    uploading: shown.some((d) => d.state === 'uploading'),
  }
}

/** The attached documents above the composer input. */
export function ComposerDocs({ drafts, onRemove }: { drafts: DocDraft[]; onRemove: (key: string) => void }) {
  const t = useT()
  if (drafts.length === 0) return null
  const cutWhy = t('chat.docs.cutWhy')
  return (
    <ul className="composer__docs" aria-label={t('chat.docs.attached')}>
      {drafts.map((d) => {
        const cut = d.doc ? docCut(d.doc) : null
        return (
          <li
            key={d.key}
            className={cx('doc-chip', d.state === 'error' && 'is-error', cut && 'is-cut')}
            title={cut ? cutWhy : undefined}
          >
            <span className="doc-chip__icon" aria-hidden>
              {d.state === 'uploading' ? (
                <Spinner size={14} />
              ) : d.state === 'error' ? (
                <CircleAlert width={15} height={15} strokeWidth={1.75} />
              ) : (
                <FileText width={15} height={15} strokeWidth={1.75} />
              )}
            </span>
            <span className="doc-chip__text">
              <span className="doc-chip__name" title={d.name}>
                {d.name}
              </span>
              <span className="doc-chip__meta" role={d.state === 'error' ? 'alert' : undefined}>
                {d.state === 'uploading' ? t('chat.docs.reading') : d.state === 'error' ? d.error : docLine(d.doc!)}
              </span>
              {/* the reason is also in the title; that one only shows on hover */}
              {cut && <span className="sr-only">. {cutWhy}</span>}
            </span>
            <IconButton
              label={t('chat.docs.remove', { name: d.name })}
              size="sm"
              className="doc-chip__remove"
              onClick={() => onRemove(d.key)}
            >
              <X width={14} height={14} aria-hidden />
            </IconButton>
          </li>
        )
      })}
    </ul>
  )
}

/** Documents of an own message: cards above the bubble; a click opens the page view. */
export function MessageDocs({ docs, onOpen }: { docs: ChatDocument[]; onOpen: (doc: ChatDocument) => void }) {
  const t = useT()
  return (
    <div className="msg-docs">
      {docs.map((d) => (
        <button
          key={d.id}
          type="button"
          className="msg-doc"
          onClick={() => onOpen(d)}
          title={d.kind === 'pdf' ? t('chat.docs.viewPages') : t('chat.docs.viewText')}
        >
          <span className="msg-doc__icon" aria-hidden>
            <FileText width={16} height={16} strokeWidth={1.75} />
          </span>
          <span className="msg-doc__text">
            <span className="msg-doc__name">{d.name}</span>
            <span className={cx('msg-doc__meta', d.truncated && 'is-cut')}>{docLine(d)}</span>
          </span>
        </button>
      ))}
    </div>
  )
}

/**
 * The text Qwen got from a document, page by page (PDF) or in one piece. Opens at `page`
 * when an answer's "(p. 3)" was clicked. Read-only; the original file is not stored.
 */
export function DocumentViewer({
  chatId,
  doc,
  page,
  choices,
  onChoose,
  onClose,
}: {
  chatId: string | null
  doc: ChatDocument | null
  page: number | null
  /** "p. 3" in an answer about several PDFs: every document that has that page. */
  choices?: ChatDocument[]
  onChoose?: (doc: ChatDocument) => void
  onClose: () => void
}) {
  const t = useT()
  const ref = useRef<HTMLDialogElement>(null)
  const bodyRef = useRef<HTMLDivElement>(null)
  const titleId = useId()
  const [state, setState] = useState<{ key: string; full: ChatDocumentFull | null; error: string | null }>({
    key: '',
    full: null,
    error: null,
  })
  const open = !!doc && !!chatId
  useToastHost(ref, open)
  const key = open ? `${chatId}/${doc.id}` : ''
  const [reload, setReload] = useState(0)

  useEffect(() => {
    const d = ref.current
    if (!d) return
    if (open && !d.open) d.showModal()
    if (!open && d.open) d.close()
  }, [open])

  useEffect(() => {
    if (!open || !chatId || !doc) return
    let live = true
    setState((s) => (s.key === key && s.full ? s : { key, full: null, error: null }))
    api
      .chatDocument(chatId, doc.id)
      .then((full) => live && setState({ key, full, error: null }))
      .catch((err) => live && setState({ key, full: null, error: errorText(err) }))
    return () => {
      live = false
    }
  }, [open, chatId, doc, key, reload])

  const full = state.key === key ? state.full : null
  // jump to the cited page once the text is there
  useEffect(() => {
    const body = bodyRef.current
    if (!full || !body) return
    const target = page ? body.querySelector<HTMLElement>(`[data-page="${page}"]`) : null
    if (target) {
      body.scrollTop = target.offsetTop - body.offsetTop - 8
      target.focus({ preventScroll: true })
    } else body.scrollTop = 0
  }, [full, page])

  const pdf = doc?.kind === 'pdf'
  const missing = pdf && page && full && !full.pages.some((p) => p.n === page)
  const cut = doc ? cutInfo(doc) : null

  return (
    <dialog
      ref={ref}
      className="confirm bt-dialog dv-dialog"
      aria-labelledby={titleId}
      onCancel={(e) => {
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
          <div className="dv__title">
            <h2 id={titleId} className="confirm__title dv__name">
              {doc?.name ?? t('chat.docs.fallbackName')}
            </h2>
            {doc && <p className="dv__meta">{docMeta(doc)}</p>}
          </div>
          <IconButton label={t('common.action.close')} onClick={onClose} size="sm">
            <X width={16} height={16} aria-hidden />
          </IconButton>
        </header>
        {choices && choices.length > 1 && doc && (
          <div className="dv__choices" role="group" aria-label={t('chat.docs.choicesLabel', { page: String(page ?? '') })}>
            <span className="dv__choices-label">{t('chat.docs.choicesText', { page: String(page ?? '') })}</span>
            {choices.map((c) => (
              <button
                key={c.id}
                type="button"
                className={cx('chip', c.id === doc.id && 'is-on')}
                aria-pressed={c.id === doc.id}
                onClick={() => onChoose?.(c)}
              >
                <FileText width={14} height={14} strokeWidth={1.75} aria-hidden />
                <span className="dv__choice-name">{c.name}</span>
              </button>
            ))}
          </div>
        )}
        {(cut || missing) && (
          <p className="dv__note" role="note">
            <CircleAlert width={14} height={14} strokeWidth={1.75} aria-hidden />
            {missing
              ? cut && cut !== 'start'
                ? t('chat.docs.missingPagePages', { page: String(page), shown: String(cut.shown), total: String(cut.total) })
                : t('chat.docs.missingPageStart', { page: String(page) })
              : pdf && cut && cut !== 'start'
                ? t('chat.docs.cutPages', { shown: String(cut.shown), total: String(cut.total) })
                : t('chat.docs.cutStart')}
          </p>
        )}
        <div className="bt__body dv__body" ref={bodyRef}>
          {!full && !state.error && (
            <div className="dv__loading">
              <Spinner size={16} />
              <span>{t('chat.docs.loading')}</span>
            </div>
          )}
          {state.error && state.key === key && (
            <ErrorNote onRetry={() => setReload((n) => n + 1)}>{t('chat.docs.loadFailed', { error: state.error })}</ErrorNote>
          )}
          {full &&
            full.pages.map((p) => (
              <section
                key={p.n}
                className={cx('dv-page', pdf && page === p.n && 'is-target')}
                data-page={p.n}
                tabIndex={-1}
                aria-label={pdf ? t('chat.docs.page', { n: String(p.n) }) : undefined}
              >
                {pdf && <h3 className="dv-page__label">{t('chat.docs.page', { n: String(p.n) })}</h3>}
                <p className="dv-page__text">{p.text || <span className="dv-page__empty">{t('chat.docs.emptyPage')}</span>}</p>
              </section>
            ))}
        </div>
        <p className="dv__foot">{t('chat.docs.foot')}</p>
      </div>
    </dialog>
  )
}
