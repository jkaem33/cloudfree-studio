import { Bot } from 'lucide-react'
import { openAgent } from '../api/agent'
import { t } from '../i18n'
import type { Cmd } from './Controls'

/** Commands of the palette for the folder agent. */
export function agentCommands(): Cmd[] {
  return [{
    id: 'agent',
    group: 'aktionen',
    icon: <Bot width={16} height={16} strokeWidth={1.75} aria-hidden />,
    label: t('agent.folder.palette'),
    text: t('agent.folder.paletteWords'),
    run: () => requestAnimationFrame(() => openAgent()),
  }]
}
