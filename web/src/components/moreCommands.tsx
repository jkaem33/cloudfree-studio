import { AudioLines, ChartColumn, Compass, Package, Stethoscope } from 'lucide-react'
import { openMore, type MorePage } from '../state/more'
import { openTalk } from '../state/talk'
import { t } from '../i18n'
import type { Cmd } from './Controls'
import type { Mode } from './Sidebar'
import { Keys } from './ShortcutKeys'

const ICON = { width: 16, height: 16, strokeWidth: 1.75, 'aria-hidden': true } as const

/** Commands of the palette for speaking, the tour, the self-check, the overview and packages. */
export function moreCommands({ onMode }: { onMode: (mode: Mode) => void }, usage: boolean): Cmd[] {
  const page = (id: MorePage, icon: Cmd['icon'], label: string, text: string): Cmd => ({
    id: `mehr-${id}`, group: 'aktionen', icon, label, text, run: () => openMore(id),
  })
  return [
    {
      id: 'sprechen',
      group: 'aktionen',
      icon: <AudioLines {...ICON} />,
      label: t('appMore.talk.start'),
      text: t('appMore.talk.words'),
      hint: <Keys id="chat.talk" />,
      primary: true,
      run: () => {
        onMode('chat')
        requestAnimationFrame(() => requestAnimationFrame(openTalk))
      },
    },
    page('check', <Stethoscope {...ICON} />, t('appMore.check.open'), t('appMore.check.words')),
    ...(usage ? [page('usage', <ChartColumn {...ICON} />, t('appMore.usage.open'), t('appMore.usage.words'))] : []),
    page('tour', <Compass {...ICON} />, t('appMore.tour.open'), t('appMore.tour.words')),
    page('pack', <Package {...ICON} />, t('appMore.pack.open'), t('appMore.pack.words')),
  ]
}
