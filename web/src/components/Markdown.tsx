import { Component, memo, useEffect, useId, useMemo, useRef, useState, type ReactNode } from 'react'
import ReactMarkdown, { type Components, type Options } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import type { ThemedToken } from 'shiki/core'
import { ChartNoAxesColumn, Check, ChevronDown, Code, Copy, Eye, FileText, ImagePlus, Play, Table2 } from 'lucide-react'
import { HtmlRun } from './HtmlRun'
import { Spinner, copyText, cx, useAnnounce, useCopyAllowed } from './ui'
import { t as translate, useLang, useT } from '../i18n'
import { remarkLimits, remarkLineBreaks, splitMarkdownBlocks, tooMuchMarkdown } from '../lib/markdownBlocks'
import { ChoiceBlock, ChoiceWait } from './ChoiceBlock'
import { ChartTable, DRAWN_LANGS, DrawingView, readDrawing } from './Diagram'
import { parseChoice, settleChoice } from '../lib/choice'
import { remarkPlainStars, remarkWrittenNumbers } from '../lib/writtenAs'
import { cachedHighlight, highlight } from '../lib/highlight'
import { isImagePrompt } from '../lib/imagePrompt'
import { mightHaveMath, normalizeMath, withoutOpenFormula } from '../lib/math'
import { pageFromHref, remarkPageLinks } from '../lib/pageLinks'
import { remarkSourceLinks, sourceFromHref } from '../lib/knowledgeLinks'

type Plugins = NonNullable<Options['remarkPlugins']>

/** Code blocks longer than this fold to COLLAPSED_LINES once the answer is done. */
const COLLAPSE_AT = 30
const COLLAPSED_LINES = 16
const PREVIEW_LANGS = new Set(['html', 'htm', 'xhtml', 'svg'])

function textOf(node: ReactNode): string {
  if (node == null || typeof node === 'boolean') return ''
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (Array.isArray(node)) return node.map(textOf).join('')
  if (typeof node === 'object' && 'props' in node) {
    return textOf((node as { props: { children?: ReactNode } }).props.children)
  }
  return ''
}

/** Coloured lines once Shiki and the grammar are loaded; null until then (plain text shows). */
function useHighlight(code: string, lang: string | undefined, enabled: boolean): ThemedToken[][] | null {
  const [state, setState] = useState<{ key: string; lines: ThemedToken[][] | null }>(() => ({
    key: `${lang}\u0000${code}`,
    lines: enabled ? cachedHighlight(code, lang) : null,
  }))
  const key = `${lang}\u0000${code}`
  useEffect(() => {
    if (!enabled) return
    let live = true
    void highlight(code, lang).then((lines) => {
      if (live) setState({ key, lines })
    })
    return () => {
      live = false
    }
  }, [code, lang, enabled, key])
  return enabled && state.key === key ? state.lines : null
}

/** From the number of a footnote to its text, and back. */
function goToNote(href: string) {
  const target = document.getElementById(decodeURIComponent(href.slice(1)))
  target?.scrollIntoView({ block: 'center' })
  ;(target?.localName === 'a' ? target : target?.querySelector<HTMLElement>('a[href^="#"]'))?.focus({ preventScroll: true })
}

/** Links of an answer: only full web and mail addresses, and marks inside the answer (footnotes). */
export const isOutsideLink = (href?: string) => /^(https?:\/\/|mailto:|#)/i.test(href ?? '')

/**
 * HTML from an answer, shown in a fully sealed frame: `sandbox` without any allowance (no
 * scripts, forms, popups, same-origin access), plus a CSP inside the document that forbids
 * every network request. Inline styles and data: images still render.
 *
 * The CSP does not cover connection hints: WebKit opened a connection for `<link rel="preconnect">`,
 * and a host name can carry text out. So elements that load, refer or open a frame by themselves
 * become unknown elements, and links are not looked up before a click.
 */
export function previewDocument(code: string): string {
  const inert = code.replace(/<(?=\/?(?:link|meta|base|i?frame|frameset|object|embed|portal|fencedframe)(?![a-z0-9-]))(\/?)/gi, '<$1x-')
  const csp =
    "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; media-src data:; form-action 'none'; base-uri 'none'"
  return `<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="${csp}"><meta name="referrer" content="no-referrer"><meta http-equiv="x-dns-prefetch-control" content="off"><style>html{font-family:-apple-system,system-ui,sans-serif;font-size:14px}body{margin:12px}</style>${inert}`
}

/**
 * Where copying is off, the frame is inert: the page's own script against copying does not run in there, and a
 * style of the answer could make its text selectable again. An inert frame cannot scroll, so the box around it does.
 */
export function HtmlPreview({ code }: { code: string }) {
  const t = useT()
  const mayCopy = useCopyAllowed()
  const srcDoc = useMemo(() => previewDocument(code), [code])
  const frame = (
    <iframe
      className="md-code__frame"
      title={t('chat.md.previewFrame')}
      sandbox=""
      srcDoc={srcDoc}
      referrerPolicy="no-referrer"
      loading="lazy"
      inert={!mayCopy}
    />
  )
  return (
    <div className="md-code__preview">
      {mayCopy ? (
        frame
      ) : (
        <div className="md-code__still" role="group" aria-label={t('chat.md.previewFrame')} tabIndex={0}>
          {frame}
        </div>
      )}
      <p className="md-code__seal">{t('chat.md.sealed')}</p>
    </div>
  )
}

function CodeBlock({
  children,
  onUsePrompt,
  live,
}: {
  children?: ReactNode
  onUsePrompt?: (text: string) => void
  /** The answer is still streaming: no colours, no folding, no preview yet. */
  live: boolean
}) {
  const t = useT()
  const [copied, setCopied] = useState(false)
  const mayCopy = useCopyAllowed()
  const announce = useAnnounce()
  const [open, setOpen] = useState(false)
  const [preview, setPreview] = useState(false)
  const [running, setRunning] = useState(false)
  const bodyId = useId()
  const child = Array.isArray(children) ? children[0] : children
  const className =
    child && typeof child === 'object' && 'props' in child ? ((child as { props: { className?: string } }).props.className ?? '') : ''
  const lang = /language-([\w+#-]+)/.exec(className)?.[1]
  const code = textOf(children).replace(/\n$/, '')
  // charts and diagrams: the picture once the block is complete; what cannot be drawn stays code
  const drawn = !!lang && DRAWN_LANGS.has(lang.toLowerCase())
  const drawing = useMemo(() => (live || !drawn ? null : readDrawing(lang.toLowerCase(), code)), [live, drawn, lang, code])
  const [view, setView] = useState<'picture' | 'table' | 'code'>('picture')
  // a question with buttons; one that is not complete or not readable stays code
  const asks = lang?.toLowerCase() === 'choice'
  const choice = useMemo(() => (asks ? parseChoice(code) : null), [asks, code])
  // a fence without a language is how models hand over prose, such as a letter or an image prompt: wrap it
  const prose = !lang || lang === 'text' || lang === 'plaintext' || lang === 'prompt'
  const lines = useHighlight(code, lang, !live && !prose)
  const lineCount = code ? code.split('\n').length : 0
  const foldable = !live && lineCount > COLLAPSE_AT
  const folded = foldable && !open
  const scroll = useSideScroll<HTMLPreElement>(t('chat.md.code'), `${preview} ${!!lines}`)
  const canPreview =
    !live && !!lang && (PREVIEW_LANGS.has(lang.toLowerCase()) || (lang.toLowerCase() === 'xml' && /<svg[\s>]/i.test(code)))
  // with its scripts only after a click, and not in Enterprise (where copying is off too)
  const canRun = canPreview && mayCopy && /^x?html?$/i.test(lang ?? '')
  // another block came in its place: a page after that needs a click of its own
  if (running && !canRun) setRunning(false)

  if (choice) return <ChoiceBlock choice={choice} />
  if (asks && live) return <ChoiceWait />
  // stopped in the middle of it: half a question helps nobody
  if (asks && !code.trimEnd().endsWith('}')) return null
  if (drawn && (drawing || live) && view !== 'code') {
    const chart = drawing?.kind === 'chart' ? drawing.chart : null
    return (
      <div className="md-code">
        <div className="md-code__bar">
          <span className="md-code__lang">{t(lang === 'chart' || chart ? 'chatTools.diagram.chart' : 'chatTools.diagram.diagram')}</span>
          {drawing && (
            <span className="md-code__actions">
              {chart && (
                <button type="button" className="md-code__btn" aria-pressed={view === 'table'} onClick={() => setView(view === 'table' ? 'picture' : 'table')}>
                  <Table2 width={14} height={14} strokeWidth={1.75} aria-hidden />
                  {t('chatTools.diagram.table')}
                </button>
              )}
              <button type="button" className="md-code__btn" onClick={() => setView('code')}>
                <Code width={14} height={14} strokeWidth={1.75} aria-hidden />
                {t('chatTools.diagram.code')}
              </button>
            </span>
          )}
        </div>
        {drawing ? (
          <DrawingFrame key={view} label={t(chart ? 'chatTools.diagram.chart' : 'chatTools.diagram.diagram')}>
            {chart && view === 'table' ? <ChartTable chart={chart} /> : <DrawingView drawing={drawing} />}
          </DrawingFrame>
        ) : (
          <p className="md-draw md-draw--wait">
            <Spinner size={14} /> {t('chatTools.diagram.wait')}
          </p>
        )}
      </div>
    )
  }

  return (
    <div
      className={cx('md-code', prose && 'md-code--text', folded && !preview && !running && 'is-folded')}
      style={folded ? ({ '--fold-lines': COLLAPSED_LINES } as React.CSSProperties) : undefined}
    >
      <div className="md-code__bar">
        <span className="md-code__lang">{prose ? t('chat.md.text') : lang}</span>
        <span className="md-code__actions">
          {onUsePrompt && (lang === 'prompt' || (prose && !live && isImagePrompt(code))) && (
            <button type="button" className="md-code__btn md-code__btn--accent" onClick={() => onUsePrompt(code)}>
              <ImagePlus width={14} height={14} strokeWidth={1.75} aria-hidden />
              {t('chat.helper.useInImage')}
            </button>
          )}
          {drawing && (
            <button type="button" className="md-code__btn" onClick={() => setView('picture')}>
              <ChartNoAxesColumn width={14} height={14} strokeWidth={1.75} aria-hidden />
              {t('chatTools.diagram.picture')}
            </button>
          )}
          {canPreview && (
            <button
              type="button"
              className="md-code__btn"
              aria-pressed={preview}
              title={preview ? t('chat.md.previewOnTitle') : t('chat.md.previewOffTitle')}
              onClick={() => { setPreview((p) => !p); setRunning(false) }}
            >
              <Eye width={14} height={14} strokeWidth={1.75} aria-hidden />
              {t('chat.md.preview')}
            </button>
          )}
          {canRun && (
            <button type="button" className="md-code__btn" aria-pressed={running} title={t('agent.run.startTitle')} onClick={() => setRunning((r) => !r)}>
              <Play width={14} height={14} strokeWidth={1.75} aria-hidden />
              {t('agent.run.start')}
            </button>
          )}
          {mayCopy && (
            <button
              type="button"
              className="md-code__btn"
              aria-label={t('chat.md.copyCode')}
              onClick={async () => {
                if (await copyText(code)) {
                  announce(t('chat.md.codeCopied'))
                  setCopied(true)
                  window.setTimeout(() => setCopied(false), 1600)
                }
              }}
            >
              {copied ? <Check width={14} height={14} aria-hidden /> : <Copy width={14} height={14} strokeWidth={1.75} aria-hidden />}
              {copied ? t('common.state.copied') : t('common.action.copy')}
            </button>
          )}
        </span>
      </div>
      {running && canRun ? (
        <HtmlRun code={code} onStop={() => setRunning(false)} />
      ) : preview && canPreview ? (
        <HtmlPreview code={code} />
      ) : (
        <>
          <pre {...scroll} id={foldable ? bodyId : undefined}>
            {lines ? (
              <code className={cx(className, 'md-code__hl')}>
                {lines.map((line, i) => (
                  <span key={i} className="md-line">
                    {line.map((t, j) => (
                      <span
                        key={j}
                        style={{ color: t.color }}
                        className={cx(!!((t.fontStyle ?? 0) & 1) && 'tok-i', !!((t.fontStyle ?? 0) & 2) && 'tok-b')}
                      >
                        {t.content}
                      </span>
                    ))}
                    {i < lines.length - 1 ? '\n' : null}
                  </span>
                ))}
              </code>
            ) : (
              children
            )}
          </pre>
          {foldable && (
            <button
              type="button"
              className="md-code__more"
              aria-expanded={open}
              aria-controls={bodyId}
              onClick={() => setOpen((o) => !o)}
            >
              <ChevronDown width={14} height={14} strokeWidth={1.75} aria-hidden className="md-code__chev" />
              {open ? t('chat.md.collapse') : t('chat.md.showAll', { count: lineCount })}
            </button>
          )}
        </>
      )}
    </div>
  )
}

/** Something wider than the answer scrolls sideways: then it takes keyboard focus (Safari does not
 *  focus scrollers by itself), arrows scroll it, and the screen reader hears its name.
 *  `content` changes when the element or its first child is a new one. */
function useSideScroll<T extends HTMLElement>(label: string, content = '') {
  const ref = useRef<T>(null)
  const [wide, setWide] = useState(false)
  useEffect(() => {
    const el = ref.current
    if (!el) return
    const ro = new ResizeObserver(() => setWide(el.scrollWidth > el.clientWidth + 1))
    ro.observe(el)
    // the content grows while the answer streams in, the wrapper keeps its width
    if (el.firstElementChild) ro.observe(el.firstElementChild)
    return () => ro.disconnect()
  }, [content])
  return {
    ref,
    ...(wide ? { tabIndex: 0, role: 'group', 'aria-label': label } : {}),
    onKeyDown(e: React.KeyboardEvent<T>) {
      if (!wide || e.target !== e.currentTarget || (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight')) return
      e.preventDefault()
      e.currentTarget.scrollBy({ left: e.key === 'ArrowRight' ? 60 : -60 })
    },
  }
}

function DrawingFrame({ children, label }: { children: ReactNode; label: string }) {
  const scroll = useSideScroll<HTMLDivElement>(label)
  return <div {...scroll} className="md-draw">{children}</div>
}

function TableWrap({ children }: { children: ReactNode }) {
  const t = useT()
  const scroll = useSideScroll<HTMLDivElement>(t('chat.md.table'))
  return (
    <div {...scroll} className={cx('md-table', 'role' in scroll && 'is-wide')}>
      <table>{children}</table>
    </div>
  )
}

function makeComponents(opts: {
  onUsePrompt?: (text: string) => void
  onPage?: (page: number) => void
  pageLabel?: (page: number) => string
  onSource?: (n: number) => void
  sourceLabel?: (n: number) => string
  live: boolean
}): Components {
  const { onUsePrompt, onPage, pageLabel, onSource, sourceLabel, live } = opts
  return {
    pre: ({ children }) => (
      <CodeBlock onUsePrompt={onUsePrompt} live={live}>
        {children}
      </CodeBlock>
    ),
    a: ({ href, id, children, 'aria-label': label }) => {
      const source = sourceFromHref(href)
      if (source != null) {
        if (!onSource) return <>[{children}]</>
        const name = sourceLabel?.(source) ?? translate('chat.answer.showSourceBare', { n: String(source) })
        return (
          <button type="button" className="md-source" onClick={() => onSource(source)} title={name} aria-label={name}>
            {children}
          </button>
        )
      }
      const page = pageFromHref(href)
      if (page != null) {
        if (!onPage) return <>{children}</>
        return (
          <button
            type="button"
            className="md-page"
            onClick={() => onPage(page)}
            title={pageLabel?.(page) ?? translate('chat.answer.showPage', { page: String(page) })}
            aria-label={pageLabel?.(page) ?? translate('chat.answer.showPage', { page: String(page) })}
          >
            <FileText width={12} height={12} strokeWidth={2} aria-hidden />
            {children}
          </button>
        )
      }
      // a relative link would lead to a path of Studio itself, such as an export
      if (!isOutsideLink(href)) return <>{children}</>
      if (href?.startsWith('#')) {
        return (
          <a href={href} id={id} aria-label={label} title={label} onClick={(e) => { e.preventDefault(); goToNote(href) }}>
            {children}
          </a>
        )
      }
      return (
        <a href={href} target="_blank" rel="noopener noreferrer">
          {children}
        </a>
      )
    },
    table: ({ children }) => <TableWrap>{children}</TableWrap>,
    // the chat title is the page's h1 and each message an h2 ("You", "Qwen3.6"): headings in an
    // answer start one level below, same look as before
    h1: ({ children }) => <h3 className="md-h1">{children}</h3>,
    h2: ({ children }) => <h4 className="md-h2">{children}</h4>,
    h3: ({ children }) => <h5 className="md-h3">{children}</h5>,
    h4: ({ children }) => <h6 className="md-h4">{children}</h6>,
    h5: ({ children }) => <h6 className="md-h4">{children}</h6>,
    h6: ({ id, children }) => <h6 id={id} className="md-h4">{children}</h6>,
    img: ({ alt }) => (
      <span className="md-img-alt">{alt ? translate('chat.md.image', { alt }) : translate('chat.md.imageNoAlt')}</span>
    ),
  }
}

/* ---------- KaTeX, loaded on first formula ---------- */

type MathPlugins = { remark: Plugins; rehype: Plugins }
let mathLoaded: MathPlugins | null = null
let mathLoading: Promise<MathPlugins> | null = null

export function loadMath(): Promise<MathPlugins> {
  mathLoading ??= import('../lib/mathPlugins').then((m) => {
    mathLoaded = { remark: m.remarkMathPlugins, rehype: m.rehypeKatexPlugins }
    return mathLoaded
  })
  mathLoading.catch(() => {
    mathLoading = null
  })
  return mathLoading
}

/** The plugins for formulas; null while they load or none is needed. */
export function useMath(needed: boolean): MathPlugins | null {
  const [plugins, setPlugins] = useState<MathPlugins | null>(mathLoaded)
  useEffect(() => {
    if (!needed || plugins) return
    let live = true
    loadMath()
      .then((p) => live && setPlugins(p))
      .catch(() => {})
    return () => {
      live = false
    }
  }, [needed, plugins])
  return needed ? (plugins ?? mathLoaded) : null
}

const BASE_PLUGINS: Plugins = [remarkGfm, remarkLimits, remarkPlainStars, remarkLineBreaks, remarkWrittenNumbers]
const NO_PLUGINS: Plugins = []

/** One parsed piece of Markdown. Memoised on its text: finished blocks are not parsed again. */
const Block = memo(function Block({
  text,
  components,
  remarkPlugins,
  rehypePlugins,
  notes,
}: {
  text: string
  components: Components
  remarkPlugins: Plugins
  rehypePlugins: Plugins
  notes: Options['remarkRehypeOptions']
}) {
  return (
    <ReactMarkdown remarkPlugins={remarkPlugins} rehypePlugins={rehypePlugins} components={components} remarkRehypeOptions={notes} skipHtml>
      {text}
    </ReactMarkdown>
  )
})

/**
 * Markdown from model output. No raw HTML is rendered (react-markdown default).
 * While `streaming`, the text is cut into top-level blocks and only the last one is parsed
 * again on each update; the finished answer is parsed in one piece.
 * Code gets colours (Shiki) and formulas KaTeX, both loaded only when an answer needs them.
 * With `onPage` (the chat has a PDF with `maxPage` pages), "(p. 3)" or "(S. 3)" opens that page.
 */
export const Markdown = memo(function Markdown({ text, answer = false, ...more }: MarkdownProps & {
  /** The text is an answer in a chat: a question with buttons at its end may stand there as plain JSON (lib/choice.ts). */
  answer?: boolean
}) {
  const shown = useMemo(() => (answer ? settleChoice(text, more.streaming) : text), [answer, text, more.streaming])
  const tooMuch = useMemo(() => {
    if (tooMuchMarkdown(shown)) return true
    // formulas get lines of their own, and with them what stands in them
    const read = normalizeMath(shown)
    return read !== shown && tooMuchMarkdown(read)
  }, [shown])
  if (tooMuch) return <Unformatted text={text} />
  return <OwnCrash text={text}><Formatted text={shown} {...more} /></OwnCrash>
})

/** As it was written. */
function Unformatted({ text }: { text: string }) {
  const t = useT()
  return (
    <div className="md">
      <p className="md-img-alt">{t('chat.md.unformatted')}</p>
      <p style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{text}</p>
    </div>
  )
}

/** A text the parser or the page fails on takes only its own place, not the window with everything open in it. */
class OwnCrash extends Component<{ text: string; children: ReactNode }, { failed: boolean; text: string }> {
  state = { failed: false, text: this.props.text }

  static getDerivedStateFromError() {
    return { failed: true }
  }

  static getDerivedStateFromProps({ text }: { text: string }, state: { text: string }) {
    return text === state.text ? null : { failed: false, text }
  }

  render() {
    return this.state.failed ? <Unformatted text={this.props.text} /> : this.props.children
  }
}

interface MarkdownProps {
  text: string
  onUsePrompt?: (text: string) => void
  streaming?: boolean
  onPage?: (page: number) => void
  /** Accessible name and tooltip of a page button, e.g. "Show page 3 in lease.pdf". */
  pageLabel?: (page: number) => string
  maxPage?: number
  /** With `onSource` (the question came with passages from your folders), "[W1]" opens that passage. */
  onSource?: (n: number) => void
  sourceLabel?: (n: number) => string
  maxSource?: number
}

function Formatted({
  text: all,
  onUsePrompt,
  streaming = false,
  onPage,
  pageLabel,
  maxPage = 0,
  onSource,
  sourceLabel,
  maxSource = 0,
}: MarkdownProps) {
  const text = streaming ? withoutOpenFormula(all) : all
  const pages = onPage && maxPage > 0 ? maxPage : 0
  const sources = onSource && maxSource > 0 ? maxSource : 0
  // the components carry translated fallback texts: rebuild them when the language changes
  const lang = useLang()
  const t = useT()
  const components = useMemo(
    () =>
      makeComponents({
        onUsePrompt,
        onPage: pages ? onPage : undefined,
        pageLabel,
        onSource: sources ? onSource : undefined,
        sourceLabel,
        live: streaming,
      }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [onUsePrompt, onPage, pageLabel, pages, onSource, sourceLabel, sources, streaming, lang],
  )
  const prefix = useId()
  const notes = useMemo(
    () => ({
      clobberPrefix: `${prefix}-`, // two answers with a footnote 1 stand on one page
      footnoteLabel: t('chat.md.footnotes'),
      footnoteLabelTagName: 'h6',
      footnoteLabelProperties: {},
      footnoteBackLabel: (n: number) => t('chat.md.footnoteBack', { n: n + 1 }),
    }),
    [prefix, t],
  )
  const math = useMath(mightHaveMath(text) || text !== all) // on its way: loaded by the time it is complete
  const remarkPlugins = useMemo<Plugins>(() => {
    if (!math && !pages && !sources) return BASE_PLUGINS
    return [
      remarkGfm,
      ...(math ? math.remark : []),
      remarkLimits, // behind the signs of the others
      remarkPlainStars,
      remarkLineBreaks,
      remarkWrittenNumbers,
      ...(pages ? [[remarkPageLinks, { maxPage: pages }]] : []),
      ...(sources ? [[remarkSourceLinks, { max: sources }]] : []),
    ] as Plugins
  }, [math, pages, sources])
  const rehypePlugins = math ? math.rehype : NO_PLUGINS
  const source = math ? normalizeMath(text) : text
  const blocks = useMemo(() => (streaming ? splitMarkdownBlocks(source) : [source]), [streaming, source])
  return (
    <div className="md">
      {blocks.map((b, i) => (
        <Block key={i} text={b} components={components} remarkPlugins={remarkPlugins} rehypePlugins={rehypePlugins} notes={notes} />
      ))}
    </div>
  )
}
