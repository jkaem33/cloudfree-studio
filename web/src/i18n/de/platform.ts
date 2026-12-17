import type { Shape } from '../types'
import type { platform as en } from '../en/platform'

/** German texts: what runs on which computer. Same keys as ../en/platform.ts. */
export const platform: Shape<typeof en> = {
  os: {
    macos: 'macOS',
    windows: 'Windows',
    linux: 'Linux',
    unknown: 'diesem System',
  },
  reason: {
    chat: {
      platform: 'Der Chat ist in dieser Version unter {os} nicht verfügbar.',
      engine_missing: 'Der Chat braucht die llama.cpp-Engine. Lade sie auf der Seite „Modelle“.',
      model_missing: 'Es ist noch kein Chat-Modell installiert. Lade eines auf der Seite „Modelle“.',
    },
    images: {
      platform: 'Bilder sind in dieser Version unter {os} nicht verfügbar.',
      engine_missing: 'Bilder brauchen die stable-diffusion.cpp-Engine. Lade sie auf der Seite „Modelle“.',
      model_missing: 'Bilder brauchen ein Bildmodell. Lade eines auf der Seite „Modelle“.',
      license: 'Das Bildmodell braucht deine Zustimmung zur Lizenz. Öffne die Seite „Modelle“.',
      hardware: 'Dieser Computer hat zu wenig Speicher für das Bildmodell.',
    },
    upscale: {
      platform: 'Hochskalieren ist in dieser Version unter {os} nicht verfügbar.',
      engine_missing: 'Hochskalieren braucht die stable-diffusion.cpp-Engine. Lade sie auf der Seite „Modelle“.',
      model_missing: 'Hochskalieren braucht das Hochskalier-Modell. Lade Real-ESRGAN auf der Seite „Modelle“.',
    },
    knowledge: {
      platform: 'Die Wissenssuche ist in dieser Version unter {os} nicht verfügbar.',
      engine_missing: 'Die Wissenssuche braucht die llama.cpp-Engine. Lade sie auf der Seite „Modelle“.',
      model_missing: 'Die Wissenssuche braucht ihr Embedding-Modell. Lade „Qwen3 Embedding 0.6B“ auf der Seite „Modelle“.',
    },
    dictation: {
      platform: 'Diktieren braucht in dieser Version von Cloudfree Studio einen Mac mit Apple-Chip.',
      model_missing: 'Das Diktiermodell ist nicht installiert.',
    },
    helper: {
      platform: 'Das kleine Helfer-Modell braucht in dieser Version einen Mac mit Apple-Chip.',
      model_missing: 'Das Helfer-Modell ist nicht installiert.',
    },
    describe: {
      platform: 'Bildbeschreibungen für die Galerie-Suche brauchen in dieser Version einen Mac mit Apple-Chip.',
      model_missing: 'Das Helfer-Modell mit Bildverständnis ist nicht installiert.',
    },
    generic: 'Gerade nicht verfügbar.',
  },
  feature: {
    chat: 'Chat',
    images: 'Bilder',
    upscale: 'Hochskalieren',
    knowledge: 'Wissenssuche',
    dictation: 'Diktieren',
    helper: 'Helfer-Modell',
    describe: 'Bildbeschreibungen',
  },
  featureInline: {
    chat: 'Chat',
    images: 'Bilder',
    upscale: 'Hochskalieren',
    knowledge: 'Wissenssuche',
    dictation: 'Diktieren',
    helper: 'das Helfer-Modell',
    describe: 'Bildbeschreibungen',
  },
  state: {
    ready: 'Bereit',
    platform: 'In dieser Version nicht unter {os}',
    engine_missing: 'Engine nicht installiert',
    model_missing: 'Modell nicht installiert',
    license: 'Lizenz nicht angenommen',
    not_ready: 'Nicht bereit',
    hardware: 'Zu wenig Speicher',
  },
  section: {
    title: 'Was auf diesem Computer läuft',
    intro: 'Cloudfree Studio unter {os}. Funktionen, die einen Mac mit Apple-Chip brauchen, sind in dieser Version aus; alles andere läuft hier, offline.',
    openModels: 'Modelle öffnen',
  },
  knowledge: {
    indexHint: 'Cloudfree Studio liest PDF, TXT und Markdown in den Ordnern unten. Mit „Wissen“ im Chat bekommt Qwen die passenden Stellen und nennt sie als Quelle. Gerechnet wird nur im Leerlauf und am Netzteil; nichts verlässt diesen Computer.',
  },
  dictation: {
    chipLabel: 'Diktieren (braucht einen Mac)',
  },
  onboarding: {
    notHere: 'In dieser Version nicht unter {os}: {features}. Diese Funktionen brauchen einen Mac mit Apple-Chip.',
  },
  engine: {
    intro: 'stable-diffusion.cpp rechnet auf diesem Computer, ein Programmlauf pro Bild. Schritte und Einstellungen kommen vom Bildmodell.',
    build: 'Build',
    model: 'Bildmodell',
    modelNone: 'Noch keines installiert',
    upscaler: 'Hochskalieren',
    upscaleReady: '2× und 4× (Real-ESRGAN)',
    upscaleMissing: 'Nicht installiert',
    abilities: 'Kann',
    variant: {
      cuda: 'NVIDIA CUDA',
      vulkan: 'Vulkan (Grafikkarte)',
      cpu: 'Nur Prozessor (CPU)',
      metal: 'Metal',
      rocm: 'AMD ROCm',
      unknown: 'Unbekannt',
    },
    ability: {
      img2img: 'verfeinern und von einem Foto ausgehen',
      edit: 'per Anweisung ändern',
      inpaint: 'einen markierten Bereich ändern',
      references: 'Referenzfotos nutzen',
    },
  },
  models: {
    removeBodyWindows: 'Dateien bis 1 GB (insgesamt {size}) kommen in den Windows-Papierkorb. Größere Dateien kommen in einen Ordner „.trash“ daneben: Studio löscht nie etwas. Lösche diesen Ordner im Explorer, um den Platz freizugeben.',
    useForImages: 'Für Bilder nutzen',
    switchedImage: '{name} rechnet jetzt die Bilder.',
    activeImage: '{name} rechnet die Bilder.',
    activeImageNone: 'Es ist noch kein Bildmodell installiert. Lade unten eines.',
    imageTitle: 'Bildmodell',
    engineGroup: {
      llamacpp: 'llama.cpp: Chat und Wissenssuche',
      sdcpp: 'stable-diffusion.cpp: Bilder',
      drawthings: 'Draw Things',
    },
    engineGroupHint: 'Ein Build pro Grafikkarte. Studio lädt den als „Empfohlen“ markierten mit einem Modell, das ihn braucht; die anderen sind da, falls er nicht startet.',
  },
  tools: {
    maskOnly: 'Dieses Bildmodell ändert nur einen markierten Bereich: Male die Stelle an, die sich ändern soll.',
    referenceIgnored: 'Dieses Bildmodell kann kein Referenzfoto nutzen, es bleibt deshalb weg. Nutze das Foto als Ausgangsbild oder wähle auf der Seite „Modelle“ ein Bildmodell, das bearbeiten kann.',
    upscaleUnavailable: 'Gerade nicht verfügbar',
    upscaleNeedsModel: 'Braucht Real-ESRGAN (Seite „Modelle“)',
    upscaleNeedsEngine: 'Braucht die Bild-Engine (Seite „Modelle“)',
    upscaleNotHere: 'In dieser Version nicht unter {os}',
    fresh: 'Lieber frei neu rechnen (~{time}, anderes Bild)',
  },
}
