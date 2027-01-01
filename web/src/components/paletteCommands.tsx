import type { ReactNode } from 'react'
import {
  Archive, ArrowRightLeft, BookOpen, Clapperboard, FolderPlus, Gauge, Images, ImageIcon, ImagePlus, Keyboard, MemoryStick, MessageCircleDashed, MoonStar,
  Package, PanelsTopLeft, Pause, Play, Settings as SettingsIcon, SquarePen, Star, SunMoon, Trash2,
} from 'lucide-react'
import type { Settings, Status } from '../api/types'
import type { GalleryFilter } from '../lib/format'
import { chatAction } from '../lib/chatView'
import { newProject } from '../lib/project'
import { PLACES, type Place } from '../lib/settingsPlaces'
import { canRender, isMacUI } from '../lib/platform'
import type { ShortcutId } from '../lib/shortcuts'
import { setTheme } from '../lib/theme'
import { openSettingsAt } from '../state/more'
import { openModelsPage } from '../state/models'
import { errorText } from '../state/studio'
import { t, tDynamic } from '../i18n'
import { agentCommands } from './agentCommands'
import { chatCommands } from './chatCommands'
import type { PaletteProps } from './Controls'
import { moreCommands } from './moreCommands'
import { shareCommands } from './shareCommands'
import { Keys } from './ShortcutKeys'
import { startCommands } from './startCommands'
import { afterwards, openBetrieb, openEngineSettings, type useToast } from './ui'
import { videoCommands } from './videoCommands'
import { workspaceCommands } from './workspaceCommands'

export type Group = 'blatt' | 'aktionen' | 'chats' | 'bilder' | 'storyboards' | 'nachtschichten' | 'videos' | 'prompts'

export interface Cmd {
  id: string
  group: Group
  icon: ReactNode
  /** Thumbnail instead of the icon (images). */
  thumb?: string
  label: ReactNode
  /** Its own name, when the label has that of its menu in front ("Answer style: Short"). */
  name?: string
  /** Other words that find it, never shown. A command has them in the dictionary: `find.words.<id>`. */
  words?: string
  sub?: ReactNode
  /** Right side: keys or a short note ("~71 s"). */
  hint?: ReactNode
  /** Why it cannot run right now (shown instead of running). */
  disabled?: string | null
  /** Shown with an empty query. */
  primary?: boolean
  run?: () => unknown
}

export interface PaletteContext extends PaletteProps {
  status: Status | null
  settings: Settings | null
  phone: boolean
  toast: ReturnType<typeof useToast>
  unloadLlm: () => Promise<unknown>
  setQueuePaused: (paused: boolean) => Promise<unknown>
}

const ICON = { width: 16, height: 16, strokeWidth: 1.75, 'aria-hidden': true } as const

export function hintFor(id: ShortcutId) {
  return (
    <span className="palette__keys" aria-hidden>
      <Keys id={id} />
    </span>
  )
}

/** The palette is closed first: what opens takes the focus afterwards. */
export const later = (run: () => void) => () => requestAnimationFrame(run)

/** The sections of the settings that exist on this computer. */
export const placesHere = (status: Status | null): readonly Place[] => PLACES.filter((p) => p.id !== 'computer' || !isMacUI(status))

const placeCommand = ({ id, title, words, rows = [] }: Place): Cmd => ({
  id: `einstellung-${id}`,
  group: 'aktionen',
  icon: <SettingsIcon {...ICON} />,
  label: t(title),
  sub: t('find.settings'),
  words: [words && t(words), ...rows.flatMap((row) => [t(row.label), row.words && t(row.words)])].filter(Boolean).join(' '),
  run: () => openSettingsAt(t(title)),
})

/**
 * Everything the command search can do. A new page, tool or section of the settings needs its command here;
 * find.test.tsx looks each of them up by its name.
 */
export function paletteCommands(c: PaletteContext): Cmd[] {
  const { status, mode, chats, toast } = c
  const llm = status?.llm
  const queuePaused = !!status?.queue?.paused
  const view = (f: GalleryFilter) => () => c.onFilter(f)
  const inChat = (run: () => void) => () => {
    // the settings, the models and the other areas cover it
    if (!document.querySelector('main.chat:not([hidden])')) c.onMode('chat')
    afterwards(run)
  }
  const inImages = (run: () => void) => () => {
    if (!document.querySelector('main.images:not(.videos):not([hidden])')) c.onMode('bild')
    afterwards(run)
  }
  const unloadReason = !llm
    ? t('shell.word.serverOffline')
    : llm.state === 'ready'
      ? null
      : llm.state === 'unloaded'
        ? t('shell.palette.qwenNotLoaded')
        : llm.state === 'loading'
          ? t('shell.palette.qwenLoading')
          : t('shell.palette.qwenAnswering')
  const own: Omit<Cmd, 'group'>[] = [
    { id: 'neuer-chat', icon: <SquarePen {...ICON} />, label: t('shell.word.newChat'), hint: hintFor('app.newChat'), primary: true, run: c.onNewChat },
    { id: 'neues-bild', icon: <ImagePlus {...ICON} />, label: t('shell.word.newImage'), primary: true, run: c.onNewImage },
    ...startCommands(status),
    {
      id: 'temporaer', icon: <MessageCircleDashed {...ICON} />, label: t('find.temporary'), sub: t('chatTools.temporary.hint'),
      run: () => {
        c.onNewChat()
        chats.setDraftTemporary(true)
      },
    },
    {
      id: 'qwen-entladen',
      icon: <MemoryStick {...ICON} />,
      label: t('shell.palette.unload'),
      sub: unloadReason ? undefined : t('shell.palette.unloadSub'),
      disabled: unloadReason,
      run: async () => {
        try {
          await c.unloadLlm()
          toast(t('shell.palette.unloaded'))
        } catch (err) {
          toast(t('shell.palette.unloadFailed', { error: errorText(err) }), 'error')
        }
      },
    },
    mode === 'chat'
      ? { id: 'zu-bild', icon: <ArrowRightLeft {...ICON} />, label: t('shell.palette.toImage'), hint: hintFor('app.image'), run: () => c.onMode('bild') }
      : { id: 'zu-chat', icon: <ArrowRightLeft {...ICON} />, label: t('shell.palette.toChat'), hint: hintFor('app.chat'), run: () => c.onMode('chat') },
    { id: 'v-alle', icon: <Images {...ICON} />, label: t('shell.palette.showAll'), run: view('alle') },
    { id: 'v-fav', icon: <Star {...ICON} />, label: t('shell.palette.showFavorites'), run: view('favoriten') },
    { id: 'v-trash', icon: <Trash2 {...ICON} />, label: t('shell.palette.openTrash'), run: view('papierkorb') },
    ...videoCommands(status, () => c.onMode('video')),
    { id: 'storyboard', icon: <Clapperboard {...ICON} />, label: t('image.storyboard.nav.new'), run: () => c.onStoryboard() },
    { id: 'nachtschicht', icon: <MoonStar {...ICON} />, label: t('image.nightShift.nav.plan'), run: () => c.onNightShift() },
    { id: 'chats-geloescht', icon: <Trash2 {...ICON} />, label: t('chatTools.deleted.open'), run: inChat(() => chatAction({ do: 'deleted' })) },
    {
      id: 'archiv', icon: <Archive {...ICON} />, label: t('find.archive'),
      run: inChat(() => {
        c.onSidebar()
        afterwards(() => chatAction({ do: 'archive' }))
      }),
    },
    {
      id: 'projekt-neu', icon: <FolderPlus {...ICON} />, label: t('image.projects.new'),
      // the videos have no projects
      run: () => {
        if (mode === 'video') c.onMode('chat')
        c.onSidebar()
        afterwards(newProject)
      },
    },
    { id: 'kuerzel', icon: <Keyboard {...ICON} />, label: t('shell.palette.shortcuts'), hint: hintFor('app.keys'), run: c.onShortcuts },
    {
      id: 'handbuch', icon: <BookOpen {...ICON} />, label: t('look.keys.guide'), hint: hintFor('workspace.guide'),
      run: later(() => {
        window.dispatchEvent(new CustomEvent('studio:workspace'))
        window.dispatchEvent(new Event('studio:guide'))
      }),
    },
    {
      id: 'engine', icon: <ImageIcon {...ICON} />, label: t('shell.palette.engine'),
      run: () => {
        if (mode !== 'bild') c.onMode('bild')
        requestAnimationFrame(() => openEngineSettings())
      },
    },
    { id: 'betrieb', icon: <Gauge {...ICON} />, label: t('shell.palette.operations'), run: later(openBetrieb) },
    { id: 'einstellungen', icon: <SettingsIcon {...ICON} />, label: t('shell.word.settings'), hint: hintFor('app.settings'), run: c.onSettings },
    { id: 'modelle', icon: <Package {...ICON} />, label: t('models.palette.open'), sub: t('models.palette.sub'), run: () => openModelsPage() },
    {
      id: 'arbeitsbereich', icon: <PanelsTopLeft {...ICON} />, label: t('look.palette.workspace'), primary: true,
      run: later(() => window.dispatchEvent(new CustomEvent('studio:workspace'))),
    },
    ...moreCommands(c, c.settings?.usage_overview !== false),
    ...agentCommands(),
    ...workspaceCommands(status),
    ...chatCommands({ phone: c.phone, pictures: canRender(status), inChat, inImages }),
    ...shareCommands(status),
    ...(['light', 'dark', 'system'] as const).map((theme) => ({
      id: `darstellung-${theme}`, icon: <SunMoon {...ICON} />, label: t(`look.palette.${theme}`), run: () => setTheme(theme),
    })),
    {
      id: 'warteschlange',
      icon: queuePaused ? <Play {...ICON} /> : <Pause {...ICON} />,
      label: queuePaused ? t('shell.palette.queueResume') : t('shell.palette.queuePause'),
      sub: queuePaused || !status?.queue?.running ? undefined : t('shell.palette.queuePauseSub'),
      primary: queuePaused,
      run: async () => {
        try {
          await c.setQueuePaused(!queuePaused)
          toast(queuePaused ? t('shell.palette.queueResumed') : status?.queue?.running ? t('shell.palette.queuePaused') : t('image.jobs.side.queuePaused'))
        } catch (err) {
          toast(errorText(err), 'error')
        }
      },
    },
  ]
  return [
    ...own.map((cmd): Cmd => ({ ...cmd, group: 'aktionen', words: `${tDynamic(`find.words.${cmd.id}`, undefined, '')} ${cmd.words ?? ''}`.trim() })),
    ...placesHere(status).map(placeCommand),
  ]
}
