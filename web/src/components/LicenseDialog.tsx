import { useRef } from 'react'
import { ExternalLink } from 'lucide-react'
import type { Model } from '../api/models'
import { useT } from '../i18n'
import { licenseName, licenseNotice } from '../lib/models'
import { ConfirmDialog } from './ui'
import '../styles/models.css'

/** The license step: the license is named and linked; the button is the acceptance. */
export function LicenseDialog({
  model,
  busy,
  error,
  onCancel,
  onAccept,
}: {
  model: Model | null
  busy: boolean
  error: string | null
  onCancel: () => void
  onAccept: () => void
}) {
  const tr = useT()
  const last = useRef<Model | null>(null)
  if (model) last.current = model
  const m = model ?? last.current
  return (
    <ConfirmDialog
      open={!!model}
      title={m ? tr('models.license.title', { name: m.name }) : ''}
      confirmLabel={tr('models.license.accept')}
      busy={busy}
      error={error}
      onCancel={onCancel}
      onConfirm={onAccept}
    >
      {m && (
        <>
          <p>{tr('models.license.body', { name: m.name, license: licenseName(m.license.name) })}</p>
          {licenseNotice(m) && <p className="mm-lic__restricted">{licenseNotice(m)}</p>}
          {[m.license, ...(m.license.more ?? [])].map((part) => (
            <p key={part.url}>
              <a className="mm-link" href={part.url} target="_blank" rel="noopener noreferrer">
                {tr('models.license.read', { license: licenseName(part.name) })}
                <ExternalLink width={12} height={12} strokeWidth={1.75} aria-hidden />
              </a>
            </p>
          ))}
        </>
      )}
    </ConfirmDialog>
  )
}
