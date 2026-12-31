import { useCallback, useEffect, useId, useRef, useState, type FormEvent } from 'react'
import { Check, ClipboardPaste, Pencil, Play, Plus, Square, Trash2, Zap } from 'lucide-react'
import { useT, type MessageKey } from '../i18n'
import { ApiError } from '../api/client'
import { wordsIn } from '../lib/amount'
import { commandLine, connectionsApi, plain, type Connection, type ConnectionInput, type ConnectionTool, type ConnectionsView } from '../lib/connections'
import { decimal, integer } from '../lib/format'
import { errorText } from '../state/studio'
import { Lines } from './ConnectionCalls'
import { ConfirmDialog, ErrorNote, IconButton, Spinner, useAnnounce, useToast } from './ui'
import { RowState, Section, Switch } from './Settings'
import './connections.css'

const icon = { width: 14, height: 14, strokeWidth: 1.75, 'aria-hidden': true } as const

/**
 * Settings › "Connections (MCP)": programs whose tools the chat model may ask for. Off by default, nothing starts
 * without a click, every tool asks before each call unless the person sets it otherwise. The server refuses all of
 * it in Offline and Enterprise.
 */
export function McpSection({ active, blocked }: { active: boolean; blocked?: 'offline' | 'enterprise' }) {
  const t = useT()
  const id = useId()
  const toast = useToast()
  const announce = useAnnounce()
  const [view, setView] = useState<ConnectionsView | null>(null)
  const [failed, setFailed] = useState<string>()
  const [error, setError] = useState<string>()
  const [busy, setBusy] = useState<string>()
  const [asking, ask] = useState(false)
  const [removing, remove] = useState<Connection>()
  const [form, setForm] = useState<{ server?: Connection } | 'paste'>()
  const addButton = useRef<HTMLButtonElement>(null)

  const load = useCallback(async () => {
    try {
      setView(await connectionsApi.view())
      setFailed(undefined)
    } catch (err) {
      setFailed(errorText(err))
    }
  }, [])
  useEffect(() => { if (active && !blocked) void load() }, [active, blocked, load])

  /** One change at a time; the answer of the server is the new state. */
  const change = async (key: string, work: () => Promise<ConnectionsView>) => {
    setBusy(key)
    setError(undefined)
    try {
      const next = await work()
      setView(next)
      return next
    } catch (err) {
      setError(errorText(err))
      // The program changed the tool while the old text stood here: show the new one
      if (err instanceof ApiError && err.data?.view) setView(err.data.view as ConnectionsView)
    } finally {
      setBusy(undefined)
    }
  }
  const enable = async (on: boolean) => {
    if (!(await change('enable', () => connectionsApi.enable(on)))) return
    ask(false)
    setForm(undefined)
    announce(t(on ? 'connect.mcp.isOn' : 'connect.mcp.isOff'))
  }
  const run = async (server: Connection, action: 'start' | 'stop' | 'test') => {
    const name = plain(server.name)
    announce(t(action === 'stop' ? 'connect.mcp.stopping' : 'connect.mcp.starting', { name }))
    const next = await change(server.id + action, () => connectionsApi.run(server.id, action))
    const now = next?.servers.find((s) => s.id === server.id)
    if (next?.tested) toast(t('connect.mcp.tested', { name, seconds: decimal(next.tested.seconds), count: next.tested.tools }))
    else if (now) announce(now.error ? plain(now.error) : t(`connect.mcp.state.${now.state}`))
  }
  const close = () => {
    setForm(undefined)
    requestAnimationFrame(() => addButton.current?.focus())
  }

  if (blocked) return <Section title={t('connect.mcp.title')}><p className="set-sec__intro">{t(`connect.mcp.${blocked}`)}</p></Section>
  return <Section title={t('connect.mcp.title')}>
    <p className="set-sec__intro">{t('connect.mcp.intro')}</p>
    {failed && !view && <ErrorNote onRetry={() => void load()}>{failed}</ErrorNote>}
    {view && <>
      <div className="set-row">
        <div className="set-row__text">
          <span className="set-row__label" id={`${id}-l`}>{t('connect.mcp.label')}</span>
          <p className="set-row__hint" id={`${id}-h`}>{t('connect.mcp.warning')}</p>
        </div>
        <div className="set-row__control">
          <RowState busy={busy === 'enable'} />
          <Switch checked={view.enabled} onChange={(on) => (on ? ask(true) : void enable(false))} labelledBy={`${id}-l`} describedBy={`${id}-h`} disabled={!!busy} />
        </div>
      </div>
      {view.enabled && <div className="conns">
        {!view.servers.length && !form && <p className="set-row__hint">{t('connect.mcp.empty')}</p>}
        {view.servers.map((server) => form && form !== 'paste' && form.server?.id === server.id
          ? <ServerForm key={server.id} server={server} busy={busy === 'save'} error={error} onCancel={close}
              onSave={async (body) => { if (await change('save', () => connectionsApi.change(server.id, body))) close() }} />
          : <Server key={server.id} server={server} busy={busy} limits={view.limits} run={(action) => void run(server, action)}
              onEdit={() => { setError(undefined); setForm({ server }) }} onRemove={() => { setError(undefined); remove(server) }}
              onTool={(tool, part) => void change(server.id + tool.name, () => connectionsApi.tool(server.id, tool, part))}
              onSeen={(tools) => change(server.id, async () => {
                let next = view
                for (const tool of tools) next = await connectionsApi.tool(server.id, tool)
                return next
              })} />)}
        {form === 'paste' && <PasteForm busy={busy === 'save'} error={error} onCancel={close} onSave={async (text) => {
          let refused: { name: string; why: string }[] = []
          let added = 0
          const done = await change('save', async () => {
            const got = await connectionsApi.paste(text)
            refused = got.refused
            added = got.added.length
            return got.view
          })
          if (!done) return
          if (added) toast(t('connect.mcp.pasted', { count: added }))
          if (refused.length) setError(refused.map((r) => plain(`${r.name}: ${r.why}`)).join('\n'))
          if (added || !refused.length) close()
        }} />}
        {form && form !== 'paste' && !form.server && <ServerForm busy={busy === 'save'} error={error} onCancel={close}
          onSave={async (body) => { if (await change('save', () => connectionsApi.add(body))) close() }} />}
        {!form && <>
          {error && !removing && <ErrorNote>{error}</ErrorNote>}
          <div className="conn__buttons">
            <button type="button" className="btn btn--secondary btn--sm" ref={addButton} disabled={!!busy || view.servers.length >= view.limits.servers} onClick={() => { setError(undefined); setForm({}) }}>
              <Plus {...icon} />{t('connect.mcp.add')}</button>
            <button type="button" className="btn btn--ghost btn--sm" disabled={!!busy || view.servers.length >= view.limits.servers} onClick={() => { setError(undefined); setForm('paste') }}>
              <ClipboardPaste {...icon} />{t('connect.mcp.paste')}</button>
          </div>
        </>}
        {!!view.servers.length && <p className="set-row__hint">{t('connect.mcp.how', { calls: view.limits.calls })}</p>}
      </div>}
      {error && !view.enabled && !asking && <ErrorNote>{error}</ErrorNote>}
    </>}
    <ConfirmDialog open={asking} title={t('connect.mcp.askTitle')} confirmLabel={t('connect.mcp.askOn')} cancelLabel={t('common.action.cancel')}
      busy={busy === 'enable'} error={error} onCancel={() => ask(false)} onConfirm={() => void enable(true)}>
      <p>{t('connect.mcp.warning')}</p>
      <p className="conn__rules">{t('connect.mcp.askRules')}</p>
    </ConfirmDialog>
    <ConfirmDialog open={!!removing} danger title={t('connect.mcp.removeTitle', { name: plain(removing?.name ?? '') })} confirmLabel={t('connect.mcp.remove')} cancelLabel={t('common.action.cancel')}
      busy={busy === 'remove'} error={error} onCancel={() => remove(undefined)}
      onConfirm={async () => { if (removing && await change('remove', () => connectionsApi.remove(removing.id))) { remove(undefined); requestAnimationFrame(() => addButton.current?.focus()) } }}>
      <p>{t('connect.mcp.removeText')}</p>
    </ConfirmDialog>
  </Section>
}

function Server({ server, busy, limits, run, onEdit, onRemove, onTool, onSeen }: {
  server: Connection; busy?: string; limits: ConnectionsView['limits']
  run: (action: 'start' | 'stop' | 'test') => void
  onEdit: () => void; onRemove: () => void
  onTool: (tool: ConnectionTool, change: { enabled?: boolean; allow?: boolean }) => void
  onSeen: (tools: ConnectionTool[]) => Promise<unknown>
}) {
  const t = useT()
  const id = useId()
  const name = plain(server.name)
  const summary = useRef<HTMLElement>(null)
  const running = server.state === 'running'
  const works = (action: string) => busy === server.id + action
  const state = works('stop') ? 'stopping' : works('start') || works('test') || server.state === 'starting' ? 'starting' : server.state
  const on = server.tools.filter((tool) => tool.enabled).length
  const changed = server.tools.filter((tool) => tool.changed)
  const secrets = [...server.env, ...server.headers]
  const seen = async () => {
    await onSeen(changed)
    requestAnimationFrame(() => summary.current?.focus())  // the button is gone
  }
  return <section className="conn" aria-labelledby={id}>
    <div className="conn__head">
      <h3 className="conn__name" id={id}>{name}</h3>
      <span className="conn__state" data-state={state}>{state === 'starting' || state === 'stopping' ? <Spinner size={12} /> : <span className="dot" aria-hidden />}{t(`connect.mcp.state.${state}`)}</span>
    </div>
    <code className="conn__what" translate="no">{server.kind === 'http' ? plain(server.url) : <Lines text={commandLine([server.command, ...server.args])} />}</code>
    {!!secrets.length && <p className="set-row__hint">{t('connect.mcp.values', { names: plain(secrets.join(', ')) })}</p>}
    {server.error && <ErrorNote>{plain(server.error)}</ErrorNote>}
    {!!server.output.length && <details className="conn__more" open={server.state === 'failed' || undefined}>
      <summary>{t('connect.mcp.output')}</summary>
      <pre className="call__result" tabIndex={0} translate="no">{server.output.map(plain).join('\n')}</pre>
    </details>}
    <div className="conn__buttons">
      {running ? <button type="button" className="btn btn--secondary btn--sm" disabled={!!busy} onClick={() => run('stop')}><Square {...icon} />{t('connect.mcp.stop')}</button>
        : <button type="button" className="btn btn--secondary btn--sm" disabled={!!busy} onClick={() => run('start')}><Play {...icon} />{t('connect.mcp.start')}</button>}
      <button type="button" className="btn btn--ghost btn--sm" disabled={!!busy} onClick={() => run('test')}><Zap {...icon} />{t('connect.mcp.test')}</button>
      <IconButton label={t('connect.mcp.editNamed', { name })} onClick={onEdit} disabled={!!busy}><Pencil {...icon} /></IconButton>
      <IconButton label={t('connect.mcp.removeNamed', { name })} onClick={onRemove} disabled={!!busy}><Trash2 {...icon} /></IconButton>
    </div>
    {running && <p className="set-row__hint">{t('connect.mcp.idle', { minutes: Math.round(limits.idle_seconds / 60) })}</p>}
    {!server.tools.length ? <p className="set-row__hint">{t(server.seen_at ? 'connect.mcp.noTools' : 'connect.mcp.unseen')}</p>
      : <details className="conn__more">
        <summary ref={summary}>{t('connect.mcp.tools', { on, count: server.tools.length })} · {t('connect.mcp.weight', { count: wordsIn(server.tokens) })}
          {changed.length > 0 && <span className="cs-badge">{t('connect.mcp.changed', { count: changed.length })}</span>}</summary>
        <p className="set-row__hint">{t('connect.mcp.toolsHint')}</p>
        {changed.length > 0 && <div className="conn__seen">
          <p className="set-row__hint">{t('connect.mcp.changedHint')}</p>
          <button type="button" className="btn btn--secondary btn--sm" disabled={!!busy} onClick={() => void seen()}><Check {...icon} />{t('connect.mcp.seen', { count: changed.length })}</button>
        </div>}
        <ul className="conn__tools">{server.tools.map((tool) => <Tool key={tool.name} tool={tool} disabled={!!busy} change={(part) => onTool(tool, part)} />)}</ul>
      </details>}
  </section>
}

function Tool({ tool, disabled, change }: { tool: ConnectionTool; disabled: boolean; change: (part: { enabled?: boolean; allow?: boolean }) => void }) {
  const t = useT()
  const id = useId()
  const short = JSON.stringify(tool.parameters)
  // on lines of its own, what is nested deep gets many times longer
  const parameters = plain(short.length > 20_000 ? short : JSON.stringify(tool.parameters, null, 2))
  // a changed one stands there whole, without a box that scrolls: "I have looked at it" is about all of it
  return <li className="conn__tool" data-changed={tool.changed || undefined}>
    <div className="conn__tool-text">
      <span className="conn__tool-name" id={id} translate="no">{plain(tool.name)}{tool.changed && <span className="cs-badge">{t('connect.mcp.changedOne')}</span>}</span>
      {tool.title && tool.title !== tool.name && <span>{plain(tool.title)}</span>}
      {tool.description && <p className="conn__tool-what" tabIndex={0} aria-labelledby={id}><Lines text={plain(tool.description)} /></p>}
      {!!tool.arguments.length && <p className="conn__tool-args">{t('connect.mcp.arguments', { names: plain(tool.arguments.join(', ')) })}</p>}
      <details className="conn__more" open={tool.changed || undefined}>
        <summary>{t('connect.mcp.parameters', { n: integer(parameters.length) })}</summary>
        <pre className="call__result" tabIndex={0} translate="no"><Lines text={parameters} /></pre>
      </details>
    </div>
    <div className="conn__tool-set">
      <Switch checked={tool.enabled} onChange={(enabled) => change({ enabled })} labelledBy={id} disabled={disabled} />
      <select className="input conn__allow" aria-label={t('connect.mcp.permission', { tool: plain(tool.name) })} disabled={disabled || !tool.enabled}
        value={tool.allow ? 'allow' : 'ask'} onChange={(e) => change({ allow: e.target.value === 'allow' })}>
        <option value="ask">{t('connect.mcp.ask')}</option>
        <option value="allow">{t('connect.mcp.allow')}</option>
      </select>
    </div>
  </li>
}

type Pair = { key: number; name: string; value: string; stored: boolean }
let pairs = 0
const pairsOf = (names: string[]): Pair[] => names.map((name) => ({ key: ++pairs, name, value: '', stored: true }))

function ServerForm({ server, busy, error, onSave, onCancel }: {
  server?: Connection; busy: boolean; error?: string; onSave: (body: ConnectionInput) => void; onCancel: () => void
}) {
  const t = useT()
  const id = useId()
  const first = useRef<HTMLInputElement>(null)
  const [name, setName] = useState(server?.name ?? '')
  const [kind, setKind] = useState<Connection['kind']>(server?.kind ?? 'stdio')
  const [command, setCommand] = useState(server?.command ?? '')
  const [args, setArgs] = useState(server?.args.join('\n') ?? '')
  const [url, setUrl] = useState(server?.url ?? '')
  const [env, setEnv] = useState<Pair[]>(() => pairsOf(server?.env ?? []))
  const [headers, setHeaders] = useState<Pair[]>(() => pairsOf(server?.headers ?? []))
  useEffect(() => first.current?.focus(), [])
  const values = (list: Pair[]) => Object.fromEntries(list.filter((p) => p.name.trim()).map((p) => [p.name.trim(), p.stored && !p.value ? null : p.value]))
  const save = (e: FormEvent) => {
    e.preventDefault()
    // an empty line is no argument
    onSave({ name, kind, command, args: args.split('\n').map((a) => a.trim()).filter(Boolean), url, env: values(env), headers: values(headers) })
  }
  const field = (key: string, label: MessageKey, hint: MessageKey | null, control: (props: { id: string; 'aria-describedby'?: string }) => React.ReactNode) => <div className="conn__field">
    <label htmlFor={`${id}-${key}`}>{t(label)}</label>
    {control({ id: `${id}-${key}`, 'aria-describedby': hint ? `${id}-${key}-h` : undefined })}
    {hint && <p className="set-row__hint" id={`${id}-${key}-h`}>{t(hint)}</p>}
  </div>
  return <form className="conn conn--form" onSubmit={save} aria-label={server ? t('connect.mcp.editNamed', { name: plain(server.name) }) : t('connect.mcp.add')}>
    {field('name', 'connect.mcp.name', null, (p) => <input {...p} ref={first} className="input" value={name} maxLength={60} required onChange={(e) => setName(e.target.value)} />)}
    <fieldset className="conn__kind"><legend>{t('connect.mcp.kind')}</legend>
      {(['stdio', 'http'] as const).map((value) => <label key={value}><input type="radio" name={`${id}-kind`} checked={kind === value} onChange={() => setKind(value)} /> {t(`connect.mcp.kinds.${value}`)}</label>)}
    </fieldset>
    {kind === 'stdio' ? <>
      {field('command', 'connect.mcp.command', 'connect.mcp.commandHint', (p) => <input {...p} className="input" value={command} required spellCheck={false} autoCapitalize="off" autoComplete="off" onChange={(e) => setCommand(e.target.value)} />)}
      {field('args', 'connect.mcp.args', 'connect.mcp.argsHint', (p) => <textarea {...p} className="input conn__area" rows={3} value={args} spellCheck={false} onChange={(e) => setArgs(e.target.value)} />)}
      <Pairs title={t('connect.mcp.env')} hint={t('connect.mcp.envHint')} list={env} change={setEnv} />
    </> : <>
      {field('url', 'connect.mcp.url', 'connect.mcp.urlHint', (p) => <input {...p} className="input" type="url" value={url} required spellCheck={false} autoComplete="off" onChange={(e) => setUrl(e.target.value)} />)}
      <Pairs title={t('connect.mcp.headers')} hint={t('connect.mcp.envHint')} list={headers} change={setHeaders} />
    </>}
    {error && <ErrorNote>{error}</ErrorNote>}
    <FormButtons busy={busy} onCancel={onCancel} />
  </form>
}

function Pairs({ title, hint, list, change }: { title: string; hint: string; list: Pair[]; change: (list: Pair[]) => void }) {
  const t = useT()
  const set = (key: number, part: Partial<Pair>) => change(list.map((p) => (p.key === key ? { ...p, ...part } : p)))
  return <fieldset className="conn__pairs"><legend>{title}</legend>
    {list.map((p) => <div key={p.key} className="conn__pair">
      <input className="input" aria-label={t('connect.mcp.pairName')} placeholder={t('connect.mcp.pairName')} value={p.name} readOnly={p.stored} spellCheck={false} autoComplete="off" onChange={(e) => set(p.key, { name: e.target.value })} />
      <input className="input" type="password" autoComplete="off" aria-label={t('connect.mcp.pairValue', { name: p.name || '…' })} placeholder={p.stored ? t('connect.mcp.kept') : t('connect.mcp.value')} value={p.value} onChange={(e) => set(p.key, { value: e.target.value })} />
      <IconButton label={t('connect.mcp.pairRemove', { name: p.name || '…' })} onClick={() => change(list.filter((x) => x.key !== p.key))}><Trash2 {...icon} /></IconButton>
    </div>)}
    <button type="button" className="btn btn--ghost btn--xs" onClick={() => change([...list, { key: ++pairs, name: '', value: '', stored: false }])}><Plus {...icon} />{t('connect.mcp.pairAdd')}</button>
    <p className="set-row__hint">{hint}</p>
  </fieldset>
}

function PasteForm({ busy, error, onSave, onCancel }: { busy: boolean; error?: string; onSave: (text: string) => void; onCancel: () => void }) {
  const t = useT()
  const id = useId()
  const [text, setText] = useState('')
  const area = useRef<HTMLTextAreaElement>(null)
  useEffect(() => area.current?.focus(), [])
  return <form className="conn conn--form" onSubmit={(e) => { e.preventDefault(); onSave(text) }} aria-label={t('connect.mcp.paste')}>
    <div className="conn__field">
      <label htmlFor={id}>{t('connect.mcp.pasteLabel')}</label>
      <textarea id={id} ref={area} className="input conn__area" rows={8} required value={text} spellCheck={false} aria-describedby={`${id}-h`} onChange={(e) => setText(e.target.value)}
        placeholder={'{\n  "mcpServers": {\n    "files": { "command": "npx", "args": ["-y", "…"] }\n  }\n}'} />
      <p className="set-row__hint" id={`${id}-h`}>{t('connect.mcp.pasteHint')}</p>
    </div>
    {error && <ErrorNote>{error}</ErrorNote>}
    <FormButtons busy={busy} onCancel={onCancel} />
  </form>
}

function FormButtons({ busy, onCancel }: { busy: boolean; onCancel: () => void }) {
  const t = useT()
  return <div className="conn__buttons">
    <button type="submit" className="btn btn--primary btn--sm" disabled={busy}>{busy && <Spinner size={13} />}{t('connect.mcp.save')}</button>
    <button type="button" className="btn btn--ghost btn--sm" disabled={busy} onClick={onCancel}>{t('common.action.cancel')}</button>
  </div>
}
