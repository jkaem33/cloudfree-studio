import { memo, useMemo, useState, type ReactNode } from 'react'
import ReactMarkdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { Check, Copy, ImagePlus } from 'lucide-react'
import { copyText, cx } from './ui'
import { splitMarkdownBlocks } from '../lib/markdownBlocks'

function textOf(node: ReactNode): string {
  if (node == null || typeof node === 'boolean') return ''
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (Array.isArray(node)) return node.map(textOf).join('')
  if (typeof node === 'object' && 'props' in node) {
    return textOf((node as { props: { children?: ReactNode } }).props.children)
  }
  return ''
}

function CodeBlock({ children, onUsePrompt }: { children?: ReactNode; onUsePrompt?: (text: string) => void }) {
  const [copied, setCopied] = useState(false)
  const child = Array.isArray(children) ? children[0] : children
  const className =
    child && typeof child === 'object' && 'props' in child ? ((child as { props: { className?: string } }).props.className ?? '') : ''
  const lang = /language-([\w+#-]+)/.exec(className)?.[1]
  const code = textOf(children).replace(/\n$/, '')
  // a fence without a language is how Qwen hands over prose, above all image prompts: wrap it
  const prose = !lang || lang === 'text' || lang === 'plaintext' || lang === 'prompt'
  return (
    <div className={cx('md-code', prose && 'md-code--text')}>
      <div className="md-code__bar">
        <span className="md-code__lang">{prose ? 'Text' : lang}</span>
        <span className="md-code__actions">
          {prose && onUsePrompt && (
            <button type="button" className="md-code__btn md-code__btn--accent" onClick={() => onUsePrompt(code)}>
              <ImagePlus width={14} height={14} strokeWidth={1.75} aria-hidden />
              Im Bild-Modus verwenden
            </button>
          )}
          <button
            type="button"
            className="md-code__btn"
            onClick={async () => {
              if (await copyText(code)) {
                setCopied(true)
                window.setTimeout(() => setCopied(false), 1600)
              }
            }}
          >
            {copied ? <Check width={14} height={14} aria-hidden /> : <Copy width={14} height={14} strokeWidth={1.75} aria-hidden />}
            {copied ? 'Kopiert' : 'Kopieren'}
          </button>
        </span>
      </div>
      <pre>{children}</pre>
    </div>
  )
}

function makeComponents(onUsePrompt?: (text: string) => void): Components {
  return {
    pre: ({ children }) => <CodeBlock onUsePrompt={onUsePrompt}>{children}</CodeBlock>,
    a: ({ href, children }) => (
      <a href={href} target="_blank" rel="noopener noreferrer">
        {children}
      </a>
    ),
    table: ({ children }) => (
      <div className="md-table">
        <table>{children}</table>
      </div>
    ),
    img: ({ alt }) => <span className="md-img-alt">[Bild: {alt || 'ohne Beschreibung'}]</span>,
  }
}

const plain = makeComponents()
const remarkPlugins = [remarkGfm]

/** One parsed piece of Markdown. Memoised on its text: finished blocks are not parsed again. */
const Block = memo(function Block({ text, components }: { text: string; components: Components }) {
  return (
    <ReactMarkdown remarkPlugins={remarkPlugins} components={components} skipHtml>
      {text}
    </ReactMarkdown>
  )
})

/**
 * Markdown from model output. No raw HTML is rendered (react-markdown default).
 * While `streaming`, the text is cut into top-level blocks and only the last one is parsed
 * again on each update; the finished answer is parsed in one piece.
 */
export const Markdown = memo(function Markdown({
  text,
  onUsePrompt,
  streaming = false,
}: {
  text: string
  onUsePrompt?: (text: string) => void
  streaming?: boolean
}) {
  const components = useMemo(() => (onUsePrompt ? makeComponents(onUsePrompt) : plain), [onUsePrompt])
  const blocks = useMemo(() => (streaming ? splitMarkdownBlocks(text) : [text]), [streaming, text])
  return (
    <div className="md">
      {blocks.map((b, i) => (
        <Block key={i} text={b} components={components} />
      ))}
    </div>
  )
})
