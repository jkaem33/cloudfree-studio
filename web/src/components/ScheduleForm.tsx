import { useEffect, useId, useRef, useState } from 'react'
import { Folder } from 'lucide-react'
import { api, request } from '../api/client'
import { useT, type MessageKey } from '../i18n'
import { lostStep, validFlow, type FlowNode } from '../lib/flow'
import { askNotifyPermission, notifyPermission, notifyProblem } from '../lib/notify'
import { FILE_TYPES, weekday, when, type FileType, type Scheduled, type Timing } from '../lib/schedules'
import { errorText } from '../state/studio'
import { FolderPicker } from './Knowledge'
import { MAX_STEPS, readStep } from './StepList'
import { Segmented } from './ui'

const KINDS = ['time', 'every', 'once', 'file'] as const
const FORMATS = ['md', 'txt', 'docx'] as const
const WORKDAYS = [0, 1, 2, 3, 4]
/** `of`: the schedule that has this folder already. It stays on its own drive, until the person chooses a folder anew. */
type Chosen = { pfad: string; anzeige: string; of?: string }

export interface ScheduleDraft {
  kind: (typeof KINDS)[number]
  minutes: number; at: string; days: number[]; once: string; folder?: Chosen; types: FileType[]
  notify: boolean; save: boolean; target?: Chosen; format: (typeof FORMATS)[number]
  /** Files as they are at each run, instead of the same text every time. `file`: only this one, '' for all in the folder. */
  fresh: boolean; source?: Chosen; file: string
}

/** Everything a schedule consists of. */
export interface ScheduleWork {
  name: string; text: string; steps: string[]
  /** The workflow with branches runs instead of the steps. */
  nodes: FlowNode[] | null
  profile: string; knowledge: boolean; folders?: string[]
  /** Without one, the model that is chosen in the chat then. */
  model?: string
}

/** A date the way `<input type="datetime-local">` writes it. */
function local(date: Date) {
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16)
}

export function newSchedule(): ScheduleDraft {
  const next = new Date()
  next.setHours(next.getHours() + 1, 0, 0, 0)
  return { kind: 'time', minutes: 60, at: '07:30', days: [0, 1, 2, 3, 4, 5, 6], once: local(next), types: ['pdf', 'word', 'text'],
    notify: false, save: false, format: 'md', fresh: false, file: '' }
}

/** The form for a schedule that is there already. `files`: folders may be used (not in Enterprise). */
export function draftOfSchedule({ shown, ...item }: Scheduled, files: boolean): ScheduleDraft {
  const { watch, read, save } = files ? item : {}
  const start = newSchedule()
  return { ...start, kind: watch ? 'file' : item.once ? 'once' : item.minutes ? 'every' : 'time',
    minutes: item.minutes ?? start.minutes, at: item.at ?? start.at, days: item.days ? [...item.days].sort() : start.days, once: item.once ?? start.once,
    ...(watch && { folder: { pfad: watch.folder, anzeige: shown?.watch ?? watch.folder, of: item.id }, types: watch.types }),
    ...(read && { fresh: true, source: { pfad: read.folder, anzeige: shown?.read ?? read.folder, of: item.id }, file: read.file ?? '' }),
    notify: !!item.notify, ...(save && { save: true, target: { pfad: save.folder, anzeige: shown?.save ?? save.folder, of: item.id }, format: save.format as ScheduleDraft['format'] }) }
}

/** What the server gets: the work, exactly one time, and what happens with the result. */
export function scheduleBody({ name, text, steps, nodes, profile, knowledge, folders, model }: ScheduleWork, draft: ScheduleDraft) {
  const { kind } = draft
  const timing: Timing = kind === 'every' ? { minutes: draft.minutes } : kind === 'once' ? { once: draft.once }
    : kind === 'time' ? { at: draft.at, ...(draft.days.length < 7 && { days: draft.days }) }
    : { watch: { folder: draft.folder?.pfad ?? '', types: draft.types } }
  const fresh = draft.fresh && kind !== 'file'
  return { name, steps: nodes ? [] : steps, ...(nodes && { graph: nodes.map(n => ({ ...n, position: undefined })) }),
    text: fresh || kind === 'file' ? '' : text, ...(fresh && draft.source && { read: { folder: draft.source.pfad, ...(draft.file && { file: draft.file }) } }),
    profile, knowledge, ...(knowledge && folders && { folders }), ...(model && { model }), ...timing,
    notify: draft.notify, ...(draft.save && draft.target && { save: { folder: draft.target.pfad, format: draft.format } }), approved: true }
}

/** The folders that were chosen anew: the same path can be on another drive now. */
export function pickedFolders({ folder, source, target }: ScheduleDraft) {
  return ([['watch', folder], ['read', source], ['save', target]] as const).filter(([, chosen]) => chosen && !chosen.of).map(([key]) => key)
}

/** What is still missing, or null. `once`: a time that may have passed, because the schedule had it before. */
export function scheduleGap({ name, text, steps, nodes }: ScheduleWork, draft: ScheduleDraft, once?: string | null): MessageKey | null {
  const { kind } = draft, fixed = kind !== 'file' && !draft.fresh
  if (kind !== 'file' && draft.fresh && !draft.source) return 'work.schedule.needFolder'
  if (fixed && !text.trim()) return 'work.schedule.needText'
  if (fixed && text.length > 50000) return 'work.schedule.longText'
  if (nodes?.some(n => n.output || n.kind === 'team')) return 'models.workspace.approvalRequired'
  if (nodes && (!validFlow(nodes) || nodes.some(n => n.kind === 'infer' && !n.instruction.trim()))) return 'work.schedule.needGraph'
  if (nodes && lostStep(nodes)) return 'work.schedule.noStep'
  if (!nodes && (!steps.length || steps.length > MAX_STEPS || steps.some(s => s.length > 4000 || !readStep(s).text.trim()))) return 'work.schedule.needSteps'
  if (!name.trim() || name.length > 100) return 'work.schedule.needName'
  if (kind === 'time' && !draft.at) return 'connect.schedule.noTime'
  if (kind === 'time' && !draft.days.length) return 'connect.schedule.noDays'
  if (kind === 'once' && draft.once !== once && !(new Date(draft.once).getTime() > Date.now())) return 'connect.schedule.pastDate'
  if (kind === 'file' && !draft.folder) return 'connect.schedule.noFolder'
  if (kind === 'file' && !draft.types.length) return 'connect.schedule.noTypes'
  return draft.save && !draft.target ? 'connect.schedule.noTarget' : null
}

/** A folder of a schedule: which one it is, and the button for another one. */
function FolderField({ title, hint, value, change }: { title: string
  /** What Studio does in it, said where it is chosen. */
  hint: string
  value?: Chosen; change: (folder: Chosen) => void }) {
  const t = useT()
  const id = useId()
  const [picking, pick] = useState(false)
  const [shortcuts, setShortcuts] = useState<{ name: string; pfad: string }[]>([])
  const opener = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (picking) api.knowledge().then(data => setShortcuts(data.schnellwahl ?? []), () => { /* the list below is enough */ })
  }, [picking])
  const close = () => {
    pick(false)
    requestAnimationFrame(() => opener.current?.focus())
  }
  return <div className="library-tools" role="group" aria-labelledby={id}>
    <span id={id} className="schedule-place">{title}</span>
    {value && <span className="schedule-folder"><Folder width={16} height={16} strokeWidth={1.75} aria-hidden /> {value.anzeige}</span>}
    <button ref={opener} type="button" className="btn btn--secondary btn--sm" onClick={() => pick(true)}>{t(value ? 'connect.schedule.changeFolder' : 'connect.schedule.pickFolder')}</button>
    {picking && <FolderPicker open shortcuts={shortcuts} onClose={close} choose={{
      title, hint, action: name => name ? t('connect.schedule.useNamed', { name }) : t('connect.schedule.useFolder'),
      onChosen: ({ pfad, anzeige }) => { change({ pfad, anzeige }); close() },
    }} />}
  </div>
}

/** What a schedule works with: the same text every time, or files as they are at each run. The text field stands inside. */
export function ScheduleSource({ draft, change, files, on = true, children }: { draft: ScheduleDraft; change: (draft: ScheduleDraft) => void
  /** Folders may be used (not in Enterprise). */
  files: boolean
  /** A schedule is on screen. Without it there is only the text field, the same one: a dictation goes on in it. */
  on?: boolean
  children: React.ReactNode
}) {
  const t = useT()
  const id = useId()
  const [found, setFound] = useState<{ folder: string; names: string[]; count: number; error?: string }>()
  const fresh = on && files && draft.fresh
  const folder = fresh && draft.source ? encodeURIComponent(draft.source.pfad) + (draft.source.of ? '&schedule=' + draft.source.of : '') : undefined
  useEffect(() => {
    if (!folder) return
    let gone = false
    request('/api/workspace/schedules/files?folder=' + folder).then(res => res.json()).then(
      (data: { files: { name: string }[]; count: number }) => { if (!gone) setFound({ folder, names: data.files.map(file => file.name), count: data.count }) },
      e => { if (!gone) setFound({ folder, names: [], count: 0, error: errorText(e) }) })
    return () => { gone = true }
  }, [folder])
  const here = found?.folder === folder ? found : undefined
  // a file that is not there now can come back
  const names = here && draft.file && !here.names.includes(draft.file) ? [draft.file, ...here.names] : here?.names ?? (draft.file ? [draft.file] : [])
  return <div className="schedule-source">
    {on && files && <Segmented name={id} label={t('work.schedule.source')} value={draft.fresh ? 'fresh' : 'same'} onChange={value => change({ ...draft, fresh: value === 'fresh' })}
      options={[{ value: 'same', label: t('work.schedule.same') }, { value: 'fresh', label: t('work.schedule.fresh') }]} />}
    <div hidden={fresh}>{children}</div>
    {on && !fresh && <p className="schedule-note">{t('work.schedule.sameHint')}{files && ' ' + t('work.schedule.sameTip')}</p>}
    {fresh && <>
      <p className="schedule-note">{t('work.schedule.freshHint')}</p>
      <FolderField title={t('work.schedule.readTitle')} hint={t('work.schedule.readHint')} value={draft.source} change={source => change({ ...draft, source, file: '' })} />
      {draft.source && <div>
        <label>{t('work.schedule.which')} <select value={draft.file} aria-describedby={`${id}-found`} onChange={event => change({ ...draft, file: event.target.value })}>
          <option value="">{t('work.schedule.allFiles')}</option>
          {names.map(name => <option key={name} value={name}>{name}</option>)}
        </select></label>
        <p id={`${id}-found`} className="schedule-note" role={here?.error ? 'alert' : undefined}>{here?.error ?? [here && (here.count ? t('work.schedule.found', { count: here.count }) : t('work.schedule.foundNone')),
          !draft.file && t('work.schedule.allHint'), !draft.file && draft.save && draft.target?.pfad === draft.source.pfad && t('work.schedule.sameFolder')].filter(Boolean).join(' ')}</p>
      </div>}
    </>}
  </div>
}

/** When a workflow runs, and what happens with its result. `files`: folders may be used (not in Enterprise). */
export function ScheduleForm({ draft, change, files }: { draft: ScheduleDraft; change: (draft: ScheduleDraft) => void; files: boolean }) {
  const t = useT()
  const id = useId()
  const [refused, setRefused] = useState(false)
  const permission = notifyPermission()
  const set = (part: Partial<ScheduleDraft>) => change({ ...draft, ...part })
  const toggle = <T,>(list: T[], item: T, on: boolean) => on ? [...list, item] : list.filter(entry => entry !== item)

  return <>
    <div className="schedule-when">
    <label>{t('connect.schedule.start')} <select value={draft.kind} onChange={e => set({ kind: e.target.value as ScheduleDraft['kind'] })}>
      {KINDS.filter(kind => files || kind !== 'file').map(kind => <option key={kind} value={kind}>{t(`connect.schedule.kind.${kind}`)}</option>)}
    </select></label>
    {draft.kind === 'every' && <label>{t('models.workspace.every')} <select value={draft.minutes} onChange={e => set({ minutes: Number(e.target.value) })}>
      {[15, 60, 1440, 10080].map(minutes => <option value={minutes} key={minutes}>{when({ minutes })}</option>)}
    </select></label>}
    {draft.kind === 'time' && <>
      <label>{t('connect.schedule.time')} <input type="time" value={draft.at} onChange={e => set({ at: e.target.value })} /></label>
      <fieldset className="schedule-days">
        <legend>{t('connect.schedule.days')}</legend>
        <div className="library-tools">
          {Array.from({ length: 7 }, (_, day) => <label key={day} title={weekday(day, 'long')}>
            <input type="checkbox" checked={draft.days.includes(day)} aria-label={weekday(day, 'long')}
              onChange={e => set({ days: toggle(draft.days, day, e.target.checked).sort() })} /> {weekday(day)}</label>)}
        </div>
        <div className="library-tools">
          <button type="button" className="btn btn--ghost btn--sm" onClick={() => set({ days: WORKDAYS })}>{t('connect.schedule.workdays')}</button>
          <button type="button" className="btn btn--ghost btn--sm" onClick={() => set({ days: [...WORKDAYS, 5, 6] })}>{t('connect.schedule.everyDay')}</button>
        </div>
      </fieldset>
    </>}
    {draft.kind === 'once' && <label>{t('connect.schedule.date')} <input type="datetime-local" value={draft.once} min={local(new Date())}
      onChange={e => set({ once: e.target.value })} /></label>}
    {draft.kind === 'file' && <>
      <FolderField title={t('connect.schedule.watchTitle')} hint={t('connect.schedule.watchHint')} value={draft.folder} change={folder => set({ folder })} />
      <fieldset className="schedule-days">
        <legend>{t('connect.schedule.types')}</legend>
        <div className="library-tools">
          {FILE_TYPES.map(type => <label key={type}><input type="checkbox" checked={draft.types.includes(type)}
            onChange={e => set({ types: toggle(draft.types, type, e.target.checked) })} /> {t(`connect.schedule.type.${type}`)}</label>)}
        </div>
      </fieldset>
    </>}
    <p className="schedule-note">{t(`connect.schedule.${draft.kind === 'file' ? 'fileHint' : draft.kind === 'once' ? 'onceHint' : 'timeHint'}`)}</p>
    </div>
    <div className="schedule-then">
    <div>
      <label><input type="checkbox" checked={draft.notify} disabled={permission === 'unsupported' && !draft.notify} aria-describedby={`${id}-notify`} onChange={e => {
        set({ notify: e.target.checked })
        if (e.target.checked) void askNotifyPermission().then(answer => setRefused(answer !== 'granted'))
      }} /> {t('connect.schedule.notify')}</label>
      <p id={`${id}-notify`} className="schedule-note">{t(notifyProblem(refused && permission === 'default' ? 'denied' : permission) ?? 'connect.schedule.notifyHint')}</p>
    </div>
    {files && <div>
      <label><input type="checkbox" checked={draft.save} aria-describedby={`${id}-save`} onChange={e => set({ save: e.target.checked })} /> {t('connect.schedule.save')}</label>
      <p id={`${id}-save`} className="schedule-note">{t('connect.schedule.saveHint')}</p>
      {draft.save && <>
        <FolderField title={t('connect.schedule.saveTitle')} hint={t('connect.schedule.saveFolderHint')} value={draft.target} change={target => set({ target })} />
        <label>{t('connect.schedule.format')} <select value={draft.format} onChange={e => set({ format: e.target.value as ScheduleDraft['format'] })}>
          {FORMATS.map(format => <option key={format} value={format}>{t(`connect.schedule.formats.${format}`)}</option>)}
        </select></label>
      </>}
    </div>}
    </div>
  </>
}
