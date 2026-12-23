import { useT } from '../i18n'
import { openModelsPage } from '../state/models'

/** The next step for a tool without its model. The page lies behind the workspace window. */
export function ModelsButton() {
  const t = useT()
  return <button type="button" className="btn btn--secondary btn--sm" onClick={event => {
    // A tool in a window of its own has no dialog around it: the workspace still covers the page
    // and the image editor lies on top of it.
    event.currentTarget.closest('dialog')?.close()
    document.querySelectorAll<HTMLDialogElement>('dialog.workspace[open]').forEach(dialog => dialog.close())
    openModelsPage()
  }}>{t('work.models')}</button>
}
