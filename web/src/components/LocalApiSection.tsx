import { useCallback, useEffect, useId, useState } from 'react'
import { Copy, Eye, EyeOff, RotateCw } from 'lucide-react'
import { api } from '../api/client'
import type { LocalApiView } from '../api/types'
import { errorText } from '../state/studio'
import { formatMemory } from '../lib/models'
import { wordsIn } from '../lib/amount'
import { integer } from '../lib/format'
import { formatRelativeTime, useT } from '../i18n'
import { ConfirmDialog, ErrorNote, Spinner, copyText, useAnnounce, useToast } from './ui'
import { RowState, Section, Switch } from './Settings'
import { LocalApiPrograms } from './LocalApiPrograms'
import './connections.css'

/** The curl example with the real address; the token stays a placeholder unless it is shown. */
export function curlExample(baseUrl: string, token: string | null): string {
  const body = JSON.stringify({ model: 'local', messages: [{ role: 'user', content: 'Hello' }] })
  return [
    `curl ${baseUrl}/chat/completions \\`,
    `  -H "Authorization: Bearer ${token ?? '<token>'}" \\`,
    `  -H "Content-Type: application/json" \\`,
    `  -d '${body}'`,
  ].join('\n')
}

/**
 * Settings › "Local API" (2.1): an OpenAI-compatible interface at /v1 for programs on this
 * computer, off by default. The token is hidden until asked for (show, copy) and can be
 * replaced; the old one stops working at once. Browsers are always refused by the server.
 */
export function LocalApiSection({ active, blocked }: {
  active: boolean
  /** The mode that switches the API off (the server refuses every request then). */
  blocked?: 'offline' | 'enterprise'
}) {
  const tr = useT()
  const toast = useToast()
  const announce = useAnnounce()
  const id = useId()
  const [view, setView] = useState<LocalApiView | null>(null)
  const [loadFailed, setLoadFailed] = useState(false)
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [token, setToken] = useState<string | null>(null)
  const [tokenBusy, setTokenBusy] = useState(false)
  const [askNew, setAskNew] = useState(false)
  const [newBusy, setNewBusy] = useState(false)
  const [newError, setNewError] = useState<string | null>(null)

  const load = useCallback(async () => {
    if (blocked) return
    try {
      setView(await api.localApi())
      setLoadFailed(false)
    } catch {
      setLoadFailed(true)
    }
  }, [blocked])

  useEffect(() => {
    if (!active) {
      // leaving the page forgets a shown token
      setToken(null)
      return
    }
    void load()
  }, [active, load])

  // requests and running answers: refreshed quietly while the page is open and the API is on
  const enabled = !!view?.enabled
  useEffect(() => {
    if (!active || !enabled) return
    const timer = window.setInterval(() => void load(), 15000)
    return () => window.clearInterval(timer)
  }, [active, enabled, load])

  const toggle = async (on: boolean) => {
    setSaving(true)
    setSaved(false)
    setError(null)
    try {
      setView(await api.setLocalApi(on))
      if (!on) setToken(null)
      setSaved(true)
      announce(on ? tr('shell.settings.localApi.on') : tr('shell.settings.localApi.off'))
    } catch (err) {
      setError(errorText(err))
    } finally {
      setSaving(false)
    }
  }

  /** The whole token, fetched only when the person asks for it. */
  const fullToken = async (): Promise<string | null> => {
    if (token) return token
    setTokenBusy(true)
    setError(null)
    try {
      return await api.localApiToken()
    } catch (err) {
      setError(errorText(err))
      return null
    } finally {
      setTokenBusy(false)
    }
  }

  const copy = async (text: string | null, done: string) => {
    if (!text) return
    if (await copyText(text)) toast(done)
    else toast(tr('shell.settings.localApi.copyFailed'), 'error')
  }

  const regenerate = async () => {
    setNewBusy(true)
    setNewError(null)
    try {
      const next = await api.regenerateLocalApiToken()
      // a token that was shown stays shown (now the new one); a hidden one stays hidden
      setToken((cur) => (cur ? next : null))
      setAskNew(false)
      toast(tr('shell.settings.localApi.regenerated'))
      void load()
    } catch (err) {
      setNewError(errorText(err))
    } finally {
      setNewBusy(false)
    }
  }

  const v = view
  const limits = v?.limits
  if (blocked)
    return (
      <Section title={tr('shell.settings.localApi.title')}>
        <p className="set-sec__intro">{tr(`chatMore.localApi.${blocked}`)}</p>
      </Section>
    )
  return (
    <Section title={tr('shell.settings.localApi.title')}>
      <p className="set-sec__intro">{tr('shell.settings.localApi.intro')}</p>
      {loadFailed && !v && <ErrorNote onRetry={() => void load()}>{tr('shell.settings.localApi.loadFailed')}</ErrorNote>}
      {v && (
        <>
          <div className="set-row">
            <div className="set-row__text">
              <span className="set-row__label" id={`${id}-l`}>
                {tr('shell.settings.localApi.label')}
              </span>
              <p className="set-row__hint" id={`${id}-h`}>
                {tr('shell.settings.localApi.hint')}
              </p>
            </div>
            <div className="set-row__control">
              <RowState busy={saving} saved={saved} />
              <Switch checked={v.enabled} onChange={(on) => void toggle(on)} labelledBy={`${id}-l`} describedBy={`${id}-h`} disabled={saving} />
            </div>
            {error && <RowState error={error} />}
          </div>

          {v.enabled && (
            <div className="lapi">
              <dl className="set-facts lapi__facts">
                <div>
                  <dt>{tr('shell.settings.localApi.address')}</dt>
                  <dd className="lapi__value">
                    <code className="lapi__code">{v.base_url}</code>
                    <button
                      type="button"
                      className="btn btn--ghost btn--xs"
                      onClick={() => void copy(v.base_url, tr('shell.settings.localApi.copiedAddress'))}
                    >
                      <Copy width={13} height={13} aria-hidden />
                      {tr('shell.settings.localApi.copyAddress')}
                    </button>
                  </dd>
                </div>
                <div>
                  <dt>{tr('shell.settings.localApi.model')}</dt>
                  <dd>{v.model ?? tr('shell.settings.localApi.noModel')}</dd>
                </div>
                <div>
                  <dt>{tr('shell.settings.localApi.token')}</dt>
                  <dd className="lapi__value">
                    <code className="lapi__code lapi__token">
                      {token ?? (v.has_token ? tr('shell.settings.localApi.tokenHidden', { hint: v.token_hint ?? '' }) : tr('shell.settings.localApi.tokenNone'))}
                    </code>
                    <span className="lapi__btns">
                      {v.has_token && (
                        <button
                          type="button"
                          className="btn btn--ghost btn--xs"
                          aria-pressed={!!token}
                          aria-busy={tokenBusy || undefined}
                          onClick={async () => {
                            if (token) setToken(null)
                            else setToken(await fullToken())
                          }}
                        >
                          {tokenBusy ? <Spinner size={12} /> : token ? <EyeOff width={13} height={13} aria-hidden /> : <Eye width={13} height={13} aria-hidden />}
                          {token ? tr('shell.settings.localApi.hide') : tr('shell.settings.localApi.show')}
                        </button>
                      )}
                      {v.has_token && (
                        <button
                          type="button"
                          className="btn btn--ghost btn--xs"
                          onClick={async () => void copy(await fullToken(), tr('shell.settings.localApi.copiedToken'))}
                        >
                          <Copy width={13} height={13} aria-hidden />
                          {tr('shell.settings.localApi.copyToken')}
                        </button>
                      )}
                      <button type="button" className="btn btn--ghost btn--xs" onClick={() => setAskNew(true)}>
                        <RotateCw width={13} height={13} aria-hidden />
                        {tr('shell.settings.localApi.regenerate')}
                      </button>
                    </span>
                  </dd>
                </div>
              </dl>

              <div className="lapi__example">
                <div className="lapi__example-head">
                  <h3 className="lapi__example-title" id={`${id}-ex`}>
                    {tr('shell.settings.localApi.example')}
                  </h3>
                  <button
                    type="button"
                    className="btn btn--ghost btn--xs"
                    onClick={() => void copy(curlExample(v.base_url, token), tr('shell.settings.localApi.copiedExample'))}
                  >
                    <Copy width={13} height={13} aria-hidden />
                    {tr('shell.settings.localApi.copyExample')}
                  </button>
                </div>
                <pre className="lapi__pre" tabIndex={0} role="region" aria-label={tr('shell.settings.localApi.exampleLabel')} lang="en" translate="no">
                  <code>{curlExample(v.base_url, token)}</code>
                </pre>
              </div>
              <LocalApiPrograms view={v} token={token} copy={text => void copy(text, tr('connect.programs.copied'))} />
              <p className="set-row__hint">{tr('shell.settings.localApi.docs')}</p>
              {limits && (
                <p className="set-row__hint">
                  {tr('shell.settings.localApi.limits', {
                    rpm: limits.requests_per_minute,
                    size: formatMemory(limits.max_body_bytes),
                    words: integer(wordsIn(limits.max_tokens)),
                  })}
                </p>
              )}
              <p className="set-row__hint lapi__stats">
                {tr('shell.settings.localApi.stats', { count: v.stats.requests })}
                {v.stats.last_at ? ` ${tr('shell.settings.localApi.lastAt', { when: formatRelativeTime(v.stats.last_at) })}` : ''}
                {v.stats.active > 0 ? ` ${tr('shell.settings.localApi.active', { count: v.stats.active })}` : ''}
              </p>
            </div>
          )}
        </>
      )}

      <ConfirmDialog
        open={askNew}
        title={tr('shell.settings.localApi.regenerateTitle')}
        confirmLabel={tr('shell.settings.localApi.regenerateConfirm')}
        danger
        busy={newBusy}
        error={newError}
        onCancel={() => {
          setAskNew(false)
          setNewError(null)
        }}
        onConfirm={() => void regenerate()}
      >
        <p>{tr('shell.settings.localApi.regenerateBody')}</p>
      </ConfirmDialog>
    </Section>
  )
}
