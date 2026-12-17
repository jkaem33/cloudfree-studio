import type { Shape } from '../types'
import type { common as en } from '../en/common'

/** German shared words. Same keys as ../en/common.ts (the compiler checks it). */
export const common: Shape<typeof en> = {
  action: {
    add: 'Hinzufügen',
    cancel: 'Abbrechen',
    close: 'Schließen',
    copy: 'Kopieren',
    delete: 'Löschen',
    no: 'Nein',
    open: 'Öffnen',
    rename: 'Umbenennen',
    retry: 'Erneut versuchen',
    save: 'Speichern',
    search: 'Suchen',
    undo: 'Rückgängig',
  },
  state: {
    copied: 'Kopiert',
    loading: 'Wird geladen …',
    saved: 'Gespeichert',
  },
  error: {
    offline: 'Cloudfree-Studio-Server nicht erreichbar. Läuft ./start.sh auf diesem Rechner?',
    localOnly: 'Cloudfree Studio ist nur auf diesem Rechner unter localhost erreichbar.',
    notFound: 'Nicht gefunden.',
    internal: 'Cloudfree Studio hatte einen internen Fehler. Versuch es noch einmal; Details stehen unter Betrieb › Letzte Fehler.',
    busy: 'Das geht gerade nicht, weil Cloudfree Studio noch etwas anderes erledigt. Warte kurz und versuch es noch einmal.',
    generic: 'Das hat nicht geklappt ({status}). Versuch es noch einmal.',
    connectionLost: 'Verbindung unterbrochen.',
    emptyResponse: 'Leere Antwort vom Server.',
  },
  unit: {
    seconds: '{n} s',
    minutes: '{n} min',
    hoursMinutes: '{h} h {m} min',
    minutesSeconds: '{m} min {s} s',
    gigabytes: '{n} GB',
    percent: '{n} %',
    steps: { one: '{count} Schritt', other: '{count} Schritte' },
  },
  count: {
    images: { zero: 'Keine Bilder', one: '{count} Bild', other: '{count} Bilder' },
    chats: { zero: 'Keine Chats', one: '{count} Chat', other: '{count} Chats' },
    hours: { one: '{count} Stunde', other: '{count} Stunden' },
  },
  time: {
    today: 'Heute',
    yesterday: 'Gestern',
    thisWeek: 'Diese Woche',
    older: 'Älter',
    todayAt: 'Heute, {time}',
    justNow: 'Gerade eben',
    never: 'Nie',
    unknownDate: '–',
  },
  key: {
    ctrl: 'Strg',
    undoHint: ' ({keys} holt es zurück)',
  },
  a11y: {
    openSidebar: 'Seitenleiste öffnen',
  },
  language: {
    title: 'Language / Sprache',
    label: 'Sprache der Oberfläche',
    hint: 'Menüs, Knöpfe und Meldungen. Deine Chats und Prompts bleiben, wie du sie geschrieben hast.',
    en: 'English',
    de: 'Deutsch',
    changed: 'Sprache auf Deutsch gestellt',
  },
}
