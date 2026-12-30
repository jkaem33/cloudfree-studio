import { ArrowRight } from 'lucide-react'
import { openModelsPage } from '../state/models'
import type { ModelPurpose } from '../lib/modelPurpose'
import { t } from '../i18n'
import '../styles/images.css'

/**
 * The first screen of a page that starts a longer piece of work (storyboard, night shift):
 * how it goes in three steps, examples to click, and the way out when a model is missing.
 */

/** Shown until the person has done it once; after that the page is only the form. */
export function StartSteps({ label, steps }: { label: string; steps: string[] }) {
  return (
    <ol className="start-steps" aria-label={label}>
      {steps.map((step, i) => (
        <li key={i}>
          <span className="start-steps__n" aria-hidden>
            {i + 1}
          </span>
          {step}
        </li>
      ))}
    </ol>
  )
}

export interface StartExample {
  label: string
  text: string
}

/** Examples that fill the field: the quickest way to see what a page is good for. */
export function StartExamples({ items, onPick }: { items: StartExample[]; onPick: (text: string) => void }) {
  return (
    <div className="start-examples" role="group" aria-label={t('image.mode.start.examples')}>
      <span className="start-examples__label">{t('image.mode.start.examples')}</span>
      {items.map((e) => (
        <button key={e.label} type="button" className="suggest" onClick={() => onPick(e.text)}>
          {e.label}
        </button>
      ))}
    </div>
  )
}

/** The model this needs is not on the computer yet: one sentence and the button that solves it. */
export function StartMissing({ purpose, children }: { purpose: ModelPurpose; children: string }) {
  return (
    <div className="start-missing" role="note">
      <p>{children}</p>
      <button type="button" className="btn btn--secondary" onClick={() => openModelsPage(purpose)}>
        {t(purpose === 'image' ? 'image.mode.start.pickImage' : 'image.mode.start.pickChat')}
        <ArrowRight width={15} height={15} strokeWidth={1.75} aria-hidden />
      </button>
    </div>
  )
}
