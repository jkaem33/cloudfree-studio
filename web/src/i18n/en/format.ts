/**
 * Texts built by src/lib/format.ts: sizes, image kinds, job progress, loading lines.
 * English is the source: every key here must also exist in ../de/format.ts.
 */
export const format = {
  /** What every rendered result is called. */
  image: 'Image',
  size: {
    quer: 'Landscape',
    hoch: 'Portrait',
    quadrat: 'Square',
    breit: 'Wide',
    story: 'Story',
    iphone: 'iPhone wallpaper',
  },
  art: {
    bearbeiten: 'Edited',
    retusche: 'Retouched',
    hochskalieren: '{factor}×',
    vorlage: 'From photo',
    werkzeug: 'Workspace',
    editor: 'Image editor',
  },
  action: {
    bearbeiten: 'Changing{from}',
    retusche: 'Retouching{from}',
    hochskalieren: 'Enlarging{from} {factor}×',
    vorlage: 'From your photo',
  },
  progress: {
    unloading: 'Unloading the chat model from memory …',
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
    chipWarm: 'Computer warm · {seconds} s per step',
  },
  short: {
    unloading: 'Freeing memory',
    loadingModel: 'loading model',
    saving: 'saving',
    starting: 'starting',
  },
  loading: {
    helper: 'Loading {name} · {seconds} s',
    vision: '{name} is loading with image understanding · {seconds} s (up to ~1 min the first time)',
    chat: '{name} is loading · {seconds} s (up to ~1 min the first time)',
    /** {name} while no model is chosen: starts a sentence. */
    noName: 'The chat model',
  },
  engine: {
    missing: 'Missing: {models}',
  },
}
