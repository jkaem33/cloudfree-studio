import { SlidersHorizontal } from 'lucide-react'
import { useId, type ReactNode } from 'react'
import { useT, type MessageKey } from '../i18n'
import type { Tool } from '../lib/workspaceTools'

/** Every tool of the workspace begins the same way: what it is called and, in a sentence, how to begin. */
export function ToolHead({ tool, children }: { tool: Exclude<Tool, 'clip' | 'folder' | 'diff' | 'code' | 'learn'>; children?: ReactNode }) {
  const t = useT()
  return <header className="tool-head">
    <h3>{t(`work.tool.${tool}.name`)}</h3>
    <p>{t(`work.tool.${tool}.how`)}</p>
    {children}
  </header>
}

/** What only some people need. `state`: what is set in there, so that nothing folded works in secret. */
export function More({ children, state, title = 'work.shell.more', open, onToggle }: {
  children: ReactNode; state?: string; title?: MessageKey; open?: boolean; onToggle?: (open: boolean) => void
}) {
  const t = useT()
  return <details className="tool-more" open={open} onToggle={event => { if (event.target === event.currentTarget) onToggle?.(event.currentTarget.open) }}>
    <summary><SlidersHorizontal size={15} strokeWidth={1.75} aria-hidden /><span>{t(title)}{state && <span className="tool-more__state"> · {state}</span>}</span></summary>
    <div className="tool-more__body">{children}</div>
  </details>
}

/** The main button of a tool and, while it cannot run, the reason beside it. */
export function Go({ label, why, disabled, onClick, children }: {
  label: string; why?: ReactNode; disabled?: boolean; onClick: () => void; children?: ReactNode
}) {
  const id = useId()
  return <div className="tool-go">
    <button type="button" className="btn btn--primary" disabled={disabled || !!why} aria-describedby={why ? id : undefined} onClick={onClick}>{label}</button>
    {children}
    {why && <p className="tool-why" id={id}>{why}</p>}
  </div>
}
