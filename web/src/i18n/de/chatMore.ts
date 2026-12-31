import type { Shape } from '../types'
import type { chatMore as en } from '../en/chatMore'

export const chatMore: Shape<typeof en> = {
  versions: {
    count: { one: '{count} frühere Antwort', other: '{count} frühere Antworten' },
    nth: 'Frühere Antwort {n}',
    label: 'Antworten auf diese Frage',
    earlier: 'Frühere Antwort',
    use: 'Diese Antwort verwenden',
    useTitle: 'Der Chat geht mit dieser Antwort weiter. Die andere bleibt erhalten.',
    usedOnly: 'Diese Antwort steht wieder im Chat.',
    used: 'Diese Antwort steht wieder im Chat. Mit den Pfeilen darunter findest du die andere.',
    copy: 'Diese Antwort kopieren',
    failed: 'Die Antwort ließ sich nicht zurückholen: {error}',
  },
  pager: {
    of: '{n} von {count}',
    back: 'Vorige Fassung',
    forward: 'Nächste Fassung',
    question: 'Fassungen dieser Frage, jede mit ihrem Verlauf',
    failed: 'Die andere Fassung ließ sich nicht zeigen: {error}',
  },
  interruptedEdit: {
    title: 'Die Antwort auf deine geänderte Frage ist abgebrochen. Die früheren Nachrichten sind wieder im Chat.',
    question: 'Geänderte Frage',
    answer: 'Anfang der neuen Antwort',
    use: 'Diese Frage verwenden',
    discard: 'Verwerfen',
    failed: 'Das ließ sich nicht verwerfen: {error}',
  },
  send: {
    tooLong: 'Deine Nachricht hat {length} Zeichen. In eine Nachricht passen höchstens {limit}. Kürze sie oder teile sie auf mehrere Nachrichten auf.',
  },
  editGone: 'Ein anderes Fenster hat diesen Chat geändert, und die Frage, die du gerade änderst, gibt es dort nicht mehr. Dein Text steht jetzt im Nachrichtenfeld.',
  deletedElsewhere: 'Dieser Chat wurde in einem anderen Fenster gelöscht. Hier lässt sich nichts mehr senden. Kopiere, was du noch brauchst, oder beginne einen neuen Chat.',
  announce: {
    stopped: 'Antwort gestoppt',
  },
  plus: {
    label: 'Hinzufügen',
    title: 'Datei anhängen und mehr. Im Feld öffnet / die Befehle.',
    attachHint: 'PDF, Word, Excel, PowerPoint, Text',
    attachHintVision: 'auch ins Fenster ziehen',
    helperHint: 'macht aus deiner Idee einen genauen Text für ein Bild',
    own: 'Eigenes einbeziehen',
    ownHint: 'eine Datei per Name, einen früheren Chat',
    ready: 'Vorlagen und Skills',
    readyHint: 'was du zum Wiederverwenden gespeichert hast',
    prompts: 'Gespeicherte Texte',
    promptsHint: 'einen einsetzen oder diesen speichern',
  },
  slash: {
    title: 'Befehle',
    found: { one: '1 Befehl. Pfeiltasten wählen, Enter führt aus.', other: '{count} Befehle. Pfeiltasten wählen, Enter führt aus.' },
    thinkingOn: 'Nachdenken einschalten',
    thinkingOff: 'Nachdenken ausschalten',
    newChat: 'Neuer Chat',
    saved: 'Gespeicherter Text',
  },
  prompts: {
    remove: 'Text entfernen: {text}',
    removed: 'Text entfernt.',
    empty: 'Noch nichts gespeichert. Schreib etwas ins Nachrichtenfeld und speichere es hier, wenn du es öfter brauchst.',
    full: 'Der Text ließ sich nicht speichern: Hier ist kein Platz mehr. Entferne Texte, die du nicht mehr brauchst.',
  },
  folders: {
    gone: {
      one: '1 gewählter Ordner ist nicht mehr freigegeben und wird nicht durchsucht. Wähl einen anderen oder gib ihn unter Einstellungen › Wissen wieder frei.',
      other: '{count} gewählte Ordner sind nicht mehr freigegeben und werden nicht durchsucht. Wähl andere oder gib sie unter Einstellungen › Wissen wieder frei.',
    },
    goneShort: { one: '1 Ordner fehlt', other: '{count} Ordner fehlen' },
    goneItem: 'Ordner nicht mehr freigegeben',
    enterprise: 'Im Enterprise-Modus lassen sich keine Ordner freigeben: Cloudfree Studio liest dort nichts außerhalb des verschlüsselten Laufwerks.',
    skipped: { one: '1 weitere Datei wird nicht durchsucht (Grenze erreicht)', other: '{count} weitere Dateien werden nicht durchsucht (Grenze erreicht)' },
    otherFormats: { one: '1 Datei in einem anderen Format', other: '{count} Dateien in anderen Formaten' },
    noAccess: 'Kein Zugriff auf diesen Ordner oder einen Teil davon. Was schon gelesen ist, bleibt auffindbar. Prüfe die Zugriffsrechte des Ordners.',
    replaced: 'Hier wird nichts mehr gelesen: Der Ordner ist jetzt versteckt, oder an seiner Stelle steht eine Verknüpfung zu einem anderen Ort. Entferne ihn hier und gib den richtigen wieder frei.',
  },
  localApi: {
    offline: 'Im Offline-Modus aus: Programme erreichen sie nicht. Im Standard-Modus funktioniert sie wieder wie zuvor eingestellt.',
    enterprise: 'Im Enterprise-Modus nicht verfügbar: Programme erreichen sie nicht.',
  },
}
