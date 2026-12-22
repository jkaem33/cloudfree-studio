import type { Shape } from '../../types'
import type { tools as en } from '../../en/image/tools'

export const tools: Shape<typeof en> = {
  download: {
    label: 'Herunterladen',
    title: 'Herunterladen: mit oder ohne Prompt und Seed in der Datei',
    withMeta: 'PNG mit diesen Angaben',
    withMetaHint: 'Prompt, Seed, Modell',
    withoutMeta: 'PNG ohne Angaben',
    withoutMetaHint: 'zum Teilen',
  },
  upscale: {
    queued: '{sheet} · {factor}× in der Warteschlange',
    failed: 'Hochskalieren geht nicht: {error}',
    label: 'Hochskalieren',
    title: 'Größer rechnen für Druck und 5K-Hintergründe (ESRGAN, ohne neues Bild)',
    tooBig: 'zu groß',
  },
  mask: {
    label: 'Stelle markieren: mit gedrückter Maustaste übermalen',
  },
  edit: {
    markFirst: 'Markier zuerst die Stelle, die sich ändern soll, oder schalte „Nur an einer Stelle“ aus.',
    retouchQueued: '{sheet} · Retusche in der Warteschlange',
    changeQueued: '{sheet} · Änderung in der Warteschlange',
    form: 'Bild ändern',
    title: 'Ändern',
    close: 'Ändern schließen',
    what: 'Was soll sich ändern?',
    placeholderMask: 'Was an die markierte Stelle soll, z. B. a hand-painted sign that reads "Café Luna"',
    placeholder: 'z. B. Change the sign so it reads "Café Luna"',
    onlyArea: 'Nur an einer Stelle (im Bild übermalen)',
    brushSize: 'Pinselgröße',
    pixels: '{n} Pixel',
    undoTitle: 'Letzten Strich zurücknehmen ({keys})',
    undo: 'Zurück',
    clear: 'Leeren',
    markHint: 'Markieren geht mit Maus oder Trackpad: Stelle im Bild übermalen.',
    note: 'Gut für einzelne Dinge wie Schrift oder Gegenstände, schwach für Licht und Tageszeit. Englisch klappt am zuverlässigsten. Ändere immer vom Original aus, jede Runde macht das Bild etwas körniger.',
    cancel: 'Abbrechen',
    changeArea: 'Stelle ändern',
    change: 'Ändern',
  },
}
