/**
 * Texts built by src/lib/format.ts: presets, sizes, image kinds, job progress, loading lines.
 * English is the source: every key here must also exist in ../de/format.ts.
 */
export const format = {
  preset: {
    entwurf: 'Draft',
    final: 'Final',
  },
  size: {
    quer: 'Landscape',
    hoch: 'Portrait',
    quadrat: 'Square',
    breit: 'Wide',
    story: 'Story',
    iphone: 'iPhone wallpaper',
  },
  art: {
    verfeinern: 'Refined',
    bearbeiten: 'Edited',
    retusche: 'Retouched',
    hochskalieren: '{factor}×',
    vorlage: 'From photo',
  },
  action: {
    verfeinern: 'Refining{from}',
    bearbeiten: 'Changing{from}',
    retusche: 'Retouching{from}',
    hochskalieren: 'Upscaling{from} {factor}×',
    vorlage: 'From your photo',
  },
  progress: {
    unloading: 'Unloading Qwen from memory …',
    loadingModel: 'Loading model …',
    saving: 'Saving …',
    starting: 'Starting …',
    step: 'Step {step} of {steps}',
    stepApprox: 'Step ~{step} of {steps}',
    almostDone: 'almost done',
    overdue: 'taking longer than estimated',
    left: '{time} left',
    leftApprox: '~{time} left',
    doneAt: 'done around {time}',
    chipWarm: 'Chip warm · {seconds} s/step',
  },
  short: {
    unloading: 'Qwen unloading',
    loadingModel: 'loading model',
    saving: 'saving',
    starting: 'starting',
  },
  loading: {
    helper: 'Loading {name} · {seconds} s',
    vision: 'Qwen is loading with image understanding · {seconds} s (up to ~1 min the first time)',
    chat: 'Loading Qwen · {seconds} s (up to ~1 min the first time)',
  },
  engine: {
    missing: 'Missing: {models}',
  },
}
