import { useCallback, useRef, useState } from 'react'
import { CircleAlert, FileText, X } from 'lucide-react'
import { api } from '../api/client'
import type { ChatDocument } from '../api/types'
import { errorText } from '../state/studio'
import { keptFiles, useKeepFiles } from '../lib/attachments'
import { tokensShort } from '../lib/chatExport'
import { t as translate, useT } from '../i18n'
import { IconButton, Spinner, cx } from './ui'

/** What the file picker offers; the server checks the content again. */
export const DOC_ACCEPT = '.pdf,.docx,.xlsx,.txt,.md,.markdown,application/pdf,text/plain,text/markdown'
export const DOC_MAX_BYTES = 25 * 1024 * 1024
export const DOC_MAX_COUNT = 5
const DOC_EXT = /\.(pdf|docx|xlsx|txt|text|md|markdown)$/i

/** "12 pages", only for a PDF. */
export function docPages(d: ChatDocument): string | null {
  return d.kind === 'pdf' && d.pages_total ? translate('chat.docs.pages', { count: d.pages_total }) : null
}

/** "12 pages · ≈ 9.4k tokens", or for a text file just the tokens. */
export function docMeta(d: ChatDocument): string {
  return [docPages(d), translate('chat.docs.tokens', { n: tokensShort(d.tokens) })].filter(Boolean).join(' · ')
}

/** Which pages of a cut PDF the chat model got: 1..shown of total. null: not cut, or cut somewhere in the text. */
export function docCutPages(d: ChatDocument): { shown: string; total: string } | null {
  if (!d.truncated || d.kind !== 'pdf' || !d.page_count || !d.pages_total || (d.page_count === 1 && d.pages_total === 1)) return null
  return { shown: String(d.page_count), total: String(d.pages_total) }
}

/** Amber, short: only part of the document goes to Qwen ("Only p. 1–19 of 40"). */
export function docCut(d: ChatDocument): string | null {
  if (!d.truncated) return null
  const part = docCutPages(d)
  return part ? translate('chat.docs.onlyPages', part) : translate('chat.docs.onlyStart')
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
export function ComposerDocs({ drafts, onOpen, onRemove }: { drafts: DocDraft[]; onOpen: (doc: ChatDocument) => void; onRemove: (key: string) => void }) {
  const t = useT()
  if (drafts.length === 0) return null
  const cutWhy = t('chat.docs.cutWhy')
  return (
    <ul className="composer__docs" aria-label={t('chat.docs.attached')}>
      {drafts.map((d) => {
        const cut = d.doc ? docCut(d.doc) : null
        const ready = d.state === 'ready' ? d.doc : undefined
        const Body = ready ? 'button' : 'div'
        return (
          <li
            key={d.key}
            className={cx('doc-chip', d.state === 'error' && 'is-error', cut && 'is-cut')}
            title={cut ? cutWhy : undefined}
          >
            <Body className="doc-chip__open" {...(ready && { type: 'button', title: t('chat.docs.open'), onClick: () => onOpen(ready) })}>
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
            </Body>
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

/** Documents of an own message: cards above the bubble; a click opens the panel. */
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
          title={t('chat.docs.open')}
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
