import { useT } from '../i18n'
import type { ModelPurpose } from '../lib/modelPurpose'
import { openModelsPage } from '../state/models'

/** The next step for a tool without its model. The page lies behind the workspace window and opens at what the tool needs. */
export function ModelsButton({ purpose, label, primary }: { purpose?: ModelPurpose; /** What the person gets there. */ label?: string; primary?: boolean }) {
  const t = useT()
  return <button type="button" className={'btn btn--sm ' + (primary ? 'btn--primary' : 'btn--secondary')} onClick={event => {
    // A tool in a window of its own has no dialog around it: the workspace still covers the page
    // and the image editor lies on top of it.
    event.currentTarget.closest('dialog')?.close()
    document.querySelectorAll<HTMLDialogElement>('dialog.workspace[open]').forEach(dialog => dialog.close())
    openModelsPage(purpose)
  }}>{label ?? t('work.models')}</button>
}
