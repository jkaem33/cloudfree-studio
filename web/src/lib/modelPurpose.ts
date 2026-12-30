/** What a person wants to do: the Models page is ordered by these, and other places open it at one. */
export const MODEL_PURPOSES = ['chat', 'image', 'video', 'voice', 'knowledge'] as const
export type ModelPurpose = (typeof MODEL_PURPOSES)[number]
