/**
 * Finds typical sensitive spots in the text field: mail addresses, IBANs, card numbers, access keys and
 * values behind words such as "password". It cannot recognize names, addresses or confidential content.
 * The person sees the result and decides; the original stays until then.
 */
const MASK = '[•••]'

const digits = (text: string) => text.replace(/[^0-9]/g, '')

/** ISO 7064 (mod 97): a random letter-and-digit code is not masked as an IBAN. */
function validIban(raw: string): boolean {
  const iban = raw.replace(/[\s-]/g, '').toUpperCase()
  if (iban.length < 15 || iban.length > 34) return false
  let rest = 0
  for (const char of iban.slice(4) + iban.slice(0, 4)) {
    const value = parseInt(char, 36)
    rest = (rest * (value > 9 ? 100 : 10) + value) % 97
  }
  return rest === 1
}

/** Luhn check: an order number of the same length is not masked as a card. */
function validCard(raw: string): boolean {
  const number = digits(raw)
  if (number.length < 13 || number.length > 19 || /^(\d)\1+$/.test(number)) return false
  let sum = 0
  for (let i = 0; i < number.length; i++) {
    let n = Number(number[number.length - 1 - i])
    if (i % 2) n = n > 4 ? n * 2 - 9 : n * 2
    sum += n
  }
  return sum % 10 === 0
}

/** The longest valid IBAN at the start of `found`: the pattern may have taken the next word with it. */
function maskIban(found: string): string {
  for (let end = found.length; end >= 15; end--) {
    if (/[\s-]/.test(found[end - 1]) || /[A-Z0-9]/i.test(found[end] ?? '')) continue
    if (validIban(found.slice(0, end))) return MASK + found.slice(end)
  }
  return found
}

const SECRET = '(?:pass(?:word|wort|phrase|code)|kennwort|geheimnis|secret|(?:api|access|private|secret)[ _-]?key|(?:api|zugangs)[ _-]?schlüssel|token|pin|tan)'

/** Runs at every change of the message: no pattern may look through the same part of a long text again and again. */
export function redactDraft(text: string): string {
  return text
    .replace(/(?<![\p{L}\p{N}])[\p{L}\p{N}._%+-]{1,64}@[\p{L}\p{N}.-]{1,190}\.\p{L}{2,24}(?![\p{L}\p{N}])/gu, MASK)
    .replace(/-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)/g, MASK)
    .replace(/(?<![\p{L}\p{N}])[A-Z]{2}\d{2}(?:[ -]?[A-Z0-9]){11,30}(?![\p{L}\p{N}])/giu, maskIban)
    .replace(/(?<![\p{L}\p{N}.,])\d(?:[ -]?\d){12,18}(?![\p{L}\p{N}])/gu, (found) => (validCard(found) ? MASK : found))
    .replace(/(?<![\p{L}\p{N}])(?:sk-|sk_live_|rk_live_|gh[opsur]_|github_pat_|glpat-|xox[abprs]-|hf_|AKIA|ASIA|AIza)[\w-]{12,}/gu, MASK)
    .replace(/(?<![\p{L}\p{N}])eyJ(?:(?![-_]eyJ)[\w-]){8,}\.[\w-]{8,}\.[\w-]*/gu, MASK)
    .replace(/\b(Bearer\s+)(?!\[•••\])[^\s,;]+/gi, `$1${MASK}`)
    .replace(new RegExp(`(?<![\\p{L}\\p{N}])(${SECRET}["']?\\s*(?:[:=]|(?:ist|lautet|is)(?=\\s+[^\\s,;]*[^\\p{L}\\s,;.!?]))\\s*)(?!\\[•••\\])(?:"[^"\\n]+"|'[^'\\n]+'|„[^“\\n]{1,1000}“|[^\\s,;]+)`, 'giu'), `$1${MASK}`)
}
