/** What a description for the image model speaks of, always in English; two of these in one paragraph are no coincidence. */
const PICTURE = /\b(photo(?:graph(?:y|ic)?|realis(?:m|tic))?|illustration|painting|water-?colou?r|sketch|render(?:ing)?|cinematic|portrait|close-?up|(?:wide|macro|aerial|full-body|low-angle) shot|wide-?angle|lens|\d{2}mm|bokeh|depth of field|(?:soft|warm|golden|natural|dramatic|studio|diffused|ambient|morning|evening) (?:sun)?light(?:ing)?|golden hour|lighting|composition|foreground|background|palette|textures?|style of|minimalist|isometric|vintage|hyper-?realistic|highly detailed|detailed|vibrant|pastel|silhouette|backdrop)\b/gi

/** Is a block without a language a description for a picture? Letters, lists and templates stand in such blocks too. */
export function isImagePrompt(text: string): boolean {
  const one = text.trim()
  const words = one.split(/\s+/).length
  if (/\n/.test(one) || words < 8 || words > 260) return false
  return new Set(one.match(PICTURE)?.map((word) => word.toLowerCase())).size >= 2
}
