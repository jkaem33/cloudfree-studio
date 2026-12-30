import { useId, useState } from 'react'
import { ChevronDown } from 'lucide-react'
import { useT } from '../i18n'
import type { Status } from '../api/types'
import { useStudio } from '../state/studio'
import { EngineSettings, engineTone } from './EngineSettings'
import { BetriebRow, operationsQuiet } from './Operations'
import { SecurityStatus, securityQuiet } from './SecurityStatus'

const KEY = 'studio.statusOpen'

/** What the one line says while nothing is wrong: only what is true for this computer. */
function wellText(status: Status | null | undefined): 'shell.sidebar.allWell' | 'shell.sidebar.chatWell' | 'shell.sidebar.noChatModel' {
  if (status?.features?.chat?.reason === 'model_missing') return 'shell.sidebar.noChatModel'
  return status?.engine && !status.engine.ready ? 'shell.sidebar.chatWell' : 'shell.sidebar.allWell'
}

/**
 * Pictures, operations and security: one line while all is well. A row that has something to say
 * shows itself, and so does a row whose card was opened from elsewhere (app.css, .status-rows).
 * That pictures are not set up yet matters only where pictures and clips are made.
 */
export function StatusRows({ mode }: { mode: 'chat' | 'bild' | 'video' }) {
  const { status, connection } = useStudio()
  const tr = useT()
  const id = useId()
  const [open, setOpen] = useState(() => localStorage.getItem(KEY) === '1')
  const pictures = engineTone(status, connection)
  const matters = mode !== 'chat'
  const well = !!status && connection !== 'offline' && (pictures === 'ok' || !matters) && operationsQuiet(status) && securityQuiet(status)
  const text = wellText(status)
  const toggle = () => {
    try {
      localStorage.setItem(KEY, open ? '0' : '1')
    } catch {
      /* only this window remembers it then */
    }
    setOpen(!open)
  }
  return (
    <div className="status-rows" data-open={open || undefined}>
      <button type="button" className="sys sys--button sys--nav status-rows__head" aria-expanded={open} aria-controls={id} onClick={toggle}>
        <span className={well && text !== 'shell.sidebar.noChatModel' ? 'dot dot--ok' : 'dot dot--idle'} aria-hidden />
        <span className="status-rows__label">{tr(well ? text : 'shell.sidebar.status')}</span>
        <ChevronDown width={16} height={16} strokeWidth={1.75} aria-hidden />
      </button>
      <div id={id} className="status-rows__list">
        <EngineSettings quiet={!matters} />
        <BetriebRow />
        <SecurityStatus />
      </div>
    </div>
  )
}
