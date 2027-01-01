import { Suspense, lazy, useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { ChevronLeft, ChevronRight, CircleAlert, Download, FileText, MoveHorizontal, X, ZoomIn, ZoomOut } from 'lucide-react'
import { ApiError, api, chatHtmlUrl, documentUrl, officeUrl } from '../api/client'
import { shareApi, type Slides } from '../api/share'
import { passageUrl } from '../api/sources'
import type { ChatDocument, ChatDocumentFull, KnowledgePassage, Sheets } from '../api/types'
import { findPassage, passageLines } from '../lib/passageMark'
import { downloadLink } from '../lib/chatExport'
import { textBlocks, type TextBlock } from '../lib/documentText'
import { nextZoom } from '../lib/pdfLayout'
import { readText } from '../lib/textFile'
import { errorText } from '../state/studio'
import { useLang, useT } from '../i18n'
import { docCut, docCutPages, docPages, docUnsearched } from './ChatDocuments'
import DocumentFrame from './DocumentFrame'
import { Markdown } from './Markdown'
import SheetView from './SheetView'
import SlideView from './SlideView'
import { ErrorNote, IconButton, PHONE_QUERY, Segmented, Spinner, cx, useCopyAllowed, useMediaQuery, usePresence, useToastHost } from './ui'
import './document-panel.css'

export type MadeFormat = 'docx' | 'xlsx' | 'pptx' | 'html'

/** What the panel shows. `seq` is new each time something is opened, `opener` gets the focus back. */
export type PanelView = { seq: number; opener: HTMLElement | null } & (
  | {
      type: 'document'
      doc: ChatDocument
      /** The page an answer named ("p. 3"). */
      page: number | null
      /** That page exists in several documents: all of them. */
      choices?: ChatDocument[]
      /** The document is a file of a shared folder, opened at this passage. */
      passage?: KnowledgePassage
    }
  | {
      /** A file Studio makes: the chat, or one answer of it. */
      type: 'made'
      chatId: string
      messageId: string | null
      name: string
      format: MadeFormat
    }
)

/** `page`: go there. `marked`: an answer named it. */
export interface Jump {
  page: number | null
  marked: boolean
  seq: number
}

export interface PagesProps {
  bytes: ArrayBuffer
  /** null: as wide as the panel. */
  zoom: number | null
  onZoom: (scale: number) => void
  jump: Jump
  onPage: (page: number) => void
  onPages: (count: number) => void
  onError: (err: unknown) => void
  /** Off where copying is off: no text layer, and the frame takes no input. */
  selectable: boolean
}

const PdfPages = lazy<React.FC<PagesProps & { onLost: () => void }>>(() => import('./PdfPages').catch((err: unknown) => ({
  default: function NotLoaded({ onError }) {
    useEffect(() => onError(err), [onError])
    return null
  },
})))

/** Below this width of the chat area the panel covers everything. */
const SIDE_BY_SIDE = 900
const MIN_PANEL = 360
const MIN_CHAT = 480
const WIDTH_KEY = 'studio.documentWidth'
const LEAVE_MS = 200

function savedWidth(): number | null {
  try {
    return Number(localStorage.getItem(WIDTH_KEY)) || null
  } catch {
    return null
  }
}

/** A document as it is, beside the conversation, or over everything where there is no room for both. */
export function DocumentPanel({ view, chatId, pane, focusAfter, onChoose, onClose }: {
  view: PanelView | null
  /** The chat a shown document is part of; null: attached, not sent yet. */
  chatId: string | null
  /** The chat area. It makes room for the panel (`--doc-w`, `data-doc`). */
  pane: React.RefObject<HTMLElement | null>
  /** Takes the focus when what opened the panel is gone. */
  focusAfter: React.RefObject<HTMLElement | null>
  onChoose: (doc: ChatDocument) => void
  onClose: () => void
}) {
  const t = useT()
  const open = !!view
  const { mounted, closing } = usePresence(open, LEAVE_MS)
  const last = useRef(view)
  if (view) last.current = view
  const shown = view ?? last.current
  const box = useRef<HTMLDialogElement>(null)
  const phone = useMediaQuery(PHONE_QUERY)
  const [area, setArea] = useState(0)
  const [wish, setWish] = useState(savedWidth)
  const over = phone || area < SIDE_BY_SIDE
  const most = Math.max(MIN_PANEL, area - MIN_CHAT)
  const width = Math.round(Math.min(most, Math.max(MIN_PANEL, wish ?? area / 2)))
  const titleId = useId()
  useToastHost(box, open && over)

  useLayoutEffect(() => {
    const el = pane.current
    if (!mounted || !el) return
    const measure = () => { if (el.clientWidth) setArea(el.clientWidth) }
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [mounted, pane])

  useLayoutEffect(() => {
    const el = pane.current
    if (!el || !open || over || !area) return
    el.style.setProperty('--doc-w', `${width}px`)
    el.dataset.doc = ''
    return () => {
      el.style.removeProperty('--doc-w')
      delete el.dataset.doc
    }
  }, [pane, open, over, area, width])

  // The focus goes in with every opening, and back to where it came from. When only the room changes, the panel stays
  // the same element, so the page, the zoom and the focus stay too. Beside the chat the dialog does not count as open:
  // an open one means that nothing else can be used (shortcuts, dictation).
  const seq = view?.seq
  const ready = area > 0
  const entered = useRef<number | undefined>(undefined)
  useLayoutEffect(() => {
    const el = box.current
    if (!el || !ready || seq === undefined) return
    const at = document.activeElement
    if (over && !el.open) el.showModal()
    else if (!over && el.open) el.close()
    const inside = at instanceof HTMLElement && el.contains(at)
    if (entered.current === seq && inside) at.focus({ preventScroll: true })
    else if (entered.current !== seq || over) el.focus({ preventScroll: true })
    entered.current = seq
  }, [seq, over, ready])
  useLayoutEffect(() => {
    const el = box.current
    if (!closing || !el) return
    const inside = el.contains(document.activeElement) || document.activeElement === document.body
    // no longer modal, so that the page can take the focus; it stays visible while it slides out
    if (el.open) el.close()
    if (!inside) return
    const back = last.current?.opener
    ;(back?.isConnected ? back : focusAfter.current)?.focus({ preventScroll: true })
  }, [closing, focusAfter])

  const resize = (next: number) => {
    const value = Math.round(Math.min(most, Math.max(MIN_PANEL, next)))
    setWish(value)
    try {
      localStorage.setItem(WIDTH_KEY, String(value))
    } catch {
      /* only this window remembers it then */
    }
  }

  if (!mounted || !shown || !ready) return null
  const content = (
    <Content
      key={shown.type === 'document' ? shown.doc.id : `made-${shown.seq}`}
      view={shown}
      chatId={chatId}
      titleId={titleId}
      onChoose={onChoose}
      onClose={onClose}
    />
  )
  return (
    <dialog
      ref={box}
      className={cx('dp', over && 'dp--over', closing && 'is-closing')}
      style={over ? undefined : { width }}
      aria-labelledby={titleId}
      tabIndex={-1}
      inert={closing}
      onCancel={(e) => { e.preventDefault(); onClose() }}
      onKeyDown={(e) => {
        if (e.key !== 'Escape' || e.defaultPrevented) return
        e.preventDefault()
        e.stopPropagation()
        onClose()
      }}
    >
      {!over && <div className="dp-edge" role="separator" aria-orientation="vertical" tabIndex={0} aria-label={t('chat.docs.width')}
        aria-valuemin={MIN_PANEL} aria-valuemax={most} aria-valuenow={width} aria-valuetext={t('chat.docs.widthValue', { n: String(width) })}
        onPointerDown={(e) => {
          if (e.button !== 0) return
          e.preventDefault()
          e.currentTarget.focus({ preventScroll: true })
          e.currentTarget.setPointerCapture(e.pointerId)
        }}
        onPointerMove={(e) => {
          if (e.currentTarget.hasPointerCapture(e.pointerId)) resize(box.current!.getBoundingClientRect().right - e.clientX)
        }}
        onDoubleClick={() => resize(area / 2)}
        onKeyDown={(e) => {
          const next = { ArrowLeft: width + 24, ArrowRight: width - 24, Home: MIN_PANEL, End: most }[e.key]
          if (next === undefined) return
          e.preventDefault()
          resize(next)
        }} />}
      {content}
    </dialog>
  )
}

const KINDS = { pdf: 'PDF', docx: 'Word', doc: 'Word', xlsx: 'Excel', pptx: 'PowerPoint', odt: 'LibreOffice', rtf: 'RTF', html: 'HTML', md: 'Markdown' }
/** Files that show as their text, laid out: nothing in the page draws them. */
const AS_TEXT = ['odt', 'rtf', 'doc']

function Content({ view, chatId, titleId, onChoose, onClose }: {
  view: PanelView
  chatId: string | null
  titleId: string
  onChoose: (doc: ChatDocument) => void
  onClose: () => void
}) {
  const t = useT()
  const lang = useLang()
  const mayCopy = useCopyAllowed()
  const doc = view.type === 'document' ? view.doc : null
  const [format, setFormat] = useState<MadeFormat>(view.type === 'made' ? view.format : 'docx')
  const kind = doc ? doc.kind : format
  const original = !doc || !!doc.original
  const [tab, setTab] = useState<'page' | 'text'>(original ? 'page' : 'text')
  const [reload, setReload] = useState(0)
  const [failed, setFailed] = useState<{ why: string; status?: number } | null>(null)
  const [zoom, setZoom] = useState<number | null>(null)
  const [scale, setScale] = useState<number | null>(null)
  const [page, setPage] = useState(1)
  const [pages, setPages] = useState(0)
  const [lost, setLost] = useState(false)

  // a page an answer names, or one chosen in the panel, whichever came last
  const asked = view.type === 'document' ? view.page : null
  const [jump, setJump] = useState<Jump>({ page: asked, marked: !!asked, seq: view.seq })
  const seen = useRef(view.seq)
  const seq = useRef(view.seq)
  const jumpTo = useCallback((to: number | null, marked = false) => setJump({ page: to, marked, seq: ++seq.current }), [])
  useEffect(() => {
    if (seen.current === view.seq) return
    seen.current = view.seq
    if (asked) jumpTo(asked, true)
  }, [view.seq, asked, jumpTo])

  /** Where the document is: in its chat, or still attached to the message. While it is being sent, both can be true. */
  const passage = view.type === 'document' ? view.passage : undefined
  const places: Place[] = passage ? [(part) => passageUrl(passage, part)]
    : doc ? [documentUrl(chatId, doc.id), documentUrl(null, doc.id)].map((base) => (part) => base + part) : []
  const madeUrl = view.type !== 'made' ? '' : format === 'html' ? chatHtmlUrl(view.chatId, lang) : officeUrl(view.chatId, view.messageId, format, lang)
  const file = useRef<() => Promise<ArrayBuffer | Sheets | Slides | ChatDocumentFull>>(async () => new ArrayBuffer(0))
  file.current = () => {
    if (view.type === 'made') return format === 'xlsx' ? api.sheets(officeUrl(view.chatId, view.messageId, format, lang, '/tabellen'))
      : format === 'pptx' ? shareApi.slides(officeUrl(view.chatId, view.messageId, format, lang, '/slides')) : api.fileBytes(madeUrl)
    return firstFound<ArrayBuffer | Sheets | Slides | ChatDocumentFull>(places, (at) => (kind === 'xlsx' ? api.sheets(at('/tabellen'))
      : kind === 'pptx' ? shareApi.slides(at('/slides')) : AS_TEXT.includes(kind) ? api.documentPages(at('/text')) : api.fileBytes(at('/original'))))
  }
  const [data, setData] = useState<{ kind: string; value: ArrayBuffer | Sheets | Slides | ChatDocumentFull } | null>(null)
  const fail = useCallback((why: string, status?: number) => {
    setFailed({ why, status })
    setScale(null)
    setPages(0)
  }, [])
  useEffect(() => {
    if (!original) return
    let live = true
    setFailed(null)
    setData(null)
    setScale(null)
    setPages(0)
    setLost(false)
    file.current()
      .then((value) => live && setData({ kind, value }))
      .catch((err) => live && fail(errorText(err), err instanceof ApiError ? err.status : undefined))
    return () => { live = false }
  }, [original, kind, reload, fail, lang])
  // what is there but cannot be drawn; the details are for the console
  const broken = useCallback((err: unknown) => {
    console.warn('document', err)
    fail(t('chat.docs.cannotShow'))
  }, [fail, t])

  const name = doc ? doc.name : view.type === 'made' ? view.name : ''
  const label = kind === 'txt' ? t('chat.docs.kindText') : doc && /\.od[sp]$/i.test(name) ? 'LibreOffice' : KINDS[kind]
  // where copying is off, only what the chat menu saves today can be saved
  const download = doc ? original && mayCopy && failed?.status !== 404 : mayCopy || (view.type === 'made' && !view.messageId)
  // the file is gone, or too large to show: asking again gives the same answer
  const final = !!doc && [404, 409, 413].includes(failed?.status ?? 0)
  const showPage = tab === 'page' && !failed
  const zoomable = showPage && scale !== null
  const madeFormats: MadeFormat[] = view.type === 'made' && !view.messageId ? ['docx', 'xlsx', 'pptx', 'html'] : ['docx', 'xlsx', 'pptx']
  const value = data?.kind === kind ? data.value : null

  return (
    <>
      <header className="dp-head">
        <div className="dp-head__title">
          <h2 id={titleId} className="dp-name" title={name}>{name || t('chat.docs.fallbackName')}</h2>
          <p className="dp-meta">{[label, doc && docPages(doc)].filter(Boolean).join(' · ')}</p>
        </div>
        {download && (
          <IconButton label={doc ? t('chat.docs.download') : t('chat.docs.downloadAs', { kind: label })} disabled={!doc && !!failed}
            onClick={() => downloadLink(doc ? places[0]('/original') : madeUrl)}>
            <Download width={17} height={17} strokeWidth={1.75} aria-hidden />
          </IconButton>
        )}
        <IconButton label={t('common.action.close')} onClick={onClose}>
          <X width={18} height={18} strokeWidth={1.75} aria-hidden />
        </IconButton>
      </header>
      {original && (!passage || (showPage && (pages > 0 || zoomable))) && (
        <div className="dp-bar">
          {passage ? null : doc ? (
            <Segmented name="document-view" size="sm" label={t('chat.docs.viewLabel')} value={tab}
              onChange={(next) => { setTab(next); if (kind === 'pdf' || kind === 'pptx') jumpTo(page) }}
              options={[{ value: 'page', label: t('chat.docs.document') }, { value: 'text', label: t('chat.docs.modelText') }]} />
          ) : (
            <Segmented name="document-format" size="sm" label={t('chat.docs.format')} value={format} onChange={setFormat}
              options={madeFormats.map((f) => ({ value: f, label: KINDS[f] }))} />
          )}
          {showPage && pages > 0 && <PageNav page={page} pages={pages} onGo={jumpTo} slides={kind === 'pptx'} />}
          {zoomable && (
            <div className="dp-zoom" role="group" aria-label={t('chat.docs.zoom')}>
              <StepButton label={t('chat.docs.zoomOut')} end={nextZoom(scale, -1) === scale} onStep={() => setZoom(nextZoom(scale, -1))}>
                <ZoomOut width={16} height={16} strokeWidth={1.75} aria-hidden />
              </StepButton>
              <span className="dp-zoom__value" role="status">{t('chat.docs.zoomValue', { n: String(Math.round(scale * 100)) })}</span>
              <StepButton label={t('chat.docs.zoomIn')} end={nextZoom(scale, 1) === scale} onStep={() => setZoom(nextZoom(scale, 1))}>
                <ZoomIn width={16} height={16} strokeWidth={1.75} aria-hidden />
              </StepButton>
              <IconButton size="sm" label={t('chat.docs.fitWidth')} aria-pressed={zoom === null} onClick={() => setZoom(null)}>
                <MoveHorizontal width={16} height={16} strokeWidth={1.75} aria-hidden />
              </IconButton>
            </div>
          )}
        </div>
      )}
      {view.type === 'document' && view.choices && view.choices.length > 1 && (
        <div className="dp-choices" role="group" aria-label={t('chat.docs.choicesLabel', { page: String(view.page ?? '') })}>
          <span>{t('chat.docs.choicesText', { page: String(view.page ?? '') })}</span>
          {view.choices.map((c) => (
            <button key={c.id} type="button" className={cx('chip', c.id === doc?.id && 'is-on')} aria-pressed={c.id === doc?.id} onClick={() => onChoose(c)}>
              <FileText width={14} height={14} strokeWidth={1.75} aria-hidden />
              <span>{c.name}</span>
            </button>
          ))}
        </div>
      )}
      {!original && <p className="dp-note" role="note">
        {t(passage ? 'chat.docs.fileAsText' : doc?.text_only ? 'chat.docs.wordTooLarge' : 'chat.docs.onlyText')}
      </p>}
      {showPage && AS_TEXT.includes(kind) && <p className="dp-note" role="note">{t(kind === 'odt' ? 'chat.docs.laidOutOpen' : 'chat.docs.laidOut')}</p>}
      {passage && showPage && ['docx', 'xlsx', 'html'].includes(kind) && (
        <p className="dp-note" role="note">{t('chat.docs.passageHere', { text: shortQuote(passage.text) })}</p>
      )}
      {showPage && lost && <p className="dp-note" role="note">{t(kind === 'pdf' ? 'chat.docs.hugePictures' : 'chat.docs.lostPictures')}</p>}
      {failed && final && tab === 'page' && <p className="dp-note" role="status">{failed.why} {t('chat.docs.textInstead')}</p>}
      {failed && !final && tab === 'page' && (
        <div className="dp-failed">
          <ErrorNote onRetry={() => {
            // the button goes away with the error
            document.getElementById(titleId)?.closest<HTMLElement>('.dp')?.focus({ preventScroll: true })
            setReload((n) => n + 1)
          }}>{failed.why}{doc && ` ${t('chat.docs.textInstead')}`}</ErrorNote>
        </div>
      )}
      <div className={cx('dp-body', !mayCopy && 'is-sealed')}>
        {!showPage ? doc && <ModelText places={places} doc={doc} jump={jump} passage={passage} opened={view.seq} />
          : !value ? <Loading />
          : 'sheets' in value ? <SheetView data={value} />
          : 'slides' in value ? <SlideView data={value} jump={jump} onPage={setPage} onPages={setPages} />
          : 'pages' in value ? <LaidOut text={value.pages[0]?.text ?? ''} cut={value.truncated} passage={passage} />
          : kind === 'pdf' ? (
            <Suspense fallback={<Loading />}>
              {pages === 0 && <Loading />}
              <PdfPages bytes={value} zoom={zoom} onZoom={setScale} jump={jump} onPage={setPage} onPages={setPages} onError={broken} onLost={() => setLost(true)} selectable={mayCopy} />
            </Suspense>
          ) : kind === 'docx' || kind === 'html' ? (
            <>
              {scale === null && <Loading />}
              <DocumentFrame kind={kind} bytes={value} zoom={zoom} onZoom={setScale} onError={broken} onLost={() => setLost(true)} selectable={mayCopy} />
            </>
          ) : <TextFile bytes={value} markdown={kind === 'md'} passage={passage} />}
      </div>
    </>
  )
}

/** The beginning of a passage: in this kind of file nothing leads to the place itself. */
function shortQuote(text: string): string {
  const words = text.replace(/^#+ /gm, '').replace(/\|/g, ' ').replace(/\s+/g, ' ').trim()
  return words.length > 180 ? `${words.slice(0, 180).replace(/\s+\S*$/, '')} …` : words
}

type Place = (part: string) => string

async function firstFound<T>(places: Place[], load: (at: Place) => Promise<T>): Promise<T> {
  try {
    return await load(places[0])
  } catch (err) {
    if (!places[1] || places[1]('') === places[0]('') || !(err instanceof ApiError) || err.status !== 404) throw err
    // the first answer says why, if the second place has nothing either
    return load(places[1]).catch((second) => { throw second instanceof ApiError && second.status === 404 ? err : second })
  }
}

function Loading() {
  const t = useT()
  return <div className="dp-loading"><Spinner size={16} /><span>{t('chat.docs.opening')}</span></div>
}

/** At its end it does nothing but stays focusable: `disabled` would throw the focus out of the panel. */
function StepButton({ label, end, onStep, children }: { label: string; end: boolean; onStep: () => void; children: React.ReactNode }) {
  return <IconButton size="sm" label={label} aria-disabled={end || undefined} onClick={end ? undefined : onStep}>{children}</IconButton>
}

function PageNav({ page, pages, onGo, slides }: { page: number; pages: number; onGo: (page: number) => void; slides?: boolean }) {
  const t = useT()
  const [typed, setTyped] = useState<string | null>(null)
  const commit = () => {
    const n = Number(typed)
    if (typed && Number.isInteger(n) && n > 0) onGo(Math.min(n, pages))
    setTyped(null)
  }
  return (
    <div className="dp-nav" role="group" aria-label={t(slides ? 'share.slides.nav' : 'chat.docs.pageNav')}>
      <StepButton label={t(slides ? 'share.slides.previous' : 'chat.docs.previousPage')} end={page <= 1} onStep={() => onGo(page - 1)}>
        <ChevronLeft width={16} height={16} strokeWidth={1.75} aria-hidden />
      </StepButton>
      <input className="dp-nav__page" inputMode="numeric" aria-label={t(slides ? 'share.slides.of' : 'chat.docs.pageOf', { count: pages })} value={typed ?? page}
        style={{ width: `${String(pages).length + 2}ch` }}
        onFocus={(e) => e.target.select()} onChange={(e) => setTyped(e.target.value)} onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === 'Enter') commit()
          else if (e.key === 'Escape' && typed !== null) {
            e.preventDefault()
            setTyped(null)
          }
        }} />
      <span className="dp-nav__of">/ {pages}</span>
      <StepButton label={t(slides ? 'share.slides.next' : 'chat.docs.nextPage')} end={page >= pages} onStep={() => onGo(page + 1)}>
        <ChevronRight width={16} height={16} strokeWidth={1.75} aria-hidden />
      </StepButton>
    </div>
  )
}

/** Text in a block of its own: the browser skips the blocks that are far away. */
const BLOCK_LINES = 200
/** A longer Markdown file shows as plain text: laying it out would stop the page for seconds. */
const MARKDOWN_MAX = 300_000
const LAID_OUT_MAX = 600_000

interface TextPart {
  text: string
  /** `dp-mark` stands out; `dp-spot` only says where the passage was: it is not there any more. */
  className?: 'dp-mark' | 'dp-spot'
}

/** The text of a file or a page in blocks; the one with the passage stands out. `gone`: the passage is not in it. */
function inBlocks(text: string, passage?: KnowledgePassage): { parts: TextPart[]; gone: boolean } {
  const lines = text.split(/\r\n?|\n/)
  const at = passage ? passageLines(lines, passage) : null
  const gone = !!passage && !at && !!shortQuote(passage.text)
  const old = gone && passage?.zeile ? Math.min(passage.zeile, lines.length) - 1 : -1
  const cuts = new Set([...(at ? [at[0], at[1] + 1] : []), ...(old > 0 ? [old] : []), lines.length])
  for (let i = 0; i < lines.length; i += BLOCK_LINES) cuts.add(i)
  const parts = [...cuts].sort((a, b) => a - b).slice(0, -1).map((from, i, all): TextPart => ({
    text: lines.slice(from, all[i + 1] ?? lines.length).join('\n'),
    className: at && from >= at[0] && from <= at[1] ? 'dp-mark' : from === old ? 'dp-spot' : undefined,
  }))
  return { parts, gone }
}

/** The passage an answer used is not in the file any more. */
function PassageGone({ passage }: { passage: KnowledgePassage }) {
  const t = useT()
  return (
    <p className="dp-note dp-note--cut" role="status">
      <CircleAlert width={14} height={14} strokeWidth={1.75} aria-hidden />
      <span>{t('chat.docs.passageGone', { text: shortQuote(passage.text) })}</span>
    </p>
  )
}

/** Scrolls to the passage once it is drawn, or to where it was. `gone`: nothing of it gets a mark. */
function usePassage(box: React.RefObject<HTMLElement | null>, passage: KnowledgePassage | undefined, drawn: unknown, gone: boolean) {
  useEffect(() => {
    const area = box.current
    if (!passage || !drawn || !area) return
    const marked = area.querySelector<HTMLElement>('.dp-mark, .dp-spot')
    const found = marked || gone ? [] : findPassage(area, passage)
    const el = marked ?? found[0]
    if (!el) return
    found.forEach((block) => block.classList.add('dp-mark'))
    // the blocks above only get their real height once they are near: a few steps until it stays where it is
    let again = 0
    const show = (steps: number) => {
      const before = area.scrollTop
      area.scrollTop += el.getBoundingClientRect().top - area.getBoundingClientRect().top - area.clientHeight / 4
      if (steps && (steps > 10 || Math.abs(area.scrollTop - before) > 1)) again = requestAnimationFrame(() => show(steps - 1))
    }
    show(12)
    return () => {
      cancelAnimationFrame(again)
      found.forEach((block) => block.classList.remove('dp-mark'))
    }
  }, [box, passage, drawn, gone])
}

function TextFile({ bytes, markdown, passage }: { bytes: ArrayBuffer; markdown: boolean; passage?: KnowledgePassage }) {
  const t = useT()
  const box = useRef<HTMLDivElement>(null)
  const text = useMemo(() => readText(bytes).text, [bytes])
  const laidOut = markdown && text.length <= MARKDOWN_MAX
  const { parts, gone } = useMemo(() => inBlocks(text, passage), [text, passage])
  usePassage(box, passage, text, gone)
  return (
    <>
      {gone && passage && <PassageGone passage={passage} />}
      <div className="dp-scroll dp-text" ref={box} tabIndex={0} role="group" aria-label={t('chat.docs.document')}>
        {laidOut ? <Markdown text={text} streaming={false} /> : parts.map((b, i) => <pre key={i} className={b.className}
          style={{ containIntrinsicHeight: `auto ${(b.text.split('\n').length * 1.6).toFixed(1)}em` }}>{b.text}</pre>)}
      </div>
    </>
  )
}

/** The text of a file that has no look of its own here, with its headings, lists and tables. */
function LaidOut({ text, cut, passage }: { text: string; cut: boolean; passage?: KnowledgePassage }) {
  const t = useT()
  const box = useRef<HTMLDivElement>(null)
  const blocks = useMemo(() => (text.length <= LAID_OUT_MAX ? textBlocks(text) : null), [text])
  const { parts, gone } = useMemo(() => inBlocks(text, passage), [text, passage])
  usePassage(box, passage, text, gone)
  return (
    <>
      {/* it can stand in the part that is left out here */}
      {gone && !cut && passage && <PassageGone passage={passage} />}
      <div className="dp-scroll dp-text" ref={box} tabIndex={0} role="group" aria-label={t('chat.docs.document')}>
        {blocks ? <div className="dp-laid">{blocks.map((block, i) => <Block key={i} block={block} />)}</div>
          : parts.map((b, i) => <p key={i} className={cx('dp-page__text', b.className)}>{b.text}</p>)}
        {cut && <p className="dp-laid__cut">{t('chat.docs.sheetCut')}</p>}
      </div>
    </>
  )
}

function Block({ block }: { block: TextBlock }) {
  if (block.kind === 'heading') {
    const Tag = `h${Math.min(block.level + 2, 6)}` as 'h3'
    return <Tag className={`dp-laid__h${Math.min(block.level, 3)}`}>{block.text}</Tag>
  }
  if (block.kind === 'list') return <ul>{block.items.map((item, i) => <li key={i} style={{ marginInlineStart: `${item.depth * 1.4}em` }}>{item.text}</li>)}</ul>
  if (block.kind === 'text') return <p>{block.text}</p>
  const wide = Math.max(...block.rows.map((row) => row.length))
  return (
    <div className="dp-laid__table"><table><tbody>
      {block.rows.map((row, i) => <tr key={i}>{Array.from({ length: wide }, (_, n) => <td key={n}>{row[n]}</td>)}</tr>)}
    </tbody></table></div>
  )
}

/** The text the chat model got from a document, page by page (PDF, presentation) or in one piece. */
function ModelText({ places, doc, jump, passage, opened }: { places: Place[]; doc: ChatDocument; jump: Jump; passage?: KnowledgePassage; opened: number }) {
  const t = useT()
  const box = useRef<HTMLDivElement>(null)
  const [full, setFull] = useState<ChatDocumentFull | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [reload, setReload] = useState(0)
  const where = useRef(places)
  where.current = places
  // of a long document every question can bring more
  const asked = doc.by_question ? opened : 0
  useEffect(() => {
    let live = true
    setError(null)
    firstFound(where.current, (at) => api.documentPages(at(passage ? '/text' : '')))
      .then((next) => live && setFull(next))
      .catch((err) => live && setError(errorText(err)))
    return () => { live = false }
  }, [doc.id, passage, reload, asked])

  const slides = doc.kind === 'pptx'
  const paged = slides || doc.kind === 'pdf'
  const pageName = (n: number) => (slides ? t('share.slides.slide', { n: String(n) }) : t('chat.docs.page', { n: String(n) }))
  const { page, marked } = jump
  useEffect(() => {
    const el = box.current
    if (!full || !el) return
    const target = page ? el.querySelector<HTMLElement>(`[data-page="${page}"]`) : null
    if (passage && !target) return
    el.scrollTop = target ? target.offsetTop - el.offsetTop - 8 : 0
  }, [full, jump, page, passage])
  const here = useMemo(() => (passage && full && !paged ? full.pages.map((p) => inBlocks(p.text, passage)) : null), [passage, full, paged])
  const gone = !!here && here.every((p) => p.gone)
  usePassage(box, page ? undefined : passage, full, gone)

  const missing = paged && marked && page && full && !full.pages.some((p) => p.n === page)
  const cut = docCut(doc)
  const part = docCutPages(doc)
  /** Not sent yet: here stands all that is searched. */
  const searched = !!full?.by_question && !full.read
  return (
    <>
      {full?.by_question ? (
        <p className="dp-note" role="note">
          {missing && !searched ? t(slides ? 'share.slides.notReadYet' : 'chat.docs.notReadYet', { page: String(page) })
            : t(searched ? 'chat.docs.byQuestionWhy' : 'chat.docs.readSoFar')}
          {docUnsearched(full) && ` (${docUnsearched(full)})`}
        </p>
      ) : (cut || missing) && (
        <p className="dp-note dp-note--cut" role="note">
          <CircleAlert width={14} height={14} strokeWidth={1.75} aria-hidden />
          <span>
            {missing
              ? part ? t(slides ? 'share.slides.missing' : 'chat.docs.missingPagePages', { page: String(page), ...part }) : t('chat.docs.missingPageStart', { page: String(page) })
              : part ? t(slides ? 'share.slides.cutWhy' : 'chat.docs.cutPages', part) : t('chat.docs.cutStart')}
          </span>
        </p>
      )}
      {gone && passage && !full?.truncated && <PassageGone passage={passage} />}
      <div className="dp-scroll dp-text" ref={box} tabIndex={0} role="group" aria-label={t(passage ? 'chat.docs.document' : 'chat.docs.modelText')}>
        {!full && !error && <Loading />}
        {error && <ErrorNote onRetry={() => setReload((n) => n + 1)}>{t('chat.docs.loadFailed', { error })}</ErrorNote>}
        {full?.pages.map((p, i) => (
          <section key={p.n} className={cx('dp-page', paged && marked && page === p.n && 'is-target')} data-page={p.n}
            aria-label={paged ? pageName(p.n) : undefined}>
            {paged && <h3 className="dp-page__label">{pageName(p.n)}</h3>}
            <p className="dp-page__text">{here ? here[i].parts.map((b, k) => <span key={k} className={cx('dp-page__part', b.className)}>{b.text}</span>) : p.text || <span className="dp-page__empty">{t(slides ? 'share.slides.empty' : 'chat.docs.emptyPage')}</span>}</p>
          </section>
        ))}
      </div>
      {!passage && <p className="dp-foot">{t(searched ? 'chat.docs.searchFoot' : 'chat.docs.foot')}</p>}
    </>
  )
}
