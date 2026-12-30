// @vitest-environment jsdom
import { expect, it } from 'vitest'
import { filterSettings } from './settingsSearch'

const page = () => {
  const body = document.createElement('div')
  body.innerHTML = `
    <div class="set-group"><p class="set-group__title">Allgemein</p>
      <section class="set-sec"><h2>Darstellung</h2><div class="set-row">Farbschema hell dunkel</div><div class="set-row">Größe der Schrift</div></section></div>
    <div class="set-group"><p class="set-group__title">Deine Daten</p>
      <section class="set-sec"><h2>Sicherung</h2><p>Zuletzt auf der Platte Berta</p><div class="set-row">Automatisch</div><div class="set-row">Prüfen</div></section></div>`
  return body
}
const shown = (body: HTMLElement) => [...body.querySelectorAll<HTMLElement>('.set-row')].filter((r) => !r.hidden && !r.closest<HTMLElement>('.set-sec')!.hidden).map((r) => r.textContent)

it.each([
  ['', ['Farbschema hell dunkel', 'Größe der Schrift', 'Automatisch', 'Prüfen']],
  ['dunkel', ['Farbschema hell dunkel']],
  // any order, with or without umlauts
  ['schrift groesse', ['Größe der Schrift']],
  ['grosse', ['Größe der Schrift']],
  // the name of a section or a group brings all of it
  ['sicherung', ['Automatisch', 'Prüfen']],
  ['deine daten', ['Automatisch', 'Prüfen']],
  // something in a section that is no row: the section as a whole
  ['berta', ['Automatisch', 'Prüfen']],
  ['xyz', []],
])('finds %j', (query, rows) => {
  const body = page()
  expect(filterSettings(body, query)).toBe(rows.length > 0)
  expect(shown(body)).toEqual(rows)
})

it('hides a group without a hit, and brings everything back', () => {
  const body = page()
  filterSettings(body, 'dunkel')
  expect([...body.querySelectorAll('.set-group')].map((g) => g.classList.contains('is-empty'))).toEqual([false, true])
  filterSettings(body, '')
  expect(body.querySelector('.is-empty')).toBeNull()
  expect(shown(body)).toHaveLength(4)
})

it('finds a section by other words for it, and shows it whole', () => {
  const body = page()
  const alike = { Sicherung: 'Backup Umzug' }
  expect(filterSettings(body, 'backup', alike)).toBe(true)
  expect(shown(body)).toEqual(['Automatisch', 'Prüfen'])
  expect(filterSettings(body, 'backup')).toBe(false)
})
