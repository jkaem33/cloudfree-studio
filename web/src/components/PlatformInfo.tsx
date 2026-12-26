import type { Features, Status } from '../api/types'
import type { Model } from '../api/models'
import { backendText } from '../lib/models'
import {
  FEATURE_KEYS,
  abilitiesText,
  buildKind,
  buildText,
  cpuReasonText,
  featureReason,
  featureStateText,
  fixableOnModelsPage,
  imageAbilities,
  installedBuild,
  osName,
  type FeatureKey,
} from '../lib/platform'
import { openModelsPage, useModelList } from '../state/models'
import { useT } from '../i18n'
import { Section } from './Settings'
import { cx } from './ui'

/*
 * Settings on Windows and Linux (2.0): what runs on this computer and the image engine
 * stable-diffusion.cpp. The Mac keeps its own sections (Settings.tsx); nothing here shows there.
 */

/** "llama.cpp · Vulkan (graphics card)": a program and the build installed for it. */
function backendLine(list: Model[] | undefined, backend: string | null | undefined): string | null {
  if (!backend) return null
  const build = list ? installedBuild(list, backend) : null
  return build ? `${backendText(backend)} · ${buildText(buildKind(build.id))}` : backendText(backend)
}

/** Every feature with its state on this computer; a reason line where it is off. */
export function PlatformSection({ status, active }: { status: Status | null; active: boolean }) {
  const tr = useT()
  const features = status?.features
  const { list } = useModelList(active && !!features)
  if (!features) return null
  const models = list?.models
  const detailOf = (key: FeatureKey): string | null => {
    const f = features[key]
    if (f.available) {
      if (key === 'chat') return cpuReasonText(status?.llm) ?? backendLine(models, features.chat.backend)
      if (key === 'knowledge') return backendLine(models, features.knowledge.backend)
      if (key === 'images') return backendLine(models, features.images.engine)
      return null
    }
    return featureReason(features, key)
  }
  const fixable = FEATURE_KEYS.some((k) => fixableOnModelsPage(features[k]))
  return (
    <Section title={tr('platform.section.title')}>
      <p className="set-sec__intro">{tr('platform.section.intro', { os: osName(features) })}</p>
      <dl className="set-facts pf-facts">
        {FEATURE_KEYS.map((key) => {
          const f = features[key]
          const detail = detailOf(key)
          return (
            <div key={key}>
              <dt>{tr(`platform.feature.${key}`)}</dt>
              <dd>
                <span className={cx('pf-state', f.available ? 'is-ok' : 'is-off')}>
                  <span className={cx('dot', f.available ? 'dot--ok' : f.reason === 'platform' ? undefined : 'dot--warn')} aria-hidden />
                  {featureStateText(features, key)}
                </span>
                {detail && <span className="pf-detail">{detail}</span>}
              </dd>
            </div>
          )
        })}
      </dl>
      {fixable && (
        <p className="pf-actions">
          <button type="button" className="btn btn--secondary btn--sm" onClick={openModelsPage}>
            {tr('platform.section.openModels')}
          </button>
        </p>
      )}
    </Section>
  )
}

/**
 * The image engine on Windows/Linux: stable-diffusion.cpp, its build for this graphics card,
 * the image model it renders with and what that model can do. Shown, not settable.
 */
export function SdCppEngineSection({
  status,
  engineLabel,
  version,
  ready,
  active,
}: {
  status: Status | null
  engineLabel: string
  version: string | null
  ready: boolean | null
  active: boolean
}) {
  const tr = useT()
  const { list } = useModelList(active)
  const features: Features | undefined = status?.features
  const models = list?.models ?? []
  const build = installedBuild(models, 'sdcpp')
  const modelId = features?.images.model ?? list?.active.image ?? null
  const model = modelId ? models.find((m) => m.id === modelId) ?? null : null
  // from the catalog: the upscaler counts even before an image model is there
  const upscaleReady =
    models.some((m) => m.role === 'upscale' && m.backend === 'sdcpp' && m.install === 'complete') ||
    !!(features?.upscale.factors['2'] || features?.upscale.factors['4'])
  const abilities = abilitiesText(imageAbilities(features))
  return (
    <section className="set-sec" aria-labelledby="set-engine">
      <h2 className="set-sec__title" id="set-engine">
        {tr('shell.settings.engine.title')}
      </h2>
      <p className="set-sec__intro">{tr('platform.engine.intro')}</p>
      <dl className="set-facts">
        <div>
          <dt>{tr('shell.settings.engine.engine')}</dt>
          <dd>
            {engineLabel}
            {version ? ` ${version}` : ''}
            {ready === false ? ` · ${tr('shell.settings.engine.notReady')}` : ''}
          </dd>
        </div>
        <div>
          <dt>{tr('platform.engine.build')}</dt>
          <dd>{build ? buildText(buildKind(build.id)) : '–'}</dd>
        </div>
        <div>
          <dt>{tr('platform.engine.model')}</dt>
          <dd>{model ? (model.variant ? `${model.name} (${model.variant})` : model.name) : modelId ?? tr('platform.engine.modelNone')}</dd>
        </div>
        {modelId && abilities && (
          <div>
            <dt>{tr('platform.engine.abilities')}</dt>
            <dd>{abilities}</dd>
          </div>
        )}
        <div>
          <dt>{tr('platform.engine.upscaler')}</dt>
          <dd>{upscaleReady ? tr('platform.engine.upscaleReady') : tr('platform.engine.upscaleMissing')}</dd>
        </div>
      </dl>
    </section>
  )
}
