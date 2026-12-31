import type { Shape } from '../types'
import type { format as en } from '../en/format'

/** German texts of src/lib/format.ts. Same keys as ../en/format.ts (the compiler checks it). */
export const format: Shape<typeof en> = {
  image: 'Bild',
  size: {
    quer: 'Quer',
    hoch: 'Hoch',
    quadrat: 'Quadrat',
    breit: 'Breit',
    story: 'Story',
    iphone: 'iPhone-Hintergrund',
  },
  art: {
    bearbeiten: 'Bearbeitet',
    retusche: 'Retusche',
    hochskalieren: '{factor}×',
    vorlage: 'Aus Foto',
    werkzeug: 'Arbeitsbereich',
    editor: 'Bildeditor',
  },
  action: {
    bearbeiten: 'Ändert{from}',
    retusche: 'Retuschiert{from}',
    hochskalieren: 'Vergrößert{from} {factor}×',
    vorlage: 'Aus deinem Foto',
  },
  progress: {
    unloading: 'Das Chatmodell wird aus dem Speicher entladen …',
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
    chipWarm: 'Computer warm · {seconds} s je Schritt',
  },
  short: {
    unloading: 'Speicher wird frei',
    loadingModel: 'lädt Modell',
    saving: 'speichert',
    starting: 'startet',
  },
  loading: {
    helper: '{name} wird geladen · {seconds} s',
    vision: '{name} wird mit Bildverständnis geladen · {seconds} s (beim ersten Mal bis ~1 min)',
    chat: '{name} wird geladen · {seconds} s (beim ersten Laden bis ~1 min)',
    noName: 'Das Chatmodell',
  },
  engine: {
    missing: 'Fehlt: {models}',
  },
}
