import { AudioLines, ChartColumn, Compass, Package, Stethoscope } from 'lucide-react'
import { openMore, type MorePage } from '../state/more'
import { openTalk } from '../state/talk'
import { t } from '../i18n'
import type { Cmd } from './paletteCommands'
import type { Mode } from './Sidebar'
import { Keys } from './ShortcutKeys'

const ICON = { width: 16, height: 16, strokeWidth: 1.75, 'aria-hidden': true } as const

/** Commands of the palette for speaking, the tour, the self-check, the overview and packages. */
export function moreCommands({ onMode }: { onMode: (mode: Mode) => void }, usage: boolean): Cmd[] {
  const page = (id: MorePage, icon: Cmd['icon'], label: string): Cmd => ({
    id: `mehr-${id}`, group: 'aktionen', icon, label, run: () => openMore(id),
  })
  return [
    {
      id: 'sprechen',
      group: 'aktionen',
      icon: <AudioLines {...ICON} />,
      label: t('appMore.talk.start'),
      hint: <Keys id="chat.talk" />,
      primary: true,
      run: () => {
        onMode('chat')
        requestAnimationFrame(() => requestAnimationFrame(openTalk))
      },
    },
    page('check', <Stethoscope {...ICON} />, t('appMore.check.open')),
    ...(usage ? [page('usage', <ChartColumn {...ICON} />, t('appMore.usage.open'))] : []),
    page('tour', <Compass {...ICON} />, t('appMore.tour.open')),
    page('pack', <Package {...ICON} />, t('appMore.pack.open')),
  ]
}
