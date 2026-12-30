import { ChartColumn, Stethoscope } from 'lucide-react'
import { openMore } from '../state/more'
import { useStudio } from '../state/studio'
import { useT } from '../i18n'
import { ActionRow, Section, ToggleRow } from './Settings'

/** Operations: the ways to the self-check and the overview. `onOpen` closes the dialog they stand in. */
export function MoreButtons({ onOpen }: { onOpen: () => void }) {
  const t = useT()
  const { settings } = useStudio()
  const go = (page: 'check' | 'usage') => {
    onOpen()
    openMore(page)
  }
  return (
    <div className="more-buttons">
      <button type="button" className="btn btn--secondary btn--sm" onClick={() => go('check')}>
        <Stethoscope width={15} height={15} aria-hidden /> {t('appMore.check.open')}
      </button>
      {settings?.usage_overview !== false && (
        <button type="button" className="btn btn--ghost btn--sm" onClick={() => go('usage')}>
          <ChartColumn width={15} height={15} aria-hidden /> {t('appMore.usage.open')}
        </button>
      )}
    </div>
  )
}

/** Settings > Help and overview: tour, self-check, overview of the use, packages. */
export function MoreSection({ save, row }: { save: (key: string, change: { usage_overview: boolean }) => unknown; row: (key: string) => object }) {
  const t = useT()
  const { settings } = useStudio()
  return (
    <Section title={t('appMore.section')}>
      <ActionRow label={t('appMore.tour.open')} hint={t('appMore.tour.openHint')} action={t('appMore.tour.start')} onClick={() => openMore('tour')} />
      <ActionRow label={t('appMore.check.open')} hint={t('appMore.check.openHint')} action={t('appMore.check.go')} onClick={() => openMore('check')} />
      {settings?.usage_overview !== false && (
        <ActionRow label={t('appMore.usage.open')} hint={t('appMore.usage.openHint')} action={t('appMore.usage.show')} onClick={() => openMore('usage')} />
      )}
      {settings && (
        <ToggleRow label={t('appMore.usage.on')} hint={t('appMore.usage.onHint')} checked={settings.usage_overview !== false}
          onChange={(v) => save('usage', { usage_overview: v })} {...row('usage')} />
      )}
      <ActionRow label={t('appMore.pack.open')} hint={t('appMore.pack.openHint')} action={t('appMore.pack.go')} onClick={() => openMore('pack')} />
    </Section>
  )
}
