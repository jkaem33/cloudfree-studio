import { Trash2 } from 'lucide-react'
import { formatRelativeTime, useT } from '../i18n'
import { earlierPreview, type Earlier } from '../lib/layerDrafts'

/** Pictures of the image editor that made room for a new one: each can be gone on with. */
export function EarlierLayers({ items, disabled, onOpen, onRemove }: {
  items: Earlier[]; disabled?: boolean; onOpen: (item: Earlier) => void; onRemove: (item: Earlier) => void
}) {
  const t = useT()
  if (!items.length) return null
  return <section className="earlier-layers">
    <h3>{t('creative.layers.earlier')}</h3>
    <ul>
      {items.map(one => <li key={one.id}>
        <img src={earlierPreview(one.id)} alt="" loading="lazy" width={56} height={56} onError={event => { event.currentTarget.hidden = true }}/>
        <span><strong>{one.name || t('creative.layers.title')}</strong>
          <small>{one.width} × {one.height} · {t('creative.layers.sheets', { count: one.layers })} · {formatRelativeTime(one.at)}</small></span>
        <button type="button" className="btn btn--secondary btn--sm" disabled={disabled} aria-label={t('creative.layers.resumeOne', { name: one.name })}
          onClick={() => onOpen(one)}>{t('creative.layers.resume')}</button>
        <button type="button" className="icon-btn" disabled={disabled} title={t('common.action.delete')} aria-label={t('creative.layers.dropOne', { name: one.name })}
          onClick={() => { if (confirm(t('creative.layers.dropAsk', { name: one.name }))) onRemove(one) }}><Trash2 size={16} aria-hidden /></button>
      </li>)}
    </ul>
  </section>
}
