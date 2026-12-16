import { useEffect, useRef, useState } from 'react'
import { FileText, Search, X } from 'lucide-react'
import { api } from '../api/client'
import type { SearchHit, SearchResponse, SearchResult } from '../api/types'
import { errorText } from '../state/studio'
import { focusChatMessage, markedParts } from '../lib/chatSearch'
import { chatDate, integer } from '../lib/format'
import { Spinner, cx } from './ui'

/** Shorter queries do not search (the server needs two characters, too). */
export const SEARCH_MIN = 2
const DEBOUNCE_MS = 180

export interface SearchState {
  query: string
  setQuery: (q: string) => void
  /** A query long enough to search: the sidebar shows results instead of the date groups. */
  active: boolean
  loading: boolean
  error: string | null
  data: SearchResponse | null
}

/** Debounced full-text search over all chats; the newest answer wins. */
export function useChatSearch(enabled: boolean): SearchState {
  const [query, setQuery] = useState('')
  const [state, setState] = useState<{ loading: boolean; error: string | null; data: SearchResponse | null }>({
    loading: false,
    error: null,
    data: null,
  })
  const q = query.trim()
  const active = enabled && q.length >= SEARCH_MIN
  useEffect(() => {
    if (!active) {
      setState({ loading: false, error: null, data: null })
      return
    }
    const ctrl = new AbortController()
    setState((s) => ({ ...s, loading: true, error: null }))
    const timer = window.setTimeout(async () => {
      try {
        const data = await api.searchChats(q, ctrl.signal)
        if (!ctrl.signal.aborted) setState({ loading: false, error: null, data })
      } catch (err) {
        if (ctrl.signal.aborted) return
        setState((s) => ({ ...s, loading: false, error: errorText(err) }))
      }
    }, DEBOUNCE_MS)
    return () => {
      window.clearTimeout(timer)
      ctrl.abort()
    }
  }, [q, active])
  return { query, setQuery, active, ...state }
}

function Marked({ text, marks }: { text: string; marks?: [number, number][] }) {
  return (
    <>
      {markedParts(text, marks).map((p, i) =>
        p.mark ? (
          <mark key={i} className="hit-mark">
            {p.text}
          </mark>
        ) : (
          <span key={i}>{p.text}</span>
        ),
      )}
    </>
  )
}

/** The search field at the top of the chat list. Escape empties it; ↓ moves into the results. */
export function SearchField({ search, resultsId }: { search: SearchState; resultsId: string }) {
  const ref = useRef<HTMLInputElement>(null)
  return (
    <div className={cx('side-search', search.query && 'has-value')} role="search">
      <Search width={15} height={15} strokeWidth={1.75} aria-hidden className="side-search__icon" />
      <label htmlFor="chat-search" className="sr-only">
        Chats durchsuchen
      </label>
      <input
        id="chat-search"
        ref={ref}
        className="side-search__input"
        type="search"
        placeholder="Chats durchsuchen"
        autoComplete="off"
        spellCheck={false}
        enterKeyHint="search"
        maxLength={200}
        value={search.query}
        aria-controls={search.active ? resultsId : undefined}
        onChange={(e) => search.setQuery(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Escape' && search.query) {
            e.preventDefault()
            e.stopPropagation()
            search.setQuery('')
          }
          if (e.key === 'ArrowDown' && search.active) {
            const first = document.getElementById(resultsId)?.querySelector<HTMLElement>('.hit__main')
            if (first) {
              e.preventDefault()
              first.focus()
            }
          }
        }}
      />
      {search.loading && search.active ? (
        <span className="side-search__end" aria-hidden>
          <Spinner size={14} />
        </span>
      ) : (
        search.query && (
          <button
            type="button"
            className="side-search__clear"
            aria-label="Suche leeren"
            title="Suche leeren (Esc)"
            onClick={() => {
              search.setQuery('')
              ref.current?.focus()
            }}
          >
            <X width={14} height={14} strokeWidth={2} aria-hidden />
          </button>
        )
      )}
    </div>
  )
}

/** Results in place of the date groups: title, up to three snippets with the words marked. */
export function SearchResults({
  search,
  id,
  activeId,
  onOpen,
}: {
  search: SearchState
  id: string
  activeId: string | null
  onOpen: (chatId: string) => void
}) {
  const { data, error, loading } = search
  const results = data?.results ?? []
  const open = (r: SearchResult, hit: SearchHit | null) => {
    onOpen(r.id)
    focusChatMessage({
      chatId: r.id,
      messageId: hit?.message_id ?? null,
      terms: data?.terms ?? [],
      document: hit?.document ? { id: hit.document.id, page: hit.document.page } : null,
    })
  }
  const moveFocus = (e: React.KeyboardEvent, dir: 1 | -1) => {
    const items = [...(document.getElementById(id)?.querySelectorAll<HTMLElement>('.hit__main, .hit__snip') ?? [])]
    const i = items.indexOf(document.activeElement as HTMLElement)
    const next = items[i + dir]
    e.preventDefault()
    if (next) next.focus()
    else if (dir === -1) document.getElementById('chat-search')?.focus()
  }
  return (
    <div className="search-results" id={id} aria-busy={loading || undefined}>
      <p className="sr-only" role="status">
        {data && !loading ? (data.total === 0 ? 'Keine Treffer' : `${data.total} ${data.total === 1 ? 'Chat gefunden' : 'Chats gefunden'}`) : ''}
      </p>
      {error && <p className="search-results__note search-results__note--err">Suche ging nicht: {error}</p>}
      {data && !error && results.length === 0 && !loading && (
        <p className="search-results__note">Nichts gefunden für „{search.query.trim()}“.</p>
      )}
      {results.length > 0 && (
        <h3 className="chat-group__label">
          {data!.truncated ? `Die ersten ${integer(results.length)} von ${integer(data!.total)} Chats` : data!.total === 1 ? '1 Chat' : `${integer(data!.total)} Chats`}
        </h3>
      )}
      <div role="list" className={cx('search-results__list', loading && 'is-stale')}>
        {results.map((r) => (
          <div
            key={r.id}
            role="listitem"
            className={cx('hit', r.id === activeId && 'is-on')}
            onKeyDown={(e) => {
              if (e.key === 'ArrowDown') moveFocus(e, 1)
              if (e.key === 'ArrowUp') moveFocus(e, -1)
            }}
          >
            <a
              href={`/chat/${encodeURIComponent(r.id)}`}
              className="hit__main"
              aria-current={r.id === activeId ? 'page' : undefined}
              onClick={(e) => {
                if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return
                e.preventDefault()
                open(r, r.hits.find((h) => !h.document) ?? r.hits[0] ?? null)
              }}
            >
              <span className="hit__title" title={r.title || 'Neuer Chat'}>
                <Marked text={r.title || 'Neuer Chat'} marks={r.title_marks} />
              </span>
              <span className="hit__meta">
                {chatDate(r.updated_at)}
                {r.hit_count > 0 ? ` · ${r.hit_count === 1 ? '1 Treffer' : `${integer(r.hit_count)} Treffer`}` : ''}
              </span>
            </a>
            {r.hits.slice(0, 2).map((h, i) => (
              <button
                key={i}
                type="button"
                className="hit__snip"
                onClick={() => open(r, h)}
                title={h.document ? `Im Dokument ${h.document.name}` : h.role === 'user' ? 'In deiner Nachricht' : 'In Qwens Antwort'}
              >
                {h.document && (
                  <span className="hit__doc" aria-hidden>
                    <FileText width={12} height={12} strokeWidth={2} aria-hidden />
                    {h.document.page ? `S. ${h.document.page}` : h.document.name}
                  </span>
                )}
                <span className="sr-only">
                  {h.document
                    ? `Im Dokument ${h.document.name}${h.document.page ? `, Seite ${h.document.page}` : ''}: `
                    : h.role === 'user'
                      ? 'Du: '
                      : 'Qwen: '}
                </span>
                <Marked text={h.snippet} marks={h.marks} />
              </button>
            ))}
          </div>
        ))}
      </div>
    </div>
  )
}
