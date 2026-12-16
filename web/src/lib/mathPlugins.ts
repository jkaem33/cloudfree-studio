/**
 * KaTeX for formulas: loaded only when an answer contains one (see lib/math.ts).
 * The CSS and fonts come with this chunk from Studio itself, never from the network.
 */
import type { Options } from 'react-markdown'
import remarkMath from 'remark-math'
import rehypeKatex from 'rehype-katex'
import 'katex/dist/katex.min.css'

type Plugins = NonNullable<Options['remarkPlugins']>

export const remarkMathPlugins: Plugins = [[remarkMath, { singleDollarTextMath: false }]]
export const rehypeKatexPlugins: Plugins = [
  [
    rehypeKatex,
    // no \href, \url or \includegraphics (trust off); broken TeX shows as red source, never throws
    { throwOnError: false, strict: 'ignore', trust: false, maxSize: 20, maxExpand: 500, errorColor: 'var(--err-ink)' },
  ],
]
