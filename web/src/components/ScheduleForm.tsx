import { useEffect, useId, useRef, useState } from 'react'
import { Folder } from 'lucide-react'
import { api } from '../api/client'
import { useT, type MessageKey } from '../i18n'
import { askNotifyPermission, notifyPermission, notifyProblem } from '../lib/notify'
import { FILE_TYPES, weekday, when, type FileType, type Timing } from '../lib/schedules'
import { FolderPicker } from './Knowledge'

const KINDS = ['time', 'every', 'once', 'file'] as const
const FORMATS = ['md', 'txt', 'docx'] as const
const WORKDAYS = [0, 1, 2, 3, 4]
type Chosen = { pfad: string; anzeige: string }

export interface ScheduleDraft {
  kind: (typeof KINDS)[number]
  minutes: number; at: string; days: number[]; once: string; folder?: Chosen; types: FileType[]
  notify: boolean; save: boolean; target?: Chosen; format: (typeof FORMATS)[number]
}

/** A date the way `<input type="datetime-local">` writes it. */
function local(date: Date) {
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16)
}

export function newSchedule(): ScheduleDraft {
  const next = new Date()
  next.setHours(next.getHours() + 1, 0, 0, 0)
  return { kind: 'time', minutes: 60, at: '07:30', days: [0, 1, 2, 3, 4, 5, 6], once: local(next), types: ['pdf', 'word', 'text'],
    notify: false, save: false, format: 'md' }
}

/** What the server gets: exactly one time, and what happens with the result. */
export function scheduleBody(draft: ScheduleDraft) {
  const { kind } = draft
  const timing: Timing = kind === 'every' ? { minutes: draft.minutes } : kind === 'once' ? { once: draft.once }
    : kind === 'time' ? { at: draft.at, ...(draft.days.length < 7 && { days: draft.days }) }
    : { watch: { folder: draft.folder?.pfad ?? '', types: draft.types } }
  return { ...timing, notify: draft.notify, ...(draft.save && draft.target && { save: { folder: draft.target.pfad, format: draft.format } }) }
}

/** What is still missing, or null. */
export function scheduleGap(draft: ScheduleDraft): MessageKey | null {
  if (draft.kind === 'time' && !draft.at) return 'connect.schedule.noTime'
  if (draft.kind === 'time' && !draft.days.length) return 'connect.schedule.noDays'
  if (draft.kind === 'once' && !(new Date(draft.once).getTime() > Date.now())) return 'connect.schedule.pastDate'
  if (draft.kind === 'file' && !draft.folder) return 'connect.schedule.noFolder'
  if (draft.kind === 'file' && !draft.types.length) return 'connect.schedule.noTypes'
  return draft.save && !draft.target ? 'connect.schedule.noTarget' : null
}

/** When a workflow runs, and what happens with its result. `files`: folders may be used (not in Enterprise). */
export function ScheduleForm({ draft, change, files }: { draft: ScheduleDraft; change: (draft: ScheduleDraft) => void; files: boolean }) {
  const t = useT()
  const id = useId()
  const [picking, pick] = useState<'folder' | 'target'>()
  const [shortcuts, setShortcuts] = useState<{ name: string; pfad: string }[]>([])
  const [refused, setRefused] = useState(false)
  const permission = notifyPermission()
  const opener = useRef<HTMLButtonElement>(null)
  const set = (part: Partial<ScheduleDraft>) => change({ ...draft, ...part })
  const toggle = <T,>(list: T[], item: T, on: boolean) => on ? [...list, item] : list.filter(entry => entry !== item)
  useEffect(() => {
    if (picking) api.knowledge().then(data => setShortcuts(data.schnellwahl ?? []), () => { /* the list below is enough */ })
  }, [picking])
  const close = () => {
    pick(undefined)
    requestAnimationFrame(() => opener.current?.focus())
  }
  const folder = (key: 'folder' | 'target') => <div className="library-tools" role="group" aria-labelledby={`${id}-${key}`}>
    <span id={`${id}-${key}`} className="schedule-place">{t(key === 'folder' ? 'connect.schedule.watchTitle' : 'connect.schedule.saveTitle')}</span>
    {draft[key] && <span className="schedule-folder"><Folder width={16} height={16} strokeWidth={1.75} aria-hidden /> {draft[key].anzeige}</span>}
    <button type="button" className="btn btn--secondary btn--sm" onClick={event => { opener.current = event.currentTarget; pick(key) }}>
      {t(draft[key] ? 'connect.schedule.changeFolder' : 'connect.schedule.pickFolder')}</button>
  </div>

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
      {folder('folder')}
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
        {folder('target')}
        <label>{t('connect.schedule.format')} <select value={draft.format} onChange={e => set({ format: e.target.value as ScheduleDraft['format'] })}>
          {FORMATS.map(format => <option key={format} value={format}>{t(`connect.schedule.formats.${format}`)}</option>)}
        </select></label>
      </>}
    </div>}
    </div>
    {picking && <FolderPicker open shortcuts={shortcuts} onClose={close} choose={{
      title: t(picking === 'folder' ? 'connect.schedule.watchTitle' : 'connect.schedule.saveTitle'),
      hint: t(picking === 'folder' ? 'connect.schedule.watchHint' : 'connect.schedule.saveFolderHint'),
      action: name => name ? t('connect.schedule.useNamed', { name }) : t('connect.schedule.useFolder'),
      onChosen: ({ pfad, anzeige }) => { set({ [picking]: { pfad, anzeige } }); close() },
    }} />}
  </>
}
