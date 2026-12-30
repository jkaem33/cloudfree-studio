import { useT } from '../i18n'

/** The handle between the two columns of the workspace: drag it, move it with the arrow keys, double-click for equal halves. */
export function ColumnDivider({ split, mirrored, resize }: { split: number; /** The measured column stands on the right. */ mirrored: boolean; resize: (percent: number) => void }) {
  const t = useT()
  return <div className="workspace-divider" role="separator" tabIndex={0}
    aria-orientation="vertical" aria-label={t('models.workspace.split')} title={t('models.workspace.splitHint')}
    aria-valuemin={36} aria-valuemax={64} aria-valuenow={split} aria-valuetext={`${split} %`}
    onPointerDown={event => {
      if (event.button) return
      event.preventDefault()
      event.currentTarget.focus({ preventScroll: true })
      event.currentTarget.setPointerCapture(event.pointerId)
    }}
    onPointerMove={event => {
      if (!event.currentTarget.hasPointerCapture(event.pointerId)) return
      const box = event.currentTarget.parentElement!.getBoundingClientRect()
      const at = (event.clientX - box.left) / box.width * 100
      resize(mirrored ? 100 - at : at)
    }}
    onDoubleClick={() => resize(50)}
    onKeyDown={event => {
      const step = { ArrowLeft: -2, ArrowRight: 2 }[event.key]
      const next = step ? split + step * (mirrored ? -1 : 1) : event.key === 'Home' ? 36 : event.key === 'End' ? 64 : undefined
      if (next === undefined) return
      event.preventDefault()
      resize(next)
    }} />
}
