import { undoHint, useToast } from '../components/ui'
import { useT } from '../i18n'

/**
 * Says that an entry is gone or was replaced, with Undo. `undo` puts this one entry back into what is stored
 * then, not the old list: something else may have been saved in the meantime.
 */
export function useUndoable() {
  const t = useT()
  const toast = useToast()
  return (what: 'gone' | 'replaced', name: string, undo: () => void) =>
    toast(t(`look.removed.${what}`, { name, hint: undoHint() }), 'neutral', { label: t('common.action.undo'), undo: true, onClick: undo })
}
