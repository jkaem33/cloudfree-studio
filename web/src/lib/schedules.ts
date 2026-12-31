import { useEffect } from 'react'
import type { FlowNode } from './flow'
import { useToast } from '../components/ui'
import { formatDate, t } from '../i18n'
import { notifySchedule, studioInBackground } from './notify'

/** What starts a schedule: every so often, at a time of day, once, or a new file. Exactly one of them is set. */
export interface Timing {
  minutes?: number | null
  /** "07:30", local time */
  at?: string | null
  /** 0 is Monday; without them every day */
  days?: number[] | null
  /** "2026-12-31T07:30", local time */
  once?: string | null
  watch?: { folder: string; types: FileType[] } | null
}
export const FILE_TYPES = ['pdf', 'word', 'excel', 'powerpoint', 'text', 'csv'] as const
export type FileType = (typeof FILE_TYPES)[number]

export interface ScheduleRun {
  at: number; sources?: string[]; text?: string; model?: string; error?: string; truncated?: boolean; shortened?: boolean; empty?: boolean
  /** The regular time this run made up for */
  late?: number
  by_hand?: boolean
  file?: string
  /** Only the beginning of the file was used */
  file_cut?: boolean
  /** The files a run read anew, those it could not read, and how many older ones had no room */
  read?: string[]
  unread?: string[]
  left?: number
  /** Lines, not an answer: each keeps its place */
  lines?: boolean
  saved?: string
  save_error?: string
}

export interface Scheduled extends Timing {
  graph?: FlowNode[] | null; name: string; steps: string[]; text: string; profile: string; knowledge: boolean; folders?: string[] | null
  /** Instead of `text`: files of a folder, or one of them, as they are at each run */
  read?: { folder: string; file?: string | null } | null
  /** Without one, the model that is chosen in the chat then */
  model?: string | null
  id: string; enabled: boolean; next: number; running: boolean
  notify?: boolean
  save?: { folder: string; format: string } | null
  /** When it runs by hand, as soon as it can */
  manual?: number
  /** The new file it works on, or tries again */
  file?: string
  /** Why a due entry does not start right now. */
  waiting?: 'battery' | 'paused' | 'update' | 'busy' | 'space' | 'check' | 'next' | null
  /** Failed attempts since the last regular run. */
  tries?: number
  /** Folders as people see them */
  shown?: { watch?: string; save?: string; read?: string }
  /** New files in the watched folder that have not had their turn */
  files_waiting?: number
  looked?: number | null
  /** The last look into the folder: what was wrong, or that there was nothing new */
  note?: { at: number; error?: string } | null
  history: ScheduleRun[]
  /** The entry as it stands in the file when Studio could not read it (switched off). */
  damaged?: unknown
}

// 1 January 2024 was a Monday
export const weekday = (day: number, style: 'short' | 'long' = 'short') => formatDate(new Date(2024, 0, day + 1), { weekday: style })

/** "every day at 07:30", "Monday to Friday at 07:30", "once on …": when it runs, in one phrase. */
export function when(item: Timing, folder = ''): string {
  if (item.watch) return t('connect.schedule.whenFile', { folder: folder || item.watch.folder })
  if (item.once) return t('connect.schedule.whenOnce', { date: formatDate(new Date(item.once), { dateStyle: 'medium', timeStyle: 'short' }) })
  if (item.at) {
    const [hour, minute] = item.at.split(':').map(Number)
    const time = formatDate(new Date(2024, 0, 1, hour, minute), { timeStyle: 'short' })
    const days = [...(item.days ?? [])].sort()
    if (!days.length || days.length === 7) return t('connect.schedule.whenDaily', { time })
    if (days.join() === '0,1,2,3,4') return t('connect.schedule.whenWork', { time })
    return t('connect.schedule.whenDays', { days: days.map(d => weekday(d)).join(', '), time })
  }
  const n = item.minutes ?? 60
  return n % 1440 === 0 ? t('work.schedule.days', { count: n / 1440 })
    : n % 60 === 0 ? t('work.schedule.hours', { count: n / 60 }) : t('work.schedule.minutes', { count: n })
}

// ---- A result is there ------------------------------------------------------------------------------------
/** From the server: a run ended. Without its text. */
export const SCHEDULE_EVENT = 'studio:schedule'
/** Show this result in the workspace. */
export const SHOW_RESULT_EVENT = 'studio:schedule-result'
type Ended = { id: string; name: string; at: number; ok: boolean; notify: boolean }

let wanted: { id: string; at: number } | undefined
/** The result to show, once. The list asks for it when it is there: the workspace may have to open first. */
export function takeWanted() {
  const result = wanted
  wanted = undefined
  return result
}
export function showResult(id: string, at: number) {
  wanted = { id, at }
  window.dispatchEvent(new CustomEvent(SHOW_RESULT_EVENT))
}

/** Says that a result is there, if the person asked for it: the system does while Studio is not in front. */
export function useScheduleNotices() {
  const toast = useToast()
  useEffect(() => {
    const on = (event: Event) => {
      const run = (event as CustomEvent<Ended | null>).detail
      if (!run?.notify) return
      const open = () => showResult(run.id, run.at)
      // Only the name the person gave it: the system keeps notifications and may show them on the locked screen
      const text = t(run.ok ? 'connect.schedule.ready' : 'connect.schedule.notReady')
      if (studioInBackground()) notifySchedule(run.name, text, { tag: `schedule-${run.id}`, onOpen: open })
      toast(`${run.name}: ${text}`, run.ok ? 'neutral' : 'error', { label: t('connect.schedule.show'), onClick: open })
    }
    window.addEventListener(SCHEDULE_EVENT, on)
    return () => window.removeEventListener(SCHEDULE_EVENT, on)
  }, [toast])
}
