import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { CircleAlert, FileText, X } from 'lucide-react'
import { api } from '../api/client'
import type { ChatDocument, ChatDocumentFull } from '../api/types'
import { errorText } from '../state/studio'
import { tokensShort } from '../lib/chatExport'
import { integer } from '../lib/format'
import { ErrorNote, IconButton, Spinner, cx } from './ui'

/** What the file picker offers; the server checks the content again. */
export const DOC_ACCEPT = '.pdf,.txt,.md,.markdown,application/pdf,text/plain,text/markdown'
export const DOC_MAX_BYTES = 25 * 1024 * 1024
export const DOC_MAX_COUNT = 5
const DOC_EXT = /\.(pdf|txt|text|md|markdown)$/i

/** "12 Seiten · ≈ 9,4k Token", or for a text file just the tokens. */
export function docMeta(d: ChatDocument): string {
  const parts: string[] = []
  if (d.kind === 'pdf' && d.pages_total) {
    parts.push(d.pages_total === 1 ? '1 Seite' : `${integer(d.pages_total)} Seiten`)
  }
  parts.push(`≈ ${tokensShort(d.tokens)} Token`)
  return parts.join(' · ')
}

/** Amber, short: only part of the document goes to Qwen ("Nur S. 1–19 von 40"). */
export function docCut(d: ChatDocument): string | null {
  if (!d.truncated) return null
  if (d.kind === 'pdf' && d.page_count && d.pages_total && !(d.page_count === 1 && d.pages_total === 1))
    return `Nur S. 1–${d.page_count} von ${d.pages_total}`
  return 'Nur der Anfang'
}

const lower = (t: string | null) => (t ? t.charAt(0).toLowerCase() + t.slice(1) : '')

const CUT_WHY = 'Zu lang für eine Nachricht: Qwen bekommt nur den Teil ab dem Anfang.'

/** Chip and card line: the cut (amber) with the tokens, else pages and tokens. */
function docLine(d: ChatDocument): string {
  const cut = docCut(d)
  return cut ? `${cut} · ≈ ${tokensShort(d.tokens)} Token` : docMeta(d)
}

export interface DocDraft {
  key: string
  name: string
  state: 'uploading' | 'ready' | 'error'
  doc?: ChatDocument
  error?: string
  ctrl?: AbortController
}

let draftSeq = 0

/** Documents attached in the composer: uploaded (text extracted) right away, sent with the message. */
export function useDocumentDrafts() {
  const [drafts, setDrafts] = useState<DocDraft[]>([])
  const draftsRef = useRef(drafts)
  draftsRef.current = drafts

  const patch = (key: string, fn: (d: DocDraft) => DocDraft) => setDrafts((all) => all.map((d) => (d.key === key ? fn(d) : d)))

  const add = useCallback((files: Iterable<File>) => {
    const list = [...files]
    const room = DOC_MAX_COUNT - draftsRef.current.filter((d) => d.state !== 'error').length
    const next: DocDraft[] = []
    list.forEach((file, i) => {
      const key = `d${++draftSeq}`
      if (i >= room) {
        next.push({ key, name: file.name, state: 'error', error: `Höchstens ${DOC_MAX_COUNT} Dokumente pro Nachricht.` })
        return
      }
      if (!DOC_EXT.test(file.name) && file.type !== 'application/pdf' && !file.type.startsWith('text/')) {
        next.push({ key, name: file.name, state: 'error', error: 'Nur PDF, TXT oder Markdown.' })
        return
      }
      if (file.size > DOC_MAX_BYTES) {
        next.push({ key, name: file.name, state: 'error', error: 'Größer als 25 MB.' })
        return
      }
      const ctrl = new AbortController()
      next.push({ key, name: file.name, state: 'uploading', ctrl })
      api
        .uploadDocument(file, ctrl.signal)
        .then((doc) => patch(key, (d) => ({ ...d, state: 'ready', doc, ctrl: undefined })))
        .catch((err) => {
          if (ctrl.signal.aborted) return
          patch(key, (d) => ({ ...d, state: 'error', error: errorText(err), ctrl: undefined }))
        })
    })
    setDrafts((all) => [...all, ...next])
  }, [])

  const remove = useCallback((key: string) => {
    const d = draftsRef.current.find((x) => x.key === key)
    if (!d) return
    d.ctrl?.abort()
    // attached but not sent: the server drops its copy of the text
    if (d.state === 'ready' && d.doc) void api.discardDocument(d.doc.id).catch(() => {})
    setDrafts((all) => all.filter((x) => x.key !== key))
  }, [])

  /** After sending: the server took the documents into the message. */
  const clear = useCallback(() => setDrafts([]), [])

  return {
    drafts,
    add,
    remove,
    clear,
    ready: drafts.filter((d) => d.state === 'ready' && d.doc).map((d) => d.doc as ChatDocument),
    uploading: drafts.some((d) => d.state === 'uploading'),
  }
}

/** The attached documents above the composer input. */
export function ComposerDocs({ drafts, onRemove }: { drafts: DocDraft[]; onRemove: (key: string) => void }) {
  if (drafts.length === 0) return null
  return (
    <ul className="composer__docs" aria-label="Angehängte Dokumente">
      {drafts.map((d) => {
        const cut = d.doc ? docCut(d.doc) : null
        return (
          <li
            key={d.key}
            className={cx('doc-chip', d.state === 'error' && 'is-error', cut && 'is-cut')}
            title={cut ? CUT_WHY : undefined}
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
                {d.state === 'uploading' ? 'Text wird gelesen …' : d.state === 'error' ? d.error : docLine(d.doc!)}
              </span>
              {/* the reason is also in the title; that one only shows on hover */}
              {cut && <span className="sr-only">. {CUT_WHY}</span>}
            </span>
            <IconButton
              label={`${d.name} entfernen`}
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
  return (
    <div className="msg-docs">
      {docs.map((d) => (
        <button
          key={d.id}
          type="button"
          className="msg-doc"
          onClick={() => onOpen(d)}
          title={d.kind === 'pdf' ? 'Seiten ansehen' : 'Text ansehen'}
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
 * when an answer's "(S. 3)" was clicked. Read-only; the original file is not stored.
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
  /** "S. 3" in an answer about several PDFs: every document that has that page. */
  choices?: ChatDocument[]
  onChoose?: (doc: ChatDocument) => void
  onClose: () => void
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const bodyRef = useRef<HTMLDivElement>(null)
  const titleId = useId()
  const [state, setState] = useState<{ key: string; full: ChatDocumentFull | null; error: string | null }>({
    key: '',
    full: null,
    error: null,
  })
  const open = !!doc && !!chatId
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
  const cut = doc ? docCut(doc) : null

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
              {doc?.name ?? 'Dokument'}
            </h2>
            {doc && <p className="dv__meta">{docMeta(doc)}</p>}
          </div>
          <IconButton label="Schließen" onClick={onClose} size="sm">
            <X width={16} height={16} aria-hidden />
          </IconButton>
        </header>
        {choices && choices.length > 1 && doc && (
          <div className="dv__choices" role="group" aria-label={`Seite ${page ?? ''} in welchem Dokument?`}>
            <span className="dv__choices-label">Seite {page} gibt es in mehreren Dokumenten:</span>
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
              ? `Seite ${page} hat Qwen nicht bekommen: Das Dokument war zu lang (${lower(cut)}).`
              : `Zu lang für eine Nachricht. Qwen hat ${pdf && cut !== 'Nur der Anfang' ? lower(cut) : 'nur den Anfang'} bekommen.`}
          </p>
        )}
        <div className="bt__body dv__body" ref={bodyRef}>
          {!full && !state.error && (
            <div className="dv__loading">
              <Spinner size={16} />
              <span>Text wird geladen …</span>
            </div>
          )}
          {state.error && state.key === key && (
            <ErrorNote onRetry={() => setReload((n) => n + 1)}>Dokument nicht geladen. {state.error}</ErrorNote>
          )}
          {full &&
            full.pages.map((p) => (
              <section
                key={p.n}
                className={cx('dv-page', pdf && page === p.n && 'is-target')}
                data-page={p.n}
                tabIndex={-1}
                aria-label={pdf ? `Seite ${p.n}` : undefined}
              >
                {pdf && <h3 className="dv-page__label">Seite {p.n}</h3>}
                <p className="dv-page__text">{p.text || <span className="dv-page__empty">Kein Text auf dieser Seite.</span>}</p>
              </section>
            ))}
        </div>
        <p className="dv__foot">Das ist der Text, den Cloudfree Studio aus der Datei gelesen hat. Die Datei selbst wird nicht gespeichert.</p>
      </div>
    </dialog>
  )
}
