import { useEffect, useMemo, useRef, useState } from 'react'
import { RotateCw, Square } from 'lucide-react'
import { useT } from '../i18n'
import { readMessage, RUN_PAGE, RUN_SANDBOX, runDocument, type OtherFile, type RunMessage } from '../lib/htmlRun'
import './html-run.css'

/**
 * A page of the model, running with its scripts. Only after a click of the person, because a model wrote the code.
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
  const [round, setRound] = useState(0)
  const [said, say] = useState<RunMessage | null>(null)
  const frame = useRef<HTMLIFrameElement>(null)
  const { page, missing } = useMemo(() => runDocument(code, others), [code, others])
  useEffect(() => {
    const listen = (e: MessageEvent) => {
      const inside = frame.current?.contentWindow
      if (!inside || e.source !== inside) return
      const message = readMessage(e.data)
      if (message?.preview === 'ready') inside.postMessage(page, '*') // it has no origin that could be named
      else if (message) say(message)
    }
    window.addEventListener('message', listen)
    return () => window.removeEventListener('message', listen)
  }, [page])
  const again = () => { onAgain?.(); say(null); setRound(n => n + 1) }
  return <div className="html-run">
    <Frame key={round} page={page} ref={frame} title={t('agent.run.frame')} />
    <div className="html-run__bar">
      <span role="status">{said ? t(`agent.run.${said.preview as 'error' | 'alert' | 'link' | 'loop'}`, { text: said.text ?? '' }) : t('agent.run.sealed')}</span>
      {onError && said?.preview === 'error' && <button type="button" className="btn btn--ghost btn--sm" onClick={() => onError(said.text ?? '')}>{t('agent.run.fix')}</button>}
      <button type="button" className="btn btn--ghost btn--sm" onClick={again}><RotateCw size={14} aria-hidden /> {t('agent.run.again')}</button>
      <button type="button" className="btn btn--secondary btn--sm" onClick={onStop}><Square size={14} aria-hidden /> {t('agent.run.stop')}</button>
    </div>
    {missing.length > 0 && <p className="html-run__missing">{t('agent.run.missing', { files: missing.slice(0, 5).join(', ') })}</p>}
  </div>
}

/** A new code is a new frame: nothing of the old page goes on. */
function Frame({ page, title, ref }: { page: string; title: string; ref: React.Ref<HTMLIFrameElement> }) {
  return <iframe key={page} ref={ref} className="html-run__frame" title={title} sandbox={RUN_SANDBOX} src={RUN_PAGE} referrerPolicy="no-referrer" />
}
