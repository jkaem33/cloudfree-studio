import { useCallback, useLayoutEffect, useRef, useState } from 'react'
import { CircleAlert, FileText, X } from 'lucide-react'
import { ApiError, api } from '../api/client'
import { modelsApi } from '../api/models'
import { sourcesApi, type SourceFile } from '../api/sources'
import type { ChatDocument, DocumentPart, ScanOffer } from '../api/types'
import { RECOGNITION_EVENT, errorText } from '../state/studio'
import { PAGE_TOKENS } from '../lib/amount'
import { keptFiles, useKeepFiles } from '../lib/attachments'
import { SAVE_AS_FILES } from '../lib/readFiles'
import { formatBytes, formatPercent, isBusy, jobErrorText } from '../lib/models'
import { t as translate, useT } from '../i18n'
import { IconButton, Spinner, cx } from './ui'

/** Files read as plain text: the same as TEXT_EXTENSIONS and CHAT_TEXT_EXTENSIONS in documents.py (a test compares them). */
const TEXT_FILES = 'txt text md markdown csv tsv json log xml yaml yml ini toml html htm css srt vtt py js ts tsx jsx java c h cpp cs go rs rb php swift kt sql sh ps1 bat r'
/** The last ones cannot be read, but the server says what helps: "Save it as .xlsx". */
const DOC_FILES = ['pdf', 'docx', 'doc', 'odt', 'rtf', 'xlsx', 'ods', 'pptx', 'odp', ...TEXT_FILES.split(' '), ...SAVE_AS_FILES.split(' ')]
/** What the file picker offers; the server checks the content again. */
export const DOC_ACCEPT = [...DOC_FILES.map((ext) => `.${ext}`), 'application/pdf', 'text/plain', 'text/markdown'].join(',')
export const DOC_MAX_BYTES = 25 * 1024 * 1024
export const DOC_MAX_COUNT = 5
const DOC_EXT = new RegExp(`\\.(${DOC_FILES.join('|')})$`, 'i')

/** "12 pages" for a PDF, "12 slides" for a presentation. */
export function docPages(d: ChatDocument): string | null {
  if (d.kind === 'pptx' && d.pages_total) return translate('share.slides.count', { count: d.pages_total })
  return d.kind === 'pdf' && d.pages_total ? translate('chat.docs.pages', { count: d.pages_total }) : null
}

/** As in documents.py. */
const CHARS_PER_TOKEN = 3.2

/** "about 4 pages of text": how much the chat model gets to read. */
function docLength(d: ChatDocument): string {
  const tokens = d.by_question ? d.chars_total / CHARS_PER_TOKEN : d.tokens
  return tokens < PAGE_TOKENS * 0.7 ? translate('chat.docs.short') : translate('chat.docs.length', { count: Math.round(tokens / PAGE_TOKENS) })
}

/** "12 pages", or for a file without pages how long its text is. */
export function docMeta(d: ChatDocument): string {
  return docPages(d) ?? docLength(d)
}

const RANGES = 5

/** "1–3, 45, 78" */
export function pageRanges(pages: number[]): string {
  const ranges: [number, number][] = []
  for (const n of pages) {
    const last = ranges.at(-1)
    if (last && n === last[1] + 1) last[1] = n
    else ranges.push([n, n])
  }
  return ranges.slice(0, RANGES).map(([from, to]) => (from === to ? from : `${from}–${to}`)).join(', ') + (ranges.length > RANGES ? ' …' : '')
}

/** Of a document that is too long for one question: what it gives a question, or gave the one it was sent with. */
function docChoice(d: ChatDocument): string {
  if (!d.read) return translate('chat.docs.byQuestion')
  if (d.kind !== 'pdf' && d.kind !== 'pptx') return translate('chat.docs.readParts')
  const shown = d.page_count ?? 0, total = d.pages_total ?? 0
  if (shown > 2 * d.read.length) return shown < total
    ? translate(d.kind === 'pptx' ? 'share.slides.readSomeBeginnings' : 'chat.docs.readSomeBeginnings', { shown, total })
    : translate('chat.docs.readBeginnings')
  return translate(d.kind === 'pptx' ? 'share.slides.read' : 'chat.docs.read', { pages: pageRanges(d.read) })
}

/** What nothing is found in, because it is behind the part Studio reads. */
export function docUnsearched(d: ChatDocument): string | null {
  if (d.searched === undefined) return null
  if (!d.searched) return translate('chat.docs.searchedStart')
  return translate(d.kind === 'pptx' ? 'share.slides.searched' : 'chat.docs.searchedPages', { shown: String(d.searched) })
}

/** Which pages of a cut PDF, or slides, the chat model got: 1..shown of total. null: not cut, or cut somewhere in the text. */
export function docCutPages(d: ChatDocument): { shown: string; total: string } | null {
  if (!d.truncated || (d.kind !== 'pdf' && d.kind !== 'pptx') || !d.page_count || !d.pages_total || (d.page_count === 1 && d.pages_total === 1)) return null
  return { shown: String(d.page_count), total: String(d.pages_total) }
}

/** Amber, short: only part of the document goes to Qwen ("Only p. 1–19 of 40"). */
export function docCut(d: ChatDocument): string | null {
  if (d.by_question) return docUnsearched(d)
  if (!d.truncated) return null
  const part = docCutPages(d)
  return part ? translate(d.kind === 'pptx' ? 'share.slides.only' : 'chat.docs.onlyPages', part) : translate('chat.docs.onlyStart')
}

/** Chip and card line: the cut (amber), else the length, and of a long document what goes along. */
function docLine(d: ChatDocument): string {
  if (d.by_question) return [docMeta(d), docChoice(d), docUnsearched(d)].filter(Boolean).join(' · ')
  const cut = docCut(d)
  if (!cut) return docMeta(d)
  return docCutPages(d) ? cut : `${cut} · ${docLength(d)}`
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
  /** A PDF without text that can be read after a click, and how, so that nobody has to choose it again. */
  scan?: ScanOffer & { read: (id: string, signal: AbortSignal) => Promise<ChatDocument> }
  /** While that is done: whether the download waits for another one, how far it is (0 to 1), then the page, if the server says it. */
  step?: { queued?: boolean; loaded?: number; page?: number }
  /** The text was recognized here. */
  recognized?: boolean
}

let draftSeq = 0

/** Downloads the text recognition. If the person stops, a download that began here goes away again. */
export async function loadModel(id: string, signal: AbortSignal, tell: (step: DocDraft['step']) => void) {
  const { queued } = await modelsApi.download(id)
  try {
    for (;;) {
      signal.throwIfAborted()
      const model = await modelsApi.get(id)
      if (model.state === 'installed') return
      if (!isBusy(model)) throw new Error(jobErrorText(model.job?.error) ?? translate('chat.docs.recognitionStopped'))
      tell(model.state === 'queued' ? { queued: true } : { loaded: model.job?.progress ?? 0 })
      await new Promise((done) => setTimeout(done, 500))
    }
  } catch (err) {
    if (signal.aborted && queued.length) void modelsApi.cancel(id).catch(() => {})
    throw err
  }
}

/** Documents attached in the composer of `chat`: uploaded (text extracted) right away, sent with the message. */
export function useDocumentDrafts(chat: string) {
  const [drafts, setDrafts] = useState<DocDraft[]>(() =>
    keptFiles<ChatDocument>('documents').map(({ chat, value }) => ({ key: `d${++draftSeq}`, chat, name: value.name, state: 'ready', doc: value })))
  useKeepFiles('documents', drafts.flatMap((d) => (d.doc && !d.sending ? [{ chat: d.chat, value: d.doc }] : [])))
  const draftsRef = useRef(drafts)
  draftsRef.current = drafts

  const patch = (key: string, fn: (d: DocDraft) => DocDraft) => setDrafts((all) => all.map((d) => (d.key === key ? fn(d) : d)))
  const roomFor = (chat: string) => DOC_MAX_COUNT - draftsRef.current.filter((d) => d.chat === chat && (d.state !== 'error' || d.scan) && !d.sending).length
  /** Shows what became of a file on its chip. `read`: how the text of a scan is recognized, should it be one. */
  const settle = useCallback((key: string, ctrl: AbortController, loading: Promise<ChatDocument>, read: NonNullable<DocDraft['scan']>['read']) => {
    loading
      .then((doc) => patch(key, (d) => ({ ...d, state: 'ready', doc, ctrl: undefined })))
      .catch((err) => {
        if (ctrl.signal.aborted) return
        const offer = err instanceof ApiError && err.code === 'scan' ? (err.data?.scan as ScanOffer | null) : null
        patch(key, (d) => ({ ...d, state: 'error', error: errorText(err), ctrl: undefined, scan: offer ? { ...offer, read } : undefined }))
      })
  }, [])

  /** A file of a shared folder (AtMenu.tsx): the server reads it there. */
  const addFromFolder = useCallback((file: SourceFile) => {
    const key = `d${++draftSeq}`
    if (roomFor(chat) < 1) {
      setDrafts((all) => [...all, { key, chat, name: file.name, state: 'error', error: translate('chat.docs.tooMany', { count: DOC_MAX_COUNT }) }])
      return
    }
    const ctrl = new AbortController()
    setDrafts((all) => [...all, { key, chat, name: file.name, state: 'uploading', ctrl }])
    settle(key, ctrl, sourcesApi.readFile(file, ctrl.signal), (id, signal) => sourcesApi.readScan(file, id, signal))
  }, [chat, settle])

  const add = useCallback((files: Iterable<File>) => {
    const list = [...files]
    const room = roomFor(chat)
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
      settle(key, ctrl, api.uploadDocument(file, ctrl.signal), (id, signal) => api.readScan(file, id, signal))
    })
    setDrafts((all) => [...all, ...next])
  }, [chat, settle])

  /** Recognizes the text of a scan that is already here, or stops that again. */
  const readScan = useCallback(async (key: string) => {
    const draft = draftsRef.current.find((d) => d.key === key)
    if (!draft?.scan) return
    if (draft.ctrl) return draft.ctrl.abort()
    const { read, model } = draft.scan
    const ctrl = new AbortController()
    const id = crypto.randomUUID() // two files, also in two windows, can have the same name
    const tell = (step: DocDraft['step']) => patch(key, (d) => (d.ctrl === ctrl ? { ...d, step } : d))
    const onPage = (e: Event) => {
      const at = (e as CustomEvent<{ id: string; page: number }>).detail
      if (at.id === id) tell({ page: at.page })
    }
    patch(key, (d) => ({ ...d, state: 'uploading', ctrl, step: model ? { loaded: 0 } : {} }))
    try {
      if (model) {
        await loadModel(model.id, ctrl.signal, tell)
        patch(key, (d) => ({ ...d, step: {}, scan: d.scan && { ...d.scan, model: null } }))
      }
      window.addEventListener(RECOGNITION_EVENT, onPage)
      const doc = await read(id, ctrl.signal)
      patch(key, (d) => ({ key, chat: d.chat, name: d.name, state: 'ready', doc, recognized: true }))
    } catch (err) {
      // stopped: as before. Refused (422): trying again would give the same answer
      const refused = !ctrl.signal.aborted && err instanceof ApiError && err.status === 422
      patch(key, (d) => ({ ...d, state: 'error', ctrl: undefined, step: undefined,
        error: ctrl.signal.aborted ? d.error : errorText(err), scan: refused ? undefined : d.scan }))
    } finally {
      window.removeEventListener(RECOGNITION_EVENT, onPage)
    }
  }, [])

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
    addFromFolder,
    readScan,
    remove,
    take,
    move,
    ready: shown.filter((d) => d.state === 'ready' && d.doc).map((d) => d.doc as ChatDocument),
    uploading: shown.some((d) => d.state === 'uploading'),
  }
}

/** What a screen reader hears about a scan: only the phases, not every percent or page. */
function scanPhase(d: DocDraft): string {
  if (d.recognized) return translate('chat.docs.recognized')
  if (!d.scan || !d.step) return ''
  if (d.step.queued) return translate('chat.docs.recognitionQueued')
  return d.step.loaded !== undefined
    ? translate('chat.docs.recognitionLoading')
    : translate('chat.docs.recognizing', { count: d.scan.pages })
}

/** What a chip says while its file is read. */
function readingLine(d: DocDraft): string {
  const { loaded, page } = d.step ?? {}
  if (loaded !== undefined) return translate('chat.docs.loadingRecognition', { percent: formatPercent(loaded) })
  if (page && d.scan) return translate('chat.docs.recognizingPage', { page, pages: d.scan.pages })
  return scanPhase(d) || translate('chat.docs.reading')
}

/** Starts reading a scan, then stops it: one button, so the focus stays on it. `onGone`: it disappeared with the focus. */
function ScanButton({ draft, onClick, onGone }: { draft: DocDraft & { scan: ScanOffer }; onClick: () => void; onGone: () => void }) {
  const t = useT()
  const button = useRef<HTMLButtonElement>(null)
  const gone = useRef(onGone)
  gone.current = onGone
  useLayoutEffect(() => {
    const el = button.current
    return () => { if (el && el === document.activeElement) gone.current() }
  }, [])
  const { model } = draft.scan
  return (
    <button ref={button} type="button" className="btn btn--secondary btn--sm doc-chip__scan" aria-describedby={`doc-${draft.key}`} onClick={onClick}>
      {draft.state === 'uploading' ? t('chat.docs.stopScan')
        : model ? t('chat.docs.loadAndReadScan', { size: formatBytes(model.size_bytes) }) : t('chat.docs.readScan')}
    </button>
  )
}

/** The attached documents above the composer input. */
export function ComposerDocs({ drafts, onOpen, onReadScan, onRemove, onFocusLost }: {
  drafts: DocDraft[]
  onOpen: (doc: ChatDocument) => void
  onReadScan: (key: string) => void
  onRemove: (key: string) => void
  onFocusLost: () => void
}) {
  const t = useT()
  if (drafts.length === 0) return null
  const cutWhy = t('chat.docs.cutWhy')
  return (
    <ul className="composer__docs" aria-label={t('chat.docs.attached')}>
      {drafts.map((d) => {
        const cut = d.doc ? docCut(d.doc) : null
        const why = d.doc?.by_question ? t('chat.docs.byQuestionWhy') : cut && cutWhy
        const ready = d.state === 'ready' ? d.doc : undefined
        const Body = ready ? 'button' : 'div'
        const phase = scanPhase(d)
        return (
          <li
            key={d.key}
            className={cx('doc-chip', d.state === 'error' && 'is-error', cut && 'is-cut', d.scan && 'is-scan')}
            title={why || undefined}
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
                <span className="doc-chip__name" id={`doc-${d.key}`} title={d.name}>
                  {d.name}
                </span>
                <span className="doc-chip__meta" role={d.state === 'error' ? 'alert' : undefined}>
                  {d.state === 'uploading' ? readingLine(d) : d.state === 'error' ? d.error : docLine(d.doc!)}
                </span>
                {/* the reason is also in the title; that one only shows on hover */}
                {why && <span className="sr-only">. {why}</span>}
                {d.scan && <ScanButton draft={{ ...d, scan: d.scan }} onClick={() => onReadScan(d.key)} onGone={onFocusLost} />}
              </span>
            </Body>
            {(d.scan || d.recognized) && <span className="sr-only" role="status">{phase && `${d.name}: ${phase}`}</span>}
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

/**
 * Documents of an own message: cards above the bubble; a click opens the panel. `parts`: what the question got of
 * long documents from earlier in the chat; a click opens the first of those pages.
 */
export function MessageDocs({ docs = [], parts = [], onOpen }: {
  docs?: ChatDocument[]
  parts?: DocumentPart[]
  onOpen: (doc: ChatDocument, page: number | null) => void
}) {
  const t = useT()
  const card = (key: string, name: string, line: string, cut: boolean, open: () => void) => (
    <button key={key} type="button" className="msg-doc" onClick={open} title={t('chat.docs.open')}>
      <span className="msg-doc__icon" aria-hidden>
        <FileText width={16} height={16} strokeWidth={1.75} />
      </span>
      <span className="msg-doc__text">
        <span className="msg-doc__name">{name}</span>
        <span className={cx('msg-doc__meta', cut && 'is-cut')}>{line}</span>
      </span>
    </button>
  )
  return (
    <div className="msg-docs">
      {docs.map((d) => card(d.id, d.name, docLine(d), !!docCut(d), () => onOpen(d, null)))}
      {parts.map((p) => {
        const paged = (p.kind === 'pdf' || p.kind === 'pptx') && !!p.read?.length
        const line = paged ? t(p.kind === 'pptx' ? 'share.slides.readMore' : 'chat.docs.readMore', { pages: pageRanges(p.read!) }) : t('chat.docs.readMoreParts')
        const doc: ChatDocument = { size: 0, chars: 0, chars_total: 0, tokens: 0, truncated: true, by_question: true, page_count: null, ...p }
        return card(`part-${p.id}`, p.name, line, false, () => onOpen(doc, paged ? p.read![0] : null))
      })}
    </div>
  )
}
