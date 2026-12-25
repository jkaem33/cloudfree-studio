import type { Shape } from '../types'
import type { look as en } from '../en/look'

export const look: Shape<typeof en> = {
  appearance: {
    title: 'Darstellung',
    label: 'Farbschema',
    hint: '„Wie das System“ folgt der hellen oder dunklen Darstellung deines Computers.',
    light: 'Hell',
    dark: 'Dunkel',
    system: 'Wie das System',
    solid: 'Transparenz reduzieren',
    solidHint: 'Leisten und Menüs werden deckend statt gläsern. Das spart auch Arbeit auf einem langsamen Computer.',
  },
  settings: {
    none: 'Keine Einstellung passt zu „{query}“.',
    clear: 'Suche leeren',
    nav: 'Abschnitte der Einstellungen',
    noUpdates: 'Studio sucht nur im Standardmodus nach Updates.',
  },
  models: {
    allTypes: 'Alle Arten',
  },
  removed: {
    gone: '„{name}“ entfernt.{hint}',
    replaced: 'Der bisherige Eintrag „{name}“ wurde ersetzt.{hint}',
    notes: 'Notizen entfernt.{hint}',
  },
  sidebar: {
    collapse: 'Seitenleiste ausblenden',
  },
  palette: {
    workspace: 'Arbeitsbereich öffnen',
    workspaceWords: 'arbeitsbereich werkzeuge ablauf audio musik video schnitt code',
    light: 'Darstellung: hell',
    dark: 'Darstellung: dunkel',
    system: 'Darstellung: wie das System',
    themeWords: 'farbschema darstellung dunkel hell modus farben anzeige',
    security: 'Sicherheitsmodi öffnen',
    securityWords: 'sicherheit offline enterprise modus datenschutz netzwerk',
  },
  keys: {
    title: 'Arbeitsbereich',
    guide: 'Handbuch öffnen',
    tabs: 'Zwischen den sieben Bereichen wechseln',
    undo: 'Rückgängig: Bildeditor, Schnitt, Musikstudio oder etwas gerade Entferntes',
    redo: 'Wiederholen in Bildeditor, Schnitt und Musikstudio',
    move: 'Eine Ebene, einen Ablaufschritt oder ein schwebendes Werkzeug verschieben',
    far: 'In größeren Schritten verschieben; ein schwebendes Werkzeug ändert seine Größe',
  },
}
