import { PanelsTopLeft, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useT } from '../i18n'
import { useDraft } from '../lib/drafts'
import { useUndoable } from '../lib/undoable'
import { FIRST, TABS, TOOLS, type Tab, type Tool } from '../lib/workspaceTools'

export const DOCKS = ['leftDock', 'rightDock', 'stackDock'] as const
export type Dock = (typeof DOCKS)[number]
/** How the workspace is arranged. A saved one brings its area and tool along. */
export interface View { tab: Tab; tool?: Tool; split: number; dock: Dock; wide: boolean; expert: boolean }
type Layout = Partial<Pick<View, 'dock' | 'wide' | 'tool'>> & Omit<View, 'dock' | 'wide' | 'tool'> & { name: string }
const KEY = 'studio.layouts'

function savedLayouts(): Layout[] {
  try {
    const data = JSON.parse(localStorage.getItem(KEY) || '[]')
    return data.filter((v: Layout) => v && typeof v.name === 'string' && TABS.includes(v.tab) &&
      Number.isInteger(v.split) && v.split >= 36 && v.split <= 64 && typeof v.expert === 'boolean').slice(0, 20)
  } catch { return [] }
}

/** Where the columns stand, how wide the window is, and layouts to come back to. A small panel behind one button. */
export function WorkspaceView({ view, apply, busy, fail }: { view: View; apply: (view: View) => void; busy: boolean; fail: (error: unknown) => void }) {
  const t = useT()
  const undoable = useUndoable()
  const box = useRef<HTMLDetailsElement>(null)
  const [open, setOpen] = useState(false)
  const [name, setName] = useDraft('work.layout')
  const [layouts, setLayouts] = useState(savedLayouts)
  const trimmed = name.trim()
  useEffect(() => {
    if (!open) return
    const outside = (event: PointerEvent) => { if (!box.current?.contains(event.target as Node) && box.current) box.current.open = false }
    document.addEventListener('pointerdown', outside)
    return () => document.removeEventListener('pointerdown', outside)
  }, [open])
  function store(next: Layout[]) {
    try { localStorage.setItem(KEY, JSON.stringify(next)); setLayouts(next) }
    catch (e) { fail(e) }
  }
  function keep() {
    const old = layouts.find(v => v.name === trimmed)
    const put = (v: Layout) => store([v, ...savedLayouts().filter(item => item.name !== trimmed)])
    put({ ...view, name: trimmed })
    if (old) undoable('replaced', trimmed, () => put(old))
  }
  function drop(old: Layout) {
    store(layouts.filter(item => item !== old))
    box.current?.querySelector<HTMLElement>('summary')?.focus()
    undoable('gone', old.name, () => store([old, ...savedLayouts().filter(item => item.name !== old.name)]))
  }
  return <details className="studio-layouts" ref={box} onToggle={event => setOpen(event.currentTarget.open)} onKeyDown={event => {
    if (event.key !== 'Escape' || !box.current?.open) return
    event.preventDefault(); event.stopPropagation()
    box.current.open = false
    box.current.querySelector<HTMLElement>('summary')?.focus()
  }}>
    <summary className="icon-btn" aria-label={t('work.shell.view')} title={t('work.shell.view')}><PanelsTopLeft size={18} strokeWidth={1.75} aria-hidden /></summary>
    <fieldset disabled={busy} className="studio-layouts__panel pop">
      <legend>{t('work.shell.view')}</legend>
      <label>{t('models.workspace.dock')} <select value={view.dock} onChange={event => apply({ ...view, dock: event.target.value as Dock })}>
        {DOCKS.map(key => <option key={key} value={key}>{t(`models.workspace.${key}`)}</option>)}
      </select></label>
      <label><input type="checkbox" checked={view.wide} onChange={event => apply({ ...view, wide: event.target.checked })} /> {t('models.workspace.wideDock')}</label>
      <button type="button" className="btn btn--secondary btn--sm" onClick={() => window.dispatchEvent(new Event('studio:dockAll'))}>{t('models.workspace.toolReset')}</button>
      <div className="studio-layouts__own">
        <strong>{t('models.workspace.layouts')}</strong>
        {layouts.map(v => <div key={v.name} className="tool-row">
          <button type="button" className="btn btn--secondary btn--sm" onClick={() => {
            const area = v.tab === 'overview' ? undefined : v.tab
            const tool = v.tool && area && (TOOLS[area] as readonly Tool[]).includes(v.tool) ? v.tool : area && FIRST[area]
            apply({ ...v, tool, dock: v.dock || 'leftDock', wide: !!v.wide })
            setName(v.name)
          }}>{v.name}</button>
          <button type="button" className="icon-btn" aria-label={t('models.library.remove') + ' ' + v.name} onClick={() => drop(v)}><X size={14} aria-hidden /></button>
        </div>)}
        <div className="tool-row">
          <input type="text" aria-label={t('models.workspace.layoutName')} maxLength={50} placeholder={t('models.workspace.layoutName')} value={name} onChange={event => setName(event.target.value)} />
          <button type="button" className="btn btn--secondary btn--sm" disabled={!trimmed || layouts.length >= 20 && !layouts.some(v => v.name === trimmed)} onClick={keep}>{t('models.workspace.saveLayout')}</button>
        </div>
      </div>
    </fieldset>
  </details>
}
