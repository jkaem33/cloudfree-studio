import type { Shape } from '../../types'
import type { tools as en } from '../../en/image/tools'

export const tools: Shape<typeof en> = {
  download: {
    label: 'Herunterladen',
    title: 'Bild als Datei sichern',
    withMeta: 'Mit Beschreibung in der Datei',
    withMetaHint: 'für dich',
    withoutMeta: 'Nur das Bild',
    withoutMetaHint: 'zum Teilen',
  },
  upscale: {
    queued: '{sheet} wird {factor}× so groß',
    failed: 'Größer machen geht nicht: {error}',
    label: 'Größer machen',
    title: 'Dasselbe Bild mit mehr Bildpunkten, zum Drucken oder als Hintergrund',
    tooBig: 'zu groß',
  },
  mask: {
    label: 'Stelle markieren: mit gedrückter Maustaste übermalen',
  },
  edit: {
    markFirst: 'Übermal zuerst im Bild die Stelle, die sich ändern soll.',
    markOrWhole: 'Übermal zuerst im Bild die Stelle, die sich ändern soll, oder schalte „Nur an einer Stelle“ aus.',
    retouchQueued: '{sheet} ist unterwegs: die Stelle wird geändert',
    changeQueued: '{sheet} ist unterwegs: dein geändertes Bild',
    form: 'Bild ändern',
    title: 'Bild ändern',
    close: 'Ändern schließen',
    what: 'Was soll sich ändern?',
    placeholderMask: 'z. B. ein gemaltes Schild mit der Aufschrift „Café Luna“',
    placeholder: 'z. B. Auf dem Schild soll „Café Luna“ stehen',
    onlyArea: 'Nur an einer Stelle: im Bild übermalen',
    brushSize: 'Pinselgröße',
    pixels: '{n} Pixel',
    undoTitle: 'Letzten Strich zurücknehmen ({keys})',
    undo: 'Zurück',
    clear: 'Leeren',
    markHint: 'Übermal die Stelle im Bild mit gedrückter Maustaste.',
    note: 'Das Original bleibt. Am besten klappt eine Sache auf einmal, etwa Schrift oder ein Gegenstand. Auf Englisch trifft es oft genauer.',
    cancel: 'Abbrechen',
    changeArea: 'Stelle ändern',
    change: 'Ändern',
    outpaint: 'Mehr drumherum zeigen: das Motiv wird kleiner, Studio malt den Rest',
  },
}
