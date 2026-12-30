import { CalendarClock, Clapperboard, GraduationCap, Music } from 'lucide-react'
import type { Status } from '../api/types'
import { toolBlocked } from '../lib/policy'
import { openTool } from '../lib/workspaceTools'
import { openArea } from '../state/area'
import { newVideo } from '../state/videos'
import { t } from '../i18n'
import type { Cmd } from './Controls'

const ICON = { width: 16, height: 16, strokeWidth: 1.75, 'aria-hidden': true } as const

/** Commands of the palette for what the start page of a new chat offers (StartPage.tsx). */
export function startCommands(status: Status | null | undefined): Cmd[] {
  const may = (tool: Parameters<typeof toolBlocked>[1]) => !toolBlocked(status, tool)
  // the palette is closed first: what opens takes the focus afterwards
  const later = (run: () => void) => () => requestAnimationFrame(run)
  return [
    ...(may('video') ? [{ id: 'neues-video', group: 'aktionen', icon: <Clapperboard {...ICON} />, label: t('video.new'), text: t('chat.start.videoWords'), primary: true, run: later(() => newVideo()) }] satisfies Cmd[] : []),
    { id: 'lernen', group: 'aktionen', icon: <GraduationCap {...ICON} />, label: t('chat.start.learn'), sub: t('chat.start.learnHint'), text: t('chat.start.learnWords'), primary: true, run: later(() => openArea('learnTab')) },
    ...(may('schedules') ? [{ id: 'regelmaessig', group: 'aktionen', icon: <CalendarClock {...ICON} />, label: t('chat.start.schedule'), text: t('chat.start.scheduleWords'), run: later(() => openTool('schedule')) }] satisfies Cmd[] : []),
    ...(may('audio') ? [{ id: 'ton', group: 'aktionen', icon: <Music {...ICON} />, label: t('chat.start.sound'), text: t('chat.start.soundWords'), run: later(() => openArea('soundTab')) }] satisfies Cmd[] : []),
  ]
}
