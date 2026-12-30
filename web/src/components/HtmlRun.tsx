import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import { RotateCw, Square } from 'lucide-react'
import { useT } from '../i18n'
import { HIDDEN_ERROR, MAX_MESSAGES, readMessage, RUN_PAGE, RUN_SANDBOX, runDocument, type OtherFile, type RunMessage } from '../lib/htmlRun'
import './html-run.css'

/** A page that leaves its frame sooner after its start would only go on doing so. */
const RESTLESS_MS = 1000

/**
 * A page of the model, running with its scripts. Only after a click of the person, because a model wrote the code:
 * what runs is what stood there at the click, and other code that takes its place waits for the next one.
 * Closing takes the frame away, and with it everything that runs in there.
 */
export function HtmlRun({ code, others, onStop, onAgain, onError }: {
  code: string
  others?: OtherFile[]
  onStop: () => void
  /** Before it starts again: an editor hands over what is in it now. */
  onAgain?: () => void
  /** An error of the page, for "let the model fix it". */
  onError?: (text: string) => void
}) {
  const t = useT()
  const [run, begin] = useState({ round: 0, code, others })
  const [taking, take] = useState(false)
  const [said, say] = useState<RunMessage | null>(null)
  /** Studio stopped a loop. That stays: without it nobody knows why the page stands still. */
  const [looped, loop] = useState(false)
  /** Why Studio took the frame away. */
  const [ended, end] = useState<'flood' | 'restless' | null>(null)
  if (taking) {
    // in the render after the click, because an editor hands over its text in `onAgain`
    take(false)
    begin({ round: run.round + 1, code, others })
    say(null)
    loop(false)
    end(null)
  }
  const frame = useRef<HTMLIFrameElement>(null)
  const name = `${useId()}${run.round}`
  const refocus = useRef(false)
  const { page, missing } = useMemo(() => runDocument(run.code, run.others), [run.code, run.others])
  useEffect(() => {
    if (refocus.current) frame.current?.focus()
    refocus.current = false
    let handed = 0, since = 0, count = 0
    const listen = (e: MessageEvent) => {
      const inside = frame.current?.contentWindow
      const message = readMessage(e.data)
      if (!inside || !(e.source ? e.source === inside : message?.preview === 'gone' && message.from === name)) return
      const now = Date.now()
      if (now - since > 1000) [since, count] = [now, 0]
      // at once: thousands more may wait in the queue, and without the frame they are nobody's
      if (++count > MAX_MESSAGES) return flushSync(() => end('flood'))
      if (!message) return
      if (message.preview === 'ready' && !handed) {
        handed = now
        inside.postMessage(page, '*') // it has no origin that could be named
      } else if (message.preview === 'loop') {
        loop(true)
        say(null)
      } else if (message.preview !== 'ready' && message.preview !== 'gone') say(message)
      else if (now - handed < RESTLESS_MS) end('restless')
      else {
        // `location.reload()`, for many games the way to a new round: the server gives the empty page only to Studio
        refocus.current = document.activeElement === frame.current
        say({ preview: 'gone' })
        loop(false)
        begin(old => ({ ...old, round: old.round + 1 }))
      }
    }
    window.addEventListener('message', listen)
    return () => window.removeEventListener('message', listen)
  }, [page, name])
  const again = () => { onAgain?.(); take(true) }
  const latest = !said ? '' : said.preview === 'error' && said.text === HIDDEN_ERROR ? t('agent.run.hidden')
    : t(`agent.run.${said.preview as Exclude<RunMessage['preview'], 'ready'>}`, { text: said.text ?? '' })
  const state = ended ? t(`agent.run.${ended}`) : [looped && t('agent.run.loop'), latest].filter(Boolean).join(' ') || t('agent.run.sealed')
  return <div className="html-run" data-ended={ended ? '' : undefined}>
    {!ended && <iframe key={run.round} ref={frame} name={name} className="html-run__frame" title={t('agent.run.frame')} sandbox={RUN_SANDBOX} src={RUN_PAGE} referrerPolicy="no-referrer" />}
    <div className="html-run__bar">
      <span role="status">{state}{code !== run.code && ' ' + t('agent.run.changed')}</span>
      {onError && !ended && said?.preview === 'error' && <button type="button" className="btn btn--ghost btn--sm" onClick={() => onError(said.text ?? '')}>{t('agent.run.fix')}</button>}
      <button type="button" className="btn btn--ghost btn--sm" onClick={again}><RotateCw size={14} aria-hidden /> {t('agent.run.again')}</button>
      <button type="button" className="btn btn--secondary btn--sm" onClick={onStop}><Square size={14} aria-hidden /> {t('agent.run.stop')}</button>
    </div>
    {missing.length > 0 && <p className="html-run__missing">{t('agent.run.missing', { files: missing.slice(0, 5).join(', ') })}</p>}
  </div>
}
