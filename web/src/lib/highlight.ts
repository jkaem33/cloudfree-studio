/**
 * Code colours for Qwen's answers, loaded only when a code block needs them.
 *
 * Shiki runs with its JavaScript regex engine (no WebAssembly, so the strict CSP stays as it
 * is) and a CSS-variables theme: the colours live in tokens.css (--code-token-*), not here.
 * Each grammar is its own chunk and loads on first use; nothing ever comes from the network.
 */
import type { HighlighterCore, ThemedToken } from 'shiki/core'

type LangModule = { default: unknown }

/** The grammars Studio ships. Anything else stays plain (still readable, just not coloured). */
const LANGS: Record<string, () => Promise<LangModule>> = {
  bash: () => import('shiki/langs/bash.mjs'),
  c: () => import('shiki/langs/c.mjs'),
  cpp: () => import('shiki/langs/cpp.mjs'),
  csharp: () => import('shiki/langs/csharp.mjs'),
  css: () => import('shiki/langs/css.mjs'),
  diff: () => import('shiki/langs/diff.mjs'),
  dockerfile: () => import('shiki/langs/dockerfile.mjs'),
  go: () => import('shiki/langs/go.mjs'),
  graphql: () => import('shiki/langs/graphql.mjs'),
  html: () => import('shiki/langs/html.mjs'),
  ini: () => import('shiki/langs/ini.mjs'),
  java: () => import('shiki/langs/java.mjs'),
  javascript: () => import('shiki/langs/javascript.mjs'),
  json: () => import('shiki/langs/json.mjs'),
  jsx: () => import('shiki/langs/jsx.mjs'),
  kotlin: () => import('shiki/langs/kotlin.mjs'),
  latex: () => import('shiki/langs/latex.mjs'),
  lua: () => import('shiki/langs/lua.mjs'),
  powershell: () => import('shiki/langs/powershell.mjs'),
  python: () => import('shiki/langs/python.mjs'),
  r: () => import('shiki/langs/r.mjs'),
  ruby: () => import('shiki/langs/ruby.mjs'),
  rust: () => import('shiki/langs/rust.mjs'),
  scss: () => import('shiki/langs/scss.mjs'),
  sql: () => import('shiki/langs/sql.mjs'),
  swift: () => import('shiki/langs/swift.mjs'),
  toml: () => import('shiki/langs/toml.mjs'),
  tsx: () => import('shiki/langs/tsx.mjs'),
  typescript: () => import('shiki/langs/typescript.mjs'),
  xml: () => import('shiki/langs/xml.mjs'),
  yaml: () => import('shiki/langs/yaml.mjs'),
}

const ALIASES: Record<string, string> = {
  sh: 'bash',
  shell: 'bash',
  shellscript: 'bash',
  zsh: 'bash',
  console: 'bash',
  terminal: 'bash',
  'c++': 'cpp',
  cc: 'cpp',
  hpp: 'cpp',
  h: 'c',
  'c#': 'csharp',
  cs: 'csharp',
  patch: 'diff',
  docker: 'dockerfile',
  golang: 'go',
  gql: 'graphql',
  htm: 'html',
  xhtml: 'html',
  conf: 'ini',
  cfg: 'ini',
  properties: 'ini',
  js: 'javascript',
  mjs: 'javascript',
  cjs: 'javascript',
  node: 'javascript',
  jsonc: 'json',
  json5: 'json',
  kt: 'kotlin',
  kts: 'kotlin',
  tex: 'latex',
  ps1: 'powershell',
  pwsh: 'powershell',
  py: 'python',
  python3: 'python',
  rb: 'ruby',
  rs: 'rust',
  postgres: 'sql',
  postgresql: 'sql',
  mysql: 'sql',
  sqlite: 'sql',
  ts: 'typescript',
  mts: 'typescript',
  svg: 'xml',
  plist: 'xml',
  yml: 'yaml',
}

/** Grammar id for a fence language, or null when Studio has no grammar for it. */
export function resolveLang(lang: string | null | undefined): string | null {
  if (!lang) return null
  const key = lang.toLowerCase().trim()
  const id = ALIASES[key] ?? key
  return id in LANGS ? id : null
}

let core: Promise<HighlighterCore> | null = null

function highlighter(): Promise<HighlighterCore> {
  core ??= (async () => {
    const [{ createHighlighterCore, createCssVariablesTheme }, { createJavaScriptRegexEngine }] = await Promise.all([
      import('shiki/core'),
      import('shiki/engine/javascript'),
    ])
    return createHighlighterCore({
      themes: [createCssVariablesTheme({ name: 'studio', variablePrefix: '--code-', fontStyle: true })],
      langs: [],
      engine: createJavaScriptRegexEngine({ forgiving: true }),
    })
  })()
  core.catch(() => {
    core = null
  })
  return core
}

const cache = new Map<string, ThemedToken[][]>()
const CACHE_MAX = 120
/** Longer code stays plain: tokenizing it would block the page for too long. */
export const HIGHLIGHT_MAX_CHARS = 60_000

/** Coloured lines for `code`, or null (unknown language, too long, or loading failed). */
export async function highlight(code: string, lang: string | null | undefined): Promise<ThemedToken[][] | null> {
  const id = resolveLang(lang)
  if (!id || code.length > HIGHLIGHT_MAX_CHARS) return null
  const key = `${id}\u0000${code}`
  const hit = cache.get(key)
  if (hit) return hit
  try {
    const h = await highlighter()
    if (!h.getLoadedLanguages().includes(id)) {
      const mod = await LANGS[id]()
      await h.loadLanguage(mod.default as Parameters<HighlighterCore['loadLanguage']>[0])
    }
    const lines = h.codeToTokensBase(code, { lang: id, theme: 'studio' })
    if (cache.size >= CACHE_MAX) cache.delete(cache.keys().next().value as string)
    cache.set(key, lines)
    return lines
  } catch {
    return null
  }
}

/** Already coloured (cache hit): lets a remounted block paint without a plain flash. */
export function cachedHighlight(code: string, lang: string | null | undefined): ThemedToken[][] | null {
  const id = resolveLang(lang)
  return id ? (cache.get(`${id}\u0000${code}`) ?? null) : null
}
