/** Folded for comparing: "Größe" is found by "groesse" and "grosse" as well. */
const plain = (text: string) =>
  text.toLowerCase().replace(/ä/g, 'ae').replace(/ö/g, 'oe').replace(/ü/g, 'ue').replace(/ß/g, 'ss')
const short = (text: string) => plain(text).replace(/ae/g, 'a').replace(/oe/g, 'o').replace(/ue/g, 'u')

const has = (text: string, words: string[]) => {
  const long = plain(text), brief = short(text)
  return words.every((w) => long.includes(plain(w)) || brief.includes(short(w)))
}

const label = (row: HTMLElement) => row.querySelector('.set-row__label')?.textContent?.trim() ?? ''
export const sectionTitle = (section: HTMLElement) => section.querySelector('h2')?.textContent?.trim() ?? ''
const groupTitle = (section: HTMLElement) => section.closest('.set-group')?.querySelector('.set-group__title')?.textContent?.trim() ?? ''

/** How well a name fits: 4 it is what was typed, 3 it begins with it, 2 one of its words does, 1 it has it somewhere, 0 something else fits. */
const nameScore = (name: string, query: string, words: string[]) => Math.max(...[plain, short].map((fold) => {
  const is = fold(name), asked = fold(query)
  if (is === asked) return 4
  if (is.startsWith(asked)) return 3
  return ` ${is.replace(/[^\p{L}\p{N}]+/gu, ' ')}`.includes(` ${asked}`) ? 2 : has(name, words) ? 1 : 0
}))

/** Puts them into this order where they stand. Only when it is another one: what moves would lose the focus. */
function arrange(nodes: HTMLElement[]) {
  const now = [...nodes].sort((a, b) => (a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1))
  if (now.every((node, i) => node === nodes[i])) return
  const focus = document.activeElement
  const end = now.at(-1)!.nextSibling
  for (const node of nodes) node.parentElement!.insertBefore(node, end)
  if (focus instanceof HTMLElement && focus !== document.activeElement) focus.focus({ preventScroll: true })
}

/**
 * Shows only what the search is about: whole sections whose name fits, otherwise their fitting rows, the best first.
 * Words may stand in any order. `alike` has other words for a section or a row, by its name: what people type for it.
 * `order`: the names of the sections as the page has them, to go back to. True when something is left.
 */
export function filterSettings(body: HTMLElement | null, query: string, alike: Record<string, string> = {}, order: readonly string[] = []): boolean {
  const typed = query.trim()
  const words = typed.split(/\s+/).filter(Boolean)
  const all = [...(body?.querySelectorAll<HTMLElement>('.set-sec') ?? [])].map((section) => {
    const name = sectionTitle(section), group = groupTitle(section)
    const rows = [...section.querySelectorAll<HTMLElement>('.set-row')]
    // the name of the group helps ("data backup"), but alone it does not bring everything in it
    const fits = (text: string) => !words.length || (has(`${text} ${group}`, words) && words.some((w) => has(text, [w])))
    const whole = fits(name) || plain(typed) === plain(group)
    const named = whole ? rows : rows.filter((row) => fits(`${name} ${row.textContent} ${alike[label(row)] ?? ''}`))
    const shown = whole || named.length > 0 || fits(`${section.textContent} ${alike[name] ?? ''}`)
    // the name of the section counts a little more than that of a row
    const score = !typed ? 0 : Math.max(...[name, ...named.map(label)].map((text, i) => 2 * nameScore(text, typed, words) + (i ? 0 : 1)))
    return { section, name, group, rows, named, shown, score }
  })
  // nothing of its own: then what stands under a group of this name
  if (!all.some((s) => s.shown)) for (const s of all) if (has(s.group, words)) Object.assign(s, { shown: true, named: s.rows })
  for (const { section, rows, named, shown } of all) {
    section.hidden = !shown
    // nothing fits by itself, but the section does (an address, a list): show it as a whole
    for (const row of rows) row.hidden = shown && named.length > 0 && !named.includes(row)
  }
  const place = (name: string) => (order.includes(name) ? order.indexOf(name) : order.length)
  all.sort((a, b) => b.score - a.score || place(a.name) - place(b.name))
  const groups = new Set(all.flatMap(({ section }) => section.closest<HTMLElement>('.set-group') ?? []))
  arrange([...groups])
  for (const group of groups) arrange(all.flatMap(({ section }) => (section.parentElement === group ? section : [])))
  for (const group of body?.querySelectorAll('.set-group') ?? []) group.classList.toggle('is-empty', !group.querySelector('.set-sec:not([hidden])'))
  return all.some((s) => s.shown)
}
