import { useState } from 'react'
import { setPlainKeys } from '../lib/shortcuts'
import { useT } from '../i18n'
import { ShortcutsDialog } from './Controls'
import { ActionRow, Section, ToggleRow } from './Settings'
import { useOwnShortcuts } from './ShortcutKeys'

/** Settings > Keyboard: the overview with own keys, and the switch for single characters. */
export function KeyboardSection() {
  const t = useT()
  const own = useOwnShortcuts()
  const [open, setOpen] = useState(false)
  return (
    <>
      <Section title={t('appMore.keys.section')}>
        <ActionRow label={t('appMore.keys.open')} hint={t('appMore.keys.openHint')} action={t('appMore.keys.openAction')} onClick={() => setOpen(true)} />
        <ToggleRow label={t('appMore.keys.plain')} hint={t('appMore.keys.plainHint')} checked={own.plain} onChange={setPlainKeys} />
      </Section>
      {open && <ShortcutsDialog edit onClose={() => setOpen(false)} />}
    </>
  )
}
