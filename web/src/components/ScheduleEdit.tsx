import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useT } from '../i18n'
import type { FlowNode } from '../lib/flow'
import type { Choice } from '../lib/modelChoice'
import type { Scheduled } from '../lib/schedules'
import { ask, useUnsaved } from '../lib/unsaved'
import { FlowNodes } from './FlowNodes'
import { draftOfSchedule, pickedFolders, scheduleBody, ScheduleForm, scheduleGap, ScheduleSource, type ScheduleDraft } from './ScheduleForm'
import { StepList } from './StepList'
import type { StepOptions } from './StepSettings'
import { Go } from './ToolPane'
import { WorkText, type Put } from './WorkText'

/** What the workspace lends to a schedule that is being changed. */
export interface ScheduleTools {
  /** Folders may be used (not in Enterprise). */
  files: boolean
  listen: boolean
  /** Reads files into the text. */
  take: (files: File[], put: Put) => void
  /** The name of a model as the chat shows it. */
  nameOf: (id: string) => string
  /** Is it still here? */
  installed: (id: string) => boolean
  /** The model a rule picks for this work, undefined: the one that is chosen in the chat. */
  pick: (options: StepOptions, complex: boolean) => string | undefined
  settings: (options: StepOptions, change: (part: Partial<StepOptions>) => void, more: { model?: string; kept?: string }) => ReactNode
}

interface Entered { name: string; text: string; steps: string; nodes: FlowNode[] | null; options: StepOptions; plan: ScheduleDraft }

/** A schedule with everything it consists of, to change. Its results stay. */
export function EditSchedule({ item, gone, tools, busy, error, save, close }: {
  item: Scheduled
  /** It was removed meanwhile: what is entered here can only become a new one. */
  gone: boolean
  tools: ScheduleTools
  busy: boolean
  /** Why the server did not take the last change. */
  error: string
  save: (body: object) => Promise<boolean>
  close: () => void
}) {
  const t = useT()
  const box = useRef<HTMLDivElement>(null)
  // a model that is gone cannot be kept: the chosen one works from now on, and the page says so
  const [lost] = useState(() => !!item.model && !tools.installed(item.model))
  const [before] = useState<Entered>(() => ({ name: item.name, text: item.text, steps: item.steps.join('\n'), nodes: item.graph ?? null, plan: draftOfSchedule(item, tools.files),
    options: { profile: item.profile, knowledge: item.knowledge, folders: item.folders ?? undefined, choice: (item.model && !lost ? 'kept' : 'manual') as Choice, selection: [], rounds: 3 } }))
  const [now, set] = useState(before)
  const change = (part: Partial<Entered>) => set(old => ({ ...old, ...part }))
  const { name, nodes, options, plan } = now
  const steps = now.steps.split('\n').map(s => s.trim()).filter(Boolean)
  const changed = JSON.stringify(now) !== JSON.stringify(before)
  useUnsaved(changed)
  const model = options.choice === 'kept' ? item.model! : tools.pick(options, options.knowledge || steps.length > 1 || now.text.length > 2000 || plan.fresh || plan.kind === 'file')
  const { profile, knowledge, folders } = options
  const work = { name: name.trim(), text: now.text, steps, nodes, profile, knowledge, folders, model }
  const missing = scheduleGap(work, plan, gone ? null : before.plan.once)
  useEffect(() => box.current?.querySelector<HTMLInputElement>('input')?.focus(), [])
  const put: Put = next => set(old => ({ ...old, text: next(old.text) }))
  return <div ref={box} className="schedule-edit tool-form">
    <h5>{t('work.schedule.edit', { name: item.name })}</h5>
    {gone ? <p role="alert">{t('work.schedule.gone')}</p> : item.running && <p>{t('work.schedule.editRuns')}</p>}
    {lost && <p role="status">{t('work.schedule.modelGone')}</p>}
    <label className="field-short">{t('work.schedule.name')} <input type="text" maxLength={100} value={name} onChange={event => change({ name: event.target.value })} /></label>
    <div className="schedule-edit__work">
      <div>
        {plan.kind === 'file' ? <p>{t('work.schedule.fromFile')}</p> : <ScheduleSource draft={plan} change={plan => change({ plan })} files={tools.files}>
          <WorkText label={t('work.input.text')} placeholder={t('work.input.drop')} rows={8} value={now.text} put={put} take={files => tools.take(files, put)} disabled={busy} listen={tools.listen} />
        </ScheduleSource>}
      </div>
      <div className="tool-form">
        <h6>{t('work.steps.title')}</h6>
        {nodes ? <FlowNodes nodes={nodes} set={nodes => change({ nodes })} scheduled /> : <StepList value={now.steps} onChange={steps => change({ steps })} example={false} disabled={busy} />}
        {tools.settings(options, part => change({ options: { ...options, ...part } }), { model, kept: item.model && !lost ? item.model : undefined })}
      </div>
    </div>
    <h6>{t('work.schedule.plan')}</h6>
    <div className="schedule-form"><ScheduleForm draft={plan} change={plan => change({ plan })} files={tools.files} /></div>
    <Go label={t(gone ? 'work.schedule.saveNew' : 'work.schedule.editSave')} disabled={busy} why={missing && t(missing)} onClick={() => {
      if (!changed && !lost && !gone) return close()
      void save({ ...scheduleBody(work, plan), picked: pickedFolders(plan) }).then(done => { if (done) close() })
    }}>
      <button type="button" className="btn btn--ghost" onClick={() => { if (!changed || ask(box.current, t('work.schedule.editDrop'))) close() }}>{t('common.action.cancel')}</button>
    </Go>
    {error && <p role="alert">{error}</p>}
  </div>
}
