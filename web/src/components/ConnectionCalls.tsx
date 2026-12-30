import { Fragment, useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { Ban, Check, ChevronDown, CircleAlert, Clock, Plug, Square } from 'lucide-react'
import { useT } from '../i18n'
import { callOpen, connectionsApi, plain, setDraftConnections, draftConnections, type ChatConnection, type ConnectionCall } from '../lib/connections'
import { useFolded } from '../lib/chatView'
import { decimal, integer } from '../lib/format'
import { notifyChat, studioInBackground } from '../lib/notify'
import { errorText, useStudio } from '../state/studio'
import { MenuButton } from './ChatExtras'
import { ErrorNote, Spinner, cx, useAnnounce, useToast } from './ui'
import { openSettingsAt } from '../state/more'
import './connections.css'

const ICONS = { done: Check, failed: CircleAlert, denied: Ban, expired: Clock, stopped: Square }

/** The calls of connected programs in an answer: those that wait or run stand out, the others are one line to open. */
export function ConnectionCalls({ calls }: { calls?: ConnectionCall[] }) {
  if (!calls?.length) return null
  // Each of these changes can move the cards below it
  const layout = calls.map((call) => `${call.id}${call.state}${call.unasked}`).join()
  return <div className="calls">{calls.map((call) => callOpen(call) ? <OpenCall key={call.id} call={call} layout={layout} /> : <PastCall key={call.id} call={call} />)}</div>
}

/** So long a click on "Allow once" does nothing after a card came or moved: it was meant for what stood there before. */
const SETTLE_MS = 500
/** A value up to this size stands on the card as a whole. A longer one is opened before it can be allowed. */
const SHORT = { lines: 30, characters: 1500 }
const isLong = (text: string) => text.length > SHORT.characters || text.split('\n').length > SHORT.lines

const shownValue = (value: unknown) => plain(typeof value === 'string' ? value : JSON.stringify(value, null, 2))

const toolName = (call: ConnectionCall) => plain(call.title && call.title !== call.tool ? `${call.title} (${call.tool})` : call.tool)

function Arguments({ call }: { call: ConnectionCall }) {
  const t = useT()
  const rows = Object.entries(call.arguments ?? {})
  if (!rows.length) return <p className="call__none">{t('connect.calls.noArguments')}</p>
  return <dl className="call__args">
    {rows.map(([name, value]) => <div key={name}>
      <dt translate="no"><Lines text={plain(name)} /></dt>
      <dd translate="no"><pre tabIndex={0}>{shownValue(value)}</pre></dd>
    </div>)}
  </dl>
}

/** Long stretches of nothing say how long they are: nobody scrolls past them to what comes after. */
export function Lines({ text }: { text: string }) {
  const t = useT()
  // five empty lines, or a hundred blanks of any kind, also mixed with line breaks
  const parts = text.split(/(\n(?:[^\S\n]*\n){5,}|\s{100,})/)
  return parts.map((part, i) => {
    if (i % 2 === 0) return part
    const lines = part.split('\n').length - 2
    const blanks = part.length - lines - 1
    return <Fragment key={i}>{'\n'}<span className="call__gap" translate="yes">
      {lines >= 5 && blanks < 100 ? t('connect.calls.emptyLines', { count: lines }) : t('connect.calls.blanks', { count: part.length })}</span>{'\n'}</Fragment>
  })
}

/** What goes along with a call that waits. Nothing of it hides in a box that scrolls: a long value says how long it is and is opened with a button. */
function WaitingArguments({ call, seen, onSeen }: { call: ConnectionCall; seen: string[]; onSeen: (name: string) => void }) {
  const t = useT()
  const id = useId()
  const [open, setOpen] = useState<Record<string, boolean>>({})
  const rows = Object.entries(call.arguments ?? {})
  if (!rows.length) return <p className="call__none">{t('connect.calls.noArguments')}</p>
  return <dl className="call__args call__args--whole">
    {rows.map(([name, value], i) => {
      const text = shownValue(value)
      const long = isLong(text)
      const whole = !long || !!open[name]
      return <div key={name}>
        <dt translate="no"><Lines text={plain(name)} /></dt>
        <dd>
          {long && <button type="button" className={cx('btn btn--sm', seen.includes(name) ? 'btn--ghost' : 'btn--secondary')} aria-expanded={whole} aria-controls={`${id}-${i}`}
            onClick={() => { setOpen({ ...open, [name]: !whole }); onSeen(name) }}>
            {whole ? t('connect.calls.showLess') : t('connect.calls.showAll', { name: plain(name), n: integer(text.length) })}</button>}
          <pre id={`${id}-${i}`} tabIndex={0} translate="no">{whole ? <Lines text={text} />
            : <>{text.split('\n').slice(0, 6).join('\n').slice(0, 400)}{'\n'}<span className="call__gap" translate="yes">{t('connect.calls.goesOn')}</span></>}</pre>
        </dd>
      </div>
    })}
  </dl>
}

function OpenCall({ call, layout }: { call: ConnectionCall; layout: string }) {
  const t = useT()
  const id = useId()
  const announce = useAnnounce()
  const card = useRef<HTMLElement>(null)
  const [sent, setSent] = useState<boolean>()
  const [error, setError] = useState<string>()
  const [seen, setSeen] = useState<string[]>([])
  const settled = useRef(0)
  const waiting = call.state === 'waiting'
  const asks = waiting && !call.unasked
  const question = t('connect.calls.wants', { server: plain(call.server_name), tool: toolName(call) })
  const unseen = asks && Object.entries(call.arguments ?? {}).some(([name, value]) => isLong(shownValue(value)) && !seen.includes(name))

  useLayoutEffect(() => { settled.current = performance.now() + SETTLE_MS }, [layout])
  useEffect(() => {
    if (!asks) return
    card.current?.scrollIntoView?.({ block: 'nearest' })
    announce(`${question} ${t('connect.calls.decide')}`)
    // the text of a notification names nothing from the chat
    if (studioInBackground()) notifyChat(t('connect.calls.notifyTitle'), t('connect.calls.notifyBody'), { tag: 'studio-call' })
    // once per card
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [asks])

  const answer = async (allow: boolean) => {
    setSent(allow)
    setError(undefined)
    try {
      await connectionsApi.answer(call.chat_id ?? '', call.id, allow)
    } catch (err) {
      setSent(undefined)
      setError(errorText(err))
    }
  }
  return <section ref={card} className={cx('call call--open', asks && 'call--asks')} aria-labelledby={`${id}-t`}>
    <h3 className="call__title" id={`${id}-t`}>
      {asks ? <Plug width={15} height={15} strokeWidth={1.75} aria-hidden /> : <Spinner size={14} />}
      <span>{asks ? <Lines text={question} /> : t('connect.calls.runs', { server: plain(call.server_name), tool: toolName(call) })}</span>
    </h3>
    {asks ? <WaitingArguments call={call} seen={seen} onSeen={(name) => setSeen((before) => [...before, name])} /> : <Arguments call={call} />}
    {asks && <>
      {unseen && <p className="call__hint" id={`${id}-u`}>{t('connect.calls.openFirst')}</p>}
      <div className="call__buttons">
        {/* the second click of a double click is not a decision about this card */}
        <button type="button" className="btn btn--primary btn--sm" disabled={sent !== undefined || unseen} aria-describedby={unseen ? `${id}-t ${id}-u` : `${id}-t`}
          onClick={(e) => { if (e.detail < 2 && performance.now() >= settled.current) void answer(true) }}>
          {sent === true && <Spinner size={13} />}{t('connect.calls.allow')}</button>
        <button type="button" className="btn btn--secondary btn--sm" disabled={sent !== undefined} aria-describedby={`${id}-t`} onClick={() => void answer(false)}>{t('connect.calls.deny')}</button>
      </div>
      <p className="call__hint">{t('connect.calls.hint')}</p>
    </>}
    {error && <ErrorNote>{error}</ErrorNote>}
  </section>
}

function PastCall({ call }: { call: ConnectionCall }) {
  const t = useT()
  const [open, setOpen] = useFolded()
  const Icon = ICONS[call.state as keyof typeof ICONS] ?? CircleAlert
  // closed: what was done in words; open: also the name the program itself uses
  const named = !!call.title && call.title !== call.tool
  return <details open={open} onToggle={(e) => setOpen(e.currentTarget.open)} className={cx('call', call.state === 'failed' && 'call--failed')}>
    <summary>
      <Icon width={13} height={13} strokeWidth={2} aria-hidden />
      <span>
        <span translate="no">{plain(call.server_name) || '?'} · {plain(named ? call.title! : call.tool)}</span>
        {' '}<span className="call__state">{t(`connect.calls.state.${call.state as keyof typeof ICONS}`)}
          {call.seconds != null && call.state === 'done' ? ` · ${t('common.unit.seconds', { n: decimal(call.seconds) })}` : ''}</span>
      </span>
    </summary>
    {named && <p className="call__none" translate="no">{plain(call.tool)}</p>}
    <Arguments call={call} />
    {call.unasked && <p className="call__hint">{t('connect.calls.unasked')}</p>}
    {call.result && <>
      <h4 className="call__sub">{t(call.state === 'done' ? 'connect.calls.result' : 'connect.calls.reason')}</h4>
      <pre className="call__result" tabIndex={0} translate="no">{plain(call.result)}</pre>
    </>}
  </details>
}

/** Beside the message field: which programs this chat may ask. Shown only once a program is connected. */
export function ConnectionsChip({ chatId, disabled }: { chatId: string | null; disabled?: boolean }) {
  const t = useT()
  const toast = useToast()
  const { status } = useStudio()
  const [list, setList] = useState<ChatConnection[]>([])
  const there = status?.connections?.enabled ? status.connections.servers : 0
  useEffect(() => {
    if (!there) return
    let gone = false
    const load = chatId ? connectionsApi.chat(chatId).then((r) => r.servers)
      : connectionsApi.view().then((v) => v.servers.map((s) => ({ id: s.id, name: s.name, on: draftConnections().includes(s.id), tools: s.tools.filter((x) => x.enabled).length, seen: !!s.seen_at })))
    load.then((servers) => { if (!gone) setList(servers) }, () => { if (!gone) setList([]) })
    return () => { gone = true }
  }, [chatId, there])
  if (!there || !list.length) return null

  const chosen = list.filter((s) => s.on)
  const toggle = async (one: ChatConnection) => {
    const ids = list.filter((s) => (s.id === one.id ? !s.on : s.on)).map((s) => s.id)
    if (!chatId) {
      setDraftConnections(ids)
      setList(list.map((s) => ({ ...s, on: ids.includes(s.id) })))
      return
    }
    try {
      setList((await connectionsApi.choose(chatId, ids)).servers)
    } catch (err) {
      toast(errorText(err), 'error')
    }
  }
  const label = chosen.length ? t('connect.calls.chipOn', { names: chosen.map((s) => plain(s.name)).join(', ') }) : t('connect.calls.chipOff')
  return <MenuButton label={label} className={cx('chip chip--menu', chosen.length > 0 && 'is-on')} placement="up" multi disabled={disabled} items={[
    { key: 'title', label: t('connect.calls.menu'), heading: true, onSelect: () => {} },
    ...list.map((s) => ({ key: s.id, label: plain(s.name), checked: s.on, disabled: !s.seen && !s.on, hint: s.seen ? t('connect.calls.tools', { count: s.tools }) : t('connect.calls.unseen'),
      onSelect: () => void toggle(s) })),
    { key: 'settings', label: t('connect.calls.settings'), icon: <Plug width={14} height={14} strokeWidth={1.75} aria-hidden />, separated: true,
      onSelect: () => openSettingsAt(t('connect.mcp.title')) },
  ]}>
    <Plug width={15} height={15} strokeWidth={1.75} aria-hidden />
    <span className="chip-label">{chosen.length === 1 ? plain(chosen[0].name) : chosen.length ? t('connect.calls.chip', { count: chosen.length }) : t('connect.calls.name')}</span>
    <ChevronDown width={13} height={13} aria-hidden className="chip__chev" />
  </MenuButton>
}
