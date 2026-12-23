/**
 * The live events of the server (`/api/events`), with one connection for all windows of a browser.
 *
 * A browser allows six connections to the server for all windows together, and this one never ends.
 * With one per window none was left from the fourth window on while an answer was written: Stop had to
 * wait for its end. So one window holds the connection and hands every event on to the others. When it
 * is closed, the next one takes over. A window that hears nothing for a long time takes over by force.
 *
 * Used like an EventSource. Without locks or channels (an old browser) every window has its own one.
 */
const NAME = 'studio-events'
const PATH = '/api/events'
/** Hidden windows may run a timer only once a minute. */
const ALIVE_MS = 20_000
const SILENT_MS = 150_000
const RETRY_MS = 1000

type Message = { type: 'open' | 'error' | 'ask' } | { type: 'alive'; open: boolean } | { type: 'event'; name: string; data: string }
type Listener = (event: { data: string }) => void

export function openEvents() {
  const listeners = new Map<string, Listener>()
  const shared = typeof BroadcastChannel !== 'undefined' && typeof navigator !== 'undefined' && !!navigator.locks
  const channel = shared ? new BroadcastChannel(NAME) : undefined
  const ended = new AbortController()
  let source: EventSource | undefined
  let release: (() => void) | undefined
  let open = false
  let heard = Date.now()
  const tell = (message: Message) => channel?.postMessage(message)

  const events = {
    /** Connected, or connected again: what happened in between is lost. */
    onopen: () => {},
    onerror: () => {},
    addEventListener(name: string, listener: Listener) {
      listeners.set(name, listener)
    },
    close() {
      ended.abort()
      clearInterval(timer)
      disconnect()
      channel?.close()
    },
  }
  const opened = () => {
    open = true
    events.onopen()
  }
  const failed = () => {
    open = false
    events.onerror()
  }
  function connect() {
    const own = new EventSource(PATH, { withCredentials: true })
    source = own
    own.onopen = () => {
      opened()
      tell({ type: 'open' })
    }
    own.onerror = () => {
      failed()
      tell({ type: 'error' })
    }
    for (const [name, listener] of listeners)
      own.addEventListener(name, (event) => {
        const { data } = event as MessageEvent<string>
        listener({ data })
        tell({ type: 'event', name, data })
      })
  }
  function disconnect() {
    source?.close()
    source = undefined
    release?.()
    release = undefined
  }
  /** Waits until no other window has the connection, or takes it away from one that went silent. */
  function lead(steal = false) {
    navigator.locks
      .request(NAME, steal ? { steal } : { signal: ended.signal }, () => {
        if (ended.signal.aborted) return
        return new Promise<void>((done) => {
          release = done
          connect()
        })
      })
      .catch(() => {
        // Closed, or another window took over because this one was asleep: wait again
        if (ended.signal.aborted) return
        disconnect()
        heard = Date.now()
        // Never at once: a page that is being left gets no lock any more. Asking again without a pause
        // keeps it busy for ever, and the page that should follow (Reload) never comes.
        setTimeout(() => { if (!ended.signal.aborted) lead() }, RETRY_MS)
      })
  }
  const timer = channel && setInterval(() => {
    if (source) tell({ type: 'alive', open })
    else if (Date.now() - heard > SILENT_MS && document.visibilityState === 'visible') {
      heard = Date.now()
      lead(true)
    }
  }, ALIVE_MS)

  if (channel) {
    channel.onmessage = ({ data }: MessageEvent<Message>) => {
      if (data.type === 'ask') {
        if (source) tell({ type: 'alive', open })
        return
      }
      heard = Date.now()
      if (source) return
      if (data.type === 'event') listeners.get(data.name)?.({ data: data.data })
      else if (data.type === 'open' || data.type === 'alive' && data.open && !open) opened()
      else if (data.type === 'error') failed()
    }
    tell({ type: 'ask' })
    lead()
  } else queueMicrotask(() => { if (!ended.signal.aborted) connect() })
  return events
}
