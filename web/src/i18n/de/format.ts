import type { Shape } from '../types'
import type { format as en } from '../en/format'

/** German texts of src/lib/format.ts. Same keys as ../en/format.ts (the compiler checks it). */
export const format: Shape<typeof en> = {
  preset: {
    entwurf: 'Entwurf',
    final: 'Final',
  },
  size: {
    quer: 'Quer',
    hoch: 'Hoch',
    quadrat: 'Quadrat',
    breit: 'Breit',
    story: 'Story',
    iphone: 'iPhone-Hintergrund',
  },
  art: {
    verfeinern: 'Verfeinert',
    bearbeiten: 'Bearbeitet',
    retusche: 'Retusche',
    hochskalieren: '{factor}×',
    vorlage: 'Aus Foto',
  },
  action: {
    verfeinern: 'Verfeinert{from}',
    bearbeiten: 'Ändert{from}',
    retusche: 'Retuschiert{from}',
    hochskalieren: 'Skaliert{from} {factor}× hoch',
    vorlage: 'Aus deinem Foto',
  },
  progress: {
    unloading: 'Qwen wird aus dem Speicher entladen …',
    loadingModel: 'Modell wird geladen …',
    saving: 'Wird gespeichert …',
    starting: 'Startet …',
    step: 'Schritt {step} von {steps}',
    stepApprox: 'Schritt ~{step} von {steps}',
    almostDone: 'gleich fertig',
    overdue: 'dauert länger als geschätzt',
    left: 'noch {time}',
    leftApprox: 'noch ~{time}',
    doneAt: 'fertig gegen {time}',
    chipWarm: 'Chip warm · {seconds} s/Schritt',
  },
  short: {
    unloading: 'Qwen entlädt',
    loadingModel: 'lädt Modell',
    saving: 'speichert',
    starting: 'startet',
  },
  loading: {
    helper: '{name} wird geladen · {seconds} s',
    vision: 'Qwen lädt mit Bildverständnis · {seconds} s (beim ersten Mal bis ~1 min)',
    chat: 'Qwen wird geladen · {seconds} s (beim ersten Laden bis ~1 min)',
  },
  engine: {
    missing: 'Fehlt: {models}',
  },
}
