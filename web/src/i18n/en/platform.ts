/**
 * What runs on which computer (2.0): features that are not available on Windows or Linux, the
 * image engine stable-diffusion.cpp, engine builds per graphics card (lib/platform.ts and the
 * components that use it). English is the source of truth; ../de/platform.ts mirrors every key.
 */
export const platform = {
  os: {
    macos: 'macOS',
    windows: 'Windows',
    linux: 'Linux',
    unknown: 'this system',
  },
  /** Why a feature is not usable here, per feature and reason code (features.*.reason). */
  reason: {
    chat: {
      platform: 'Chat is not available on {os} in this version.',
      engine_missing: 'The chat needs the llama.cpp engine. Download it on the Models page.',
      model_missing: 'No chat model is installed yet. Download one on the Models page.',
    },
    images: {
      platform: 'Images are not available on {os} in this version.',
      engine_missing: 'Images need the stable-diffusion.cpp engine. Download it on the Models page.',
      model_missing: 'Images need an image model. Download one on the Models page.',
      license: 'The image model needs your acceptance of its license. Open the Models page.',
      hardware: 'This computer has too little memory for the image model.',
    },
    upscale: {
      platform: 'Upscaling is not available on {os} in this version.',
      engine_missing: 'Upscaling needs the stable-diffusion.cpp engine. Download it on the Models page.',
      model_missing: 'Upscaling needs the upscaling model. Download Real-ESRGAN on the Models page.',
    },
    knowledge: {
      platform: 'Knowledge search is not available on {os} in this version.',
      engine_missing: 'Knowledge search needs the llama.cpp engine. Download it on the Models page.',
      model_missing: 'Knowledge search needs its embedding model. Download “Qwen3 Embedding 0.6B” on the Models page.',
    },
    dictation: {
      platform: 'Dictation needs a Mac with Apple silicon in this version of Cloudfree Studio.',
      model_missing: 'The dictation model is not installed.',
    },
    helper: {
      platform: 'The small helper model needs a Mac with Apple silicon in this version.',
      model_missing: 'The helper model is not installed.',
    },
    describe: {
      platform: 'Image descriptions for the gallery search need a Mac with Apple silicon in this version.',
      model_missing: 'The helper model with image understanding is not installed.',
    },
    generic: 'Not available right now.',
  },
  feature: {
    chat: 'Chat',
    images: 'Images',
    upscale: 'Upscaling',
    knowledge: 'Knowledge search',
    dictation: 'Dictation',
    helper: 'Helper model',
    describe: 'Image descriptions',
  },
  /** The same inside a sentence ("Not in this version on Linux: dictation, …"). */
  featureInline: {
    chat: 'chat',
    images: 'images',
    upscale: 'upscaling',
    knowledge: 'knowledge search',
    dictation: 'dictation',
    helper: 'the helper model',
    describe: 'image descriptions',
  },
  state: {
    ready: 'Ready',
    platform: 'Not on {os} in this version',
    engine_missing: 'Engine not installed',
    model_missing: 'Model not installed',
    license: 'License not accepted',
    not_ready: 'Not ready',
    hardware: 'Not enough memory',
  },
  section: {
    title: 'What runs on this computer',
    intro: 'Cloudfree Studio on {os}. Features that need a Mac with Apple silicon are off in this version; everything else runs here, offline.',
    openModels: 'Open Models',
  },
  knowledge: {
    indexHint: 'Cloudfree Studio reads PDF, TXT and Markdown in the folders below. With “Knowledge” in the chat, Qwen gets the matching passages and cites them as sources. It only works in idle time and on power; nothing leaves this computer.',
  },
  dictation: {
    chipLabel: 'Dictation (needs a Mac)',
  },
  onboarding: {
    notHere: 'Not in this version on {os}: {features}. They need a Mac with Apple silicon.',
  },
  engine: {
    intro: 'stable-diffusion.cpp renders on this computer, one program run per image. Steps and settings come from the image model.',
    build: 'Build',
    model: 'Image model',
    modelNone: 'None installed yet',
    upscaler: 'Upscaling',
    upscaleReady: '2× and 4× (Real-ESRGAN)',
    upscaleMissing: 'Not installed',
    abilities: 'Can',
    variant: {
      cuda: 'NVIDIA CUDA',
      vulkan: 'Vulkan (graphics card)',
      cpu: 'Processor only (CPU)',
      metal: 'Metal',
      rocm: 'AMD ROCm',
      unknown: 'Unknown',
    },
    ability: {
      img2img: 'refine and start from a photo',
      edit: 'change by instruction',
      inpaint: 'change a marked area',
      references: 'use reference photos',
    },
  },
  models: {
    removeBodyWindows: 'Files up to 1 GB ({size} in all) go to the Windows Recycle Bin. Bigger files go to a “.trash” folder next to them: Studio never deletes anything, so delete that folder in File Explorer to free the space.',
    useForImages: 'Use for images',
    switchedImage: '{name} now renders the images.',
    activeImage: '{name} renders the images.',
    activeImageNone: 'No image model is installed yet. Download one below.',
    imageTitle: 'Image model',
    engineGroup: {
      llamacpp: 'llama.cpp: chat and knowledge search',
      sdcpp: 'stable-diffusion.cpp: images',
      drawthings: 'Draw Things',
    },
    engineGroupHint: 'One build per graphics card. Studio downloads the one marked “Recommended” with a model that needs it; the others are there in case it does not start.',
  },
  tools: {
    maskOnly: 'This image model changes only a marked area: paint over the part to change.',
    referenceIgnored: 'This image model cannot use a reference photo, so it is left out. Use the photo as the starting picture, or choose an image model that can edit on the Models page.',
    upscaleUnavailable: 'Not available right now',
    upscaleNeedsModel: 'Needs Real-ESRGAN (Models page)',
    upscaleNeedsEngine: 'Needs the image engine (Models page)',
    upscaleNotHere: 'Not on {os} in this version',
    fresh: 'Rather render from scratch (~{time}, a different image)',
  },
}
