/** Folded for comparing: "Größe" is found by "groesse" and "grosse" as well. */
const plain = (text: string) =>
  text.toLowerCase().replace(/ä/g, 'ae').replace(/ö/g, 'oe').replace(/ü/g, 'ue').replace(/ß/g, 'ss')
const short = (text: string) => plain(text).replace(/ae/g, 'a').replace(/oe/g, 'o').replace(/ue/g, 'u')

const has = (text: string, words: string[]) => {
  const long = plain(text), brief = short(text)
  return words.every((w) => long.includes(plain(w)) || brief.includes(short(w)))
}

/**
 * Shows only what the search is about: whole sections whose name fits, otherwise their fitting rows.
 * Words may stand in any order. `alike` has other words for a section or a row, by its name: what people type for it.
 * True when something is left.
 */
export function filterSettings(body: HTMLElement | null, query: string, alike: Record<string, string> = {}): boolean {
  const words = query.trim().split(/\s+/).filter(Boolean)
  let shown = 0
  for (const section of body?.querySelectorAll<HTMLElement>('.set-sec') ?? []) {
    const rows = [...section.querySelectorAll<HTMLElement>('.set-row')]
    const group = section.closest('.set-group')?.querySelector('.set-group__title')?.textContent ?? ''
    const name = section.querySelector('h2')?.textContent?.trim() ?? ''
    const title = name + ' ' + group
    const whole = has(title, words)
    const named = (row: HTMLElement) => alike[row.querySelector('.set-row__label')?.textContent?.trim() ?? ''] ?? ''
    const fits = whole ? rows : rows.filter((row) => has(`${title} ${row.textContent ?? ''} ${named(row)}`, words))
    section.hidden = !whole && !fits.length && !has((section.textContent ?? '') + ' ' + title + ' ' + (alike[name] ?? ''), words)
    // nothing fits by itself, but the section does (an address, a list): show it as a whole
    for (const row of rows) row.hidden = !section.hidden && !!fits.length && !fits.includes(row)
    if (!section.hidden) shown++
  }
  for (const group of body?.querySelectorAll<HTMLElement>('.set-group') ?? [])
    group.classList.toggle('is-empty', !group.querySelector('.set-sec:not([hidden])'))
  return shown > 0
}
