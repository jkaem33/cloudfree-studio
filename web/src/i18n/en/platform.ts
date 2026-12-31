/**
 * What runs on which computer (2.0): why a feature is off on Windows or Linux, the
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
      engine_missing: 'The chat needs the llama.cpp engine, the program that runs the model. Download it on the Models page.',
      model_missing: 'No chat model is installed yet. Add one on the Models page.',
    },
    /** Mac: engine and image model come as one download. */
    mac: {
      images: 'No image model is ready yet. Add one on the Models page, together with its engine.',
      upscale: 'The model that enlarges images is not installed yet. Add it on the Models page.',
    },
    images: {
      platform: 'Images are not available on {os} in this version.',
      engine_missing: 'Images need the stable-diffusion.cpp engine, the program that runs the image model. Download it on the Models page.',
      model_missing: 'Images need an image model. Download one on the Models page.',
      not_approved: 'The image model is not approved in the Enterprise mode. Ask your IT to approve it.',
      license: 'The image model needs your acceptance of its license. Open the Models page.',
      hardware: 'This computer has too little memory for the image model.',
    },
    upscale: {
      platform: 'Enlarging is not available on {os} in this version.',
      engine_missing: 'Enlarging needs the program for images (stable-diffusion.cpp). Download it on the Models page.',
      model_missing: 'Enlarging needs a model of its own. Download Real-ESRGAN on the Models page.',
      not_approved: 'The model that enlarges images is not approved in the Enterprise mode. Ask your IT to approve it.',
    },
    knowledge: {
      platform: 'Knowledge search is not available on {os} in this version.',
      engine_missing: 'Knowledge search needs the llama.cpp engine. Download it on the Models page.',
      model_missing: 'Knowledge search needs its own model. Download “Qwen3 Embedding 0.6B” on the Models page.',
      not_approved: 'The model for the knowledge search is not approved in the Enterprise mode. Ask your IT to approve it.',
    },
    dictation: {
      platform: 'Dictation is not available on {os} in this version.',
      model_missing: 'Dictation needs a Whisper model. Download “Whisper Small” on the Models page.',
      not_approved: 'The dictation model is not approved in the Enterprise mode. Ask your IT to approve it.',
    },
    helper: {
      platform: 'The small helper model is not available on {os} in this version.',
      engine_missing: 'Chat titles and better image descriptions need the llama.cpp engine. Download it on the Models page.',
      model_missing: 'Chat titles and better image descriptions need a small chat model. Download “Qwen3.5 4B” (GGUF) on the Models page.',
      not_approved: 'The helper model is not approved in the Enterprise mode. Ask your IT to approve it.',
    },
    describe: {
      platform: 'Image descriptions for the gallery search are not available on {os} in this version.',
      engine_missing: 'Image descriptions need the llama.cpp engine. Download it on the Models page.',
      model_missing: 'Image descriptions need a small chat model that can look at images. Download “Qwen3.5 4B” (GGUF) on the Models page.',
      not_approved: 'The helper model with image understanding is not approved in the Enterprise mode. Ask your IT to approve it.',
    },
    generic: 'Not available right now.',
  },
  /** The engine build is made for a graphics card, but the chat model runs on the processor (llm.cpu_reason). */
  cpu: {
    pill: 'on the processor',
    cuda_runtime_missing: 'The chat runs on the processor and is slow: the engine lacks NVIDIA’s CUDA libraries. On the Models page, move llama.cpp to the Trash and download it again. The libraries now come with it.',
    driver_missing: 'The chat runs on the processor and is slow: the NVIDIA driver was not found (libcuda.so.1). Install the driver, then restart the computer.',
    no_device: 'The chat runs on the processor and is slow: llama.cpp found no usable graphics card. Check the graphics driver, on NVIDIA with nvidia-smi, then restart the computer.',
  },
  feature: {
    chat: 'Chat',
    images: 'Images',
    upscale: 'Enlarging',
    knowledge: 'Knowledge search',
    dictation: 'Dictation',
    helper: 'Helper model',
    describe: 'Image descriptions',
  },
  /** The same inside a sentence ("Not in this version on Linux: dictation, …"). */
  featureInline: {
    chat: 'chat',
    images: 'images',
    upscale: 'enlarging',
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
    not_approved: 'Not approved',
  },
  section: {
    title: 'What runs on this computer',
    intro: 'Cloudfree Studio on {os}. Everything runs on this computer, offline. If something is off, the reason is next to it.',
    openModels: 'Open Models',
  },
  dictation: {
    chipLabel: 'Dictation (not available)',
    chipNotApproved: 'Dictation (not approved)',
  },
  onboarding: {
    notHere: 'Not available on this computer in this version: {features}.',
  },
  engine: {
    intro: 'The program that makes the images on this computer is called stable-diffusion.cpp. Steps and settings come from the image model.',
    build: 'Build',
    model: 'Image model',
    modelNone: 'None installed yet',
    upscaler: 'Enlarging',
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
      img2img: 'start from a photo',
      edit: 'change by instruction',
      inpaint: 'change a marked area',
      references: 'use reference photos',
    },
  },
  models: {
    removeBodyWindows: 'Files up to 1 GB ({size} in all) go to the Windows Recycle Bin. Bigger files go to a “.trash” folder next to them: Studio never deletes anything, so delete that folder in File Explorer to free the space.',
    useForImages: 'Use for images',
    switchedImage: '{name} now makes the images.',
    activeImage: '{name} makes the images.',
    activeImageNone: 'No image model is installed yet. Download one below.',
    engineGroup: {
      llamacpp: 'llama.cpp: chat and knowledge search',
      sdcpp: 'stable-diffusion.cpp: images',
      drawthings: 'Draw Things',
    },
  },
  tools: {
    maskOnly: 'Your image model changes only one area: paint over the part of the picture that should change.',
    referenceIgnored: 'This image model cannot use a reference photo, so it is left out. Use the photo as the starting picture, or choose an image model that can edit on the Models page.',
    upscaleUnavailable: 'Not available right now',
    upscaleNeedsModel: 'Needs Real-ESRGAN (Models page)',
    upscaleNeedsEngine: 'Needs the image engine (Models page)',
    upscaleNotHere: 'Not on {os} in this version',
  },
}
