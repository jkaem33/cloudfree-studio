import type { ReactNode } from 'react'
import { t as text, useT } from '../i18n'
import { named, node, type FlowNode, type NodeKind } from '../lib/flow'
import { FlowMap } from './FlowMap'
import { OnlyIf } from './OnlyIf'
import { readStep } from './StepList'
import { More } from './ToolPane'

const step = (id: number) => text('work.steps.step', { n: id })
const uses = (n: FlowNode) => text('work.flow.uses', { what: n.parents.length ? n.parents.map(step).join(' + ') : text('work.input.text') })
/** What is special about a step, in words. */
const special = (n: FlowNode) => [n.condition.trim() && text(n.invert ? 'work.flow.unless' : 'work.flow.onlyIf', { text: n.condition.trim() }),
  n.repeat > 1 && text('work.flow.rounds', { count: n.repeat }), n.output && text(`models.workspace.tool_${n.output}`)].filter(Boolean).join(' · ')
const written = (kind: NodeKind) => ['infer', 'team', 'substitute'].includes(kind)

/** The steps of a workflow to read: what each does, what it works with, and when. */
export function FlowWords({ nodes }: { nodes: FlowNode[] }) {
  const t = useT()
  return <ol className="flow-words">{nodes.map(n => <li key={n.id} value={n.id}>
    {n.kind !== 'infer' && <strong>{t(`models.workspace.${n.kind}`)}</strong>}
    {written(n.kind) && <p>{n.instruction}</p>}
    <p className="tool-note">{[uses(n), special(n)].filter(Boolean).join(' · ')}</p>
  </li>)}</ol>
}

/** The same for the steps that stand one below the other. */
export function StepWords({ steps }: { steps: string[] }) {
  const t = useT()
  return <ol className="flow-words">{steps.map((row, i) => {
    const step = readStep(row)
    return <li key={i}><p>{step.text}</p>{step.word && <p className="tool-note">{t(step.not ? 'work.flow.unless' : 'work.flow.onlyIf', { text: step.word })}</p>}</li>
  })}</ol>
}

/** The steps of a workflow to change: the map and a card for each. */
export function FlowNodes({ nodes, set, scheduled = false, children }: {
  nodes: FlowNode[]
  set: (nodes: FlowNode[]) => void
  /** Runs by itself: only what needs nobody there. */
  scheduled?: boolean
  /** What stands below a step, for example its result. */
  children?: (n: FlowNode) => ReactNode
}) {
  const t = useT()
  const kinds: NodeKind[] = scheduled ? ['infer', 'unique', 'sortLines', 'mergeText', 'substitute'] : ['infer', 'team', 'unique', 'sortLines', 'mergeText', 'substitute']
  return <>
    {nodes.length > 1 && <FlowMap nodes={nodes} set={set} />}
    {nodes.map((n, i) => {
      const patch = (changes: Partial<FlowNode>) => set(nodes.map(v => v === n ? { ...v, ...changes } : v))
      const inUse = nodes.some(v => v.parents.includes(n.id) || named(v).includes(n.id))
      return <section className="flow-node" key={n.id} aria-label={step(n.id)}>
        <div className="tool-row">
          <strong>{step(n.id)}</strong>
          <span className="tool-note">{uses(n)}</span>
          <button type="button" disabled={nodes.length === 1 || inUse} title={inUse ? t('work.flow.inUse') : undefined}
            className="btn btn--ghost btn--sm" onClick={() => set(nodes.filter(v => v !== n))}>{t('models.library.remove')}</button>
        </div>
        <select aria-label={step(n.id)} value={n.kind} onChange={e => patch({ kind: e.target.value as NodeKind })}>
          {kinds.map(k => <option key={k} value={k}>{t(`models.workspace.${k}`)}</option>)}
        </select>
        {n.kind === 'team' && <p>{t('models.workspace.teamHint')}</p>}
        {written(n.kind) && <textarea rows={2} aria-label={t('work.flow.does', { n: n.id })} placeholder={t(n.kind === 'substitute' ? 'work.flow.templateExample' : 'work.steps.placeholder')}
          maxLength={4000} value={n.instruction} onChange={e => patch({ instruction: e.target.value })} />}
        {n.kind === 'substitute' && <p className="tool-note">{t('work.flow.templateHint')}</p>}
        <More title="work.flow.when" state={special(n)}>
          {i > 0 && <fieldset className="tool-group">
            <legend>{t('work.flow.from')}</legend>
            <div className="library-tools">
              {nodes.slice(0, i).map(p => <label key={p.id}><input type="checkbox" checked={n.parents.includes(p.id)}
                onChange={e => patch({ parents: e.target.checked ? [...n.parents, p.id] : n.parents.filter(id => id !== p.id) })} /> {step(p.id)}</label>)}
            </div>
          </fieldset>}
          <OnlyIf word={n.condition} not={n.invert} change={(condition, invert) => patch({ condition, invert })} hint={t('work.flow.onlyHint')} />
          <div>
            <label>{t('work.flow.repeat')} <select value={n.repeat} aria-describedby={`repeat-${n.id}`} onChange={e => patch({ repeat: +e.target.value })}>
              {[1, 2, 3, 4].map(v => <option key={v} value={v}>{v === 1 ? t('work.flow.once') : t('work.flow.times', { count: v })}</option>)}</select></label>
            <p id={`repeat-${n.id}`} className="tool-note">{t('work.flow.repeatHint')}</p>
          </div>
          {n.kind === 'infer' && <label>{t('work.flow.retries')} <select value={n.retries} onChange={e => patch({ retries: +e.target.value })}>
            {[0, 1, 2].map(v => <option key={v} value={v}>{v ? t('work.flow.times', { count: v }) : t('work.flow.never')}</option>)}</select></label>}
          {!scheduled && <label>{t('models.workspace.attachFlow')}
            <select value={n.output || ''} onChange={e => patch({ output: e.target.value as FlowNode['output'] || undefined })}>
              <option value="">{t('models.workspace.toolNone')}</option>
              {(['speech', 'draft', 'video', 'export'] as const).map(k => <option key={k} value={k}>{t(`models.workspace.tool_${k}`)}</option>)}
            </select>
          </label>}
        </More>
        {children?.(n)}
      </section>
    })}
    <button type="button" className="btn btn--ghost btn--sm step-list__add" disabled={nodes.length >= 16}
      onClick={() => set([...nodes, node(Math.max(...nodes.map(n => n.id)) + 1, [nodes.at(-1)!.id])])}>+ {t('models.workspace.step')}</button>
  </>
}
