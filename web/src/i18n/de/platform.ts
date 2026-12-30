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
      engine_missing: 'Der Chat braucht die llama.cpp-Engine, das Programm, das das Modell ausführt. Lade sie auf der Seite „Modelle“.',
      model_missing: 'Es ist noch kein Chatmodell installiert. Füg auf der Seite „Modelle“ eines hinzu.',
    },
    mac: {
      images: 'Es ist noch kein Bildmodell bereit. Füg auf der Seite „Modelle“ eines hinzu, zusammen mit seiner Engine.',
      upscale: 'Das Hochskalieren ist noch nicht installiert. Füg es auf der Seite „Modelle“ hinzu.',
    },
    images: {
      platform: 'Bilder sind in dieser Version unter {os} nicht verfügbar.',
      engine_missing: 'Bilder brauchen die stable-diffusion.cpp-Engine, das Programm, das das Bildmodell ausführt. Lade sie auf der Seite „Modelle“.',
      model_missing: 'Bilder brauchen ein Bildmodell. Lade eines auf der Seite „Modelle“.',
      not_approved: 'Das Bildmodell ist im Enterprise-Modus nicht freigegeben. Bitte deine IT, es freizugeben.',
      license: 'Das Bildmodell braucht deine Zustimmung zur Lizenz. Öffne die Seite „Modelle“.',
      hardware: 'Dieser Computer hat zu wenig Speicher für das Bildmodell.',
    },
    upscale: {
      platform: 'Hochskalieren ist in dieser Version unter {os} nicht verfügbar.',
      engine_missing: 'Hochskalieren braucht die stable-diffusion.cpp-Engine. Lade sie auf der Seite „Modelle“.',
      model_missing: 'Hochskalieren braucht das Hochskalier-Modell. Lade Real-ESRGAN auf der Seite „Modelle“.',
      not_approved: 'Das Hochskalier-Modell ist im Enterprise-Modus nicht freigegeben. Bitte deine IT, es freizugeben.',
    },
    knowledge: {
      platform: 'Die Wissenssuche ist in dieser Version unter {os} nicht verfügbar.',
      engine_missing: 'Die Wissenssuche braucht die llama.cpp-Engine. Lade sie auf der Seite „Modelle“.',
      model_missing: 'Die Wissenssuche braucht ein eigenes Modell. Lade „Qwen3 Embedding 0.6B“ auf der Seite „Modelle“.',
      not_approved: 'Das Modell für die Wissenssuche ist im Enterprise-Modus nicht freigegeben. Bitte deine IT, es freizugeben.',
    },
    dictation: {
      platform: 'Diktieren ist in dieser Version unter {os} nicht verfügbar.',
      model_missing: 'Diktieren braucht ein Whisper-Modell. Lade „Whisper Small“ auf der Seite „Modelle“.',
      not_approved: 'Das Diktiermodell ist im Enterprise-Modus nicht freigegeben. Bitte deine IT, es freizugeben.',
    },
    helper: {
      platform: 'Das kleine Helfer-Modell ist in dieser Version unter {os} nicht verfügbar.',
      engine_missing: 'Chat-Titel und die Prompt-Hilfe brauchen die llama.cpp-Engine. Lade sie auf der Seite „Modelle“.',
      model_missing: 'Chat-Titel und die Prompt-Hilfe brauchen ein kleines Chatmodell. Lade „Qwen3.5 4B“ (GGUF) auf der Seite „Modelle“.',
      not_approved: 'Das Helfer-Modell ist im Enterprise-Modus nicht freigegeben. Bitte deine IT, es freizugeben.',
    },
    describe: {
      platform: 'Bildbeschreibungen für die Galerie-Suche sind in dieser Version unter {os} nicht verfügbar.',
      engine_missing: 'Bildbeschreibungen brauchen die llama.cpp-Engine. Lade sie auf der Seite „Modelle“.',
      model_missing: 'Bildbeschreibungen brauchen ein kleines Chatmodell, das Bilder ansehen kann. Lade „Qwen3.5 4B“ (GGUF) auf der Seite „Modelle“.',
      not_approved: 'Das Helfer-Modell mit Bildverständnis ist im Enterprise-Modus nicht freigegeben. Bitte deine IT, es freizugeben.',
    },
    generic: 'Gerade nicht verfügbar.',
  },
  /** Der Build ist für eine Grafikkarte, das Chatmodell läuft aber auf dem Prozessor (llm.cpu_reason). */
  cpu: {
    pill: 'auf dem Prozessor',
    cuda_runtime_missing: 'Der Chat läuft auf dem Prozessor und ist langsam: Der Engine fehlen die CUDA-Bibliotheken von NVIDIA. Leg llama.cpp auf der Seite „Modelle“ in den Papierkorb und lade es neu. Die Bibliotheken sind jetzt dabei.',
    driver_missing: 'Der Chat läuft auf dem Prozessor und ist langsam: Der NVIDIA-Treiber wurde nicht gefunden (libcuda.so.1). Installiere den Treiber und starte den Computer neu.',
    no_device: 'Der Chat läuft auf dem Prozessor und ist langsam: llama.cpp hat keine nutzbare Grafikkarte gefunden. Prüf den Grafiktreiber, bei NVIDIA mit nvidia-smi, und starte den Computer neu.',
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
    not_approved: 'Nicht freigegeben',
  },
  section: {
    title: 'Was auf diesem Computer läuft',
    intro: 'Cloudfree Studio unter {os}. Alles läuft auf diesem Computer, offline. Ist etwas aus, steht der Grund daneben.',
    openModels: 'Modelle öffnen',
  },
  knowledge: {
    indexHint: 'Cloudfree Studio liest PDF, Word (.docx), Excel (.xlsx), PowerPoint (.pptx), TXT und Markdown in den Ordnern unten. Mit „Wissen“ im Chat bekommt das Chatmodell die passenden Stellen und nennt sie als Quelle. Gerechnet wird nur im Leerlauf und am Netzteil; nichts verlässt diesen Computer.',
  },
  dictation: {
    chipLabel: 'Diktieren (nicht verfügbar)',
    chipNotApproved: 'Diktieren (nicht freigegeben)',
  },
  onboarding: {
    notHere: 'Auf diesem Computer in dieser Version nicht verfügbar: {features}.',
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
      img2img: 'von einem Foto ausgehen',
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
  },
}
