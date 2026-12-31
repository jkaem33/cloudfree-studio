import { ArrowRight, Clapperboard, Images } from 'lucide-react'
import { useLang, useT } from '../i18n'
import { roughly } from '../lib/format'
import { fitReason, formatBytes, isBusy, jobFraction, suggestedModels } from '../lib/models'
import { roughClip } from '../lib/videoDraft'
import { openModelsPage, useModelList } from '../state/models'
import { useVideos } from '../state/videos'
import { Spinner } from './ui'

/** No video model yet: which one fits this computer, how to get it, and what works without it. */
export function VideoMissing({ active, onFilm }: { active: boolean; onFilm: () => void }) {
  const t = useT()
  const lang = useLang()
  const { list } = useModelList(active)
  const videos = (list?.models ?? []).filter((m) => m.role === 'video' && !m.retired && m.backend !== 'wav2lip')
  const loading = videos.find(isBusy)
  const ids = suggestedModels(list?.models ?? [], lang)
  const best = videos.find((m) => m.recommended && m.supported) ?? videos.find((m) => ids.includes(m.id))
  const none = !!list && !best
  const why = none ? videos.map(fitReason).find(Boolean) : null
  // before gigabytes are loaded: on some computers a clip takes half a day
  const time = roughClip(useVideos((s) => s.guide), (loading ?? best)?.id ?? '', '832x512', 2)
  const share = loading ? jobFraction(loading.job) : null

  return (
    <div className="video-missing" role="note">
      <span className="video-missing__icon" aria-hidden><Clapperboard width={22} height={22} strokeWidth={1.5} /></span>
      <div className="video-missing__text">
        <h2>{t('video.missing.title')}</h2>
        <p>{none ? (why ? t('video.missing.noneWhy', { reason: why }) : t('video.missing.none')) : t('video.missing.text')}</p>
        {loading ? (
          <p className="video-missing__model">
            <Spinner size={13} /> {share != null ? t('video.missing.loading', { name: loading.name, percent: Math.round(share * 100) }) : t('video.missing.waiting', { name: loading.name })}
          </p>
        ) : best ? (
          <p className="video-missing__model">{t('video.missing.offer', { name: best.name, size: formatBytes(best.remaining_bytes || best.size_bytes) })}</p>
        ) : null}
        {time != null && <p>{t('video.missing.time', { n: 2, time: roughly(time) })}</p>}
        <div className="video-missing__ways">
          {!none && (
            <button type="button" className="btn btn--primary" onClick={() => openModelsPage('video')}>
              {t(loading ? 'video.missing.show' : 'video.missing.get')}
              <ArrowRight width={15} height={15} strokeWidth={1.75} aria-hidden />
            </button>
          )}
          <button type="button" className="btn btn--secondary" onClick={onFilm}>
            <Images width={15} height={15} strokeWidth={1.75} aria-hidden />
            {t('video.missing.film')}
          </button>
          <span className="video-missing__note">{t('video.missing.filmNote')}</span>
        </div>
      </div>
    </div>
  )
}
