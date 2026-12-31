/** The source of a formula that comes from the clipboard, copied from the chat or from a page. */

const ACCENTS: Record<string, string> = { 'ˉ': 'bar', '‾': 'overline', '^': 'hat', '~': 'tilde', '˙': 'dot', '¨': 'ddot', '⃗': 'vec' }

const FUNCTIONS = /^((sin|cos|tan|cot)h?|sec|csc|log|ln|lg|exp|lim|max|min|sup|inf|det|gcd|dim|ker|arg|arc(sin|cos|tan))$/

/** Some browsers leave only how the formula is built and take its source away: then it is written anew. */
export function mathSource(el: Element): string {
  const given = el.querySelector('annotation[encoding="application/x-tex"]')?.textContent
  const math = el.matches('math') ? el : el.querySelector('math')
  return (given ?? (math ? built(math) : el.textContent!)).trim()
}

function built(el: Element): string {
  const parts = [...el.children].map(built)
  const [a = '', b = '', c = ''] = parts
  const base = /^(.|\\[a-z]+ )$/.test(a) ? a : `{${a}}` // in braces a sum is no longer one
  // U+2061 stands unseen between a function and what it is of
  const words = el.textContent!.replaceAll('\u2061', '').replace(/[{}%#&$_]/g, '\\$&')
  switch (el.localName) {
    case 'mfrac': return `\\frac{${a}}{${b}}`
    case 'msqrt': return `\\sqrt{${parts.join('')}}`
    case 'mroot': return `\\sqrt[${b}]{${a}}`
    case 'msup': return `${base}^{${b}}`
    case 'msub': case 'munder': return `${base}_{${b}}`
    case 'msubsup': case 'munderover': return `${base}_{${b}}^{${c}}`
    case 'mover': return ACCENTS[b] ? `\\${ACCENTS[b]}{${a}}` : `\\overset{${b}}{${a}}`
    case 'mtable': return `\\begin{matrix}${parts.join(' \\\\ ')}\\end{matrix}`
    case 'mtr': return parts.join(' & ')
    case 'mn': return words.replaceAll(',', '{,}')
    case 'mtext': return `\\text{${words}}`
    case 'mi': return FUNCTIONS.test(words) ? `\\${words} ` : /^[a-z]{2,}$/i.test(words) ? `\\operatorname{${words}}` : words
    default: return el.children.length ? parts.join('') : words
  }
}
