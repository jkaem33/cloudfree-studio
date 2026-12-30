/** The file format an answer is shown in first: the one the question asked for, else Word. */
export function askedFormat(question: string | undefined): 'docx' | 'xlsx' | 'pptx' {
  const text = question ?? ''
  if (/power\s?point|pptx|pr(ä|ae)sentation|presentation|\bfolien\b|\bslides?\b|\bslide deck\b/i.test(text)) return 'pptx'
  if (/\bexcel\b|xlsx|spreadsheet|tabellenkalkulation/i.test(text)) return 'xlsx'
  return 'docx'
}
