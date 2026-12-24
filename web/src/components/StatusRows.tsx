import { useId, useState } from 'react'
import { ChevronDown } from 'lucide-react'
import { useT } from '../i18n'
import { useStudio } from '../state/studio'
import { EngineSettings, engineTone } from './EngineSettings'
import { BetriebRow, operationsQuiet } from './Operations'
import { SecurityStatus, securityQuiet } from './SecurityStatus'

const KEY = 'studio.statusOpen'

/**
 * Image engine, operations and security: one line while all is well. A row that has something to say
 * shows itself, and so does a row whose card was opened from elsewhere (app.css, .status-rows).
 */
export function StatusRows() {
  const { status, connection } = useStudio()
  const tr = useT()
  const id = useId()
  const [open, setOpen] = useState(() => localStorage.getItem(KEY) === '1')
  const well = connection !== 'offline' && engineTone(status, connection) === 'ok' && operationsQuiet(status) && securityQuiet(status)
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
        <span className={well ? 'dot dot--ok' : 'dot dot--idle'} aria-hidden />
        <span className="status-rows__label">{well ? tr('shell.sidebar.allWell') : tr('shell.sidebar.status')}</span>
        <ChevronDown width={16} height={16} strokeWidth={1.75} aria-hidden />
      </button>
      <div id={id} className="status-rows__list">
        <EngineSettings />
        <BetriebRow />
        <SecurityStatus />
      </div>
    </div>
  )
}
