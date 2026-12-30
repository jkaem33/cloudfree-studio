import { expect, it } from 'vitest'
import { redactDraft } from './redact'

const M = '[•••]'

it('redacts selected draft patterns without changing the rest', () => {
  const clean = redactDraft('Test A@example.invalid DE89 3704 0044 0532 0130 00 Token=synthetic')
  expect(clean).toBe(`Test ${M} ${M} Token=${M}`)
  expect(redactDraft(clean)).toBe(clean)
  expect(redactDraft('Test 2026')).toBe('Test 2026')
})

it.each([
  ['{"password": "geheim geheim"}', `{"password": ${M}}`],
  ['Kennwort: Sommer!2026', `Kennwort: ${M}`],
  ['Das Passwort lautet Sommer!2026, danke', `Das Passwort lautet ${M}, danke`],
  ["api_key='abc def'", `api_key=${M}`],
  ['Mail an jörg.müller@bücher.example bitte', `Mail an ${M} bitte`],
  ['Konto AT61 1904 3002 3457 3201 und mehr', `Konto ${M} und mehr`],
  ['GB82WEST12345698765432', M],
  ['Karte 4111 1111 1111 1111 bis 12/28', `Karte ${M} bis 12/28`],
  ['Schlüssel ghp_abcdefghijklmnopqrstuvwxyz0123456789', `Schlüssel ${M}`],
  ['AKIAIOSFODNN7EXAMPLE', M],
  ['Authorization: Bearer abc.def', `Authorization: Bearer ${M}`],
  ['Zugang my_eyJhbGciOiJI.eyJzdWIiOiIx.c2lnbmF0-dXJl_x fertig', `Zugang my_${M} fertig`],
  ['Passwort: „drei kleine Worte“ bitte', `Passwort: ${M} bitte`],
])('finds %s', (draft, expected) => {
  expect(redactDraft(draft)).toBe(expected)
  expect(redactDraft(expected)).toBe(expected)
})

it.each([
  'Bestellung 1234567890123456 ist da',
  'AB12 CDEF 3456 7890 1234 ist eine Seriennummer',
  'Der Tokenizer: schnell und klein',
  'Wir spinnen: jeder für sich',
  '31.12.2026, 14:30 Uhr, 1.250.000,00 EUR',
  'Pinnwand: neu',
  'Das Passwort ist falsch.',
  'The token is expired, sorry',
])('leaves %s alone', (draft) => expect(redactDraft(draft)).toBe(draft))

it('stays fast on long text', () => {
  const start = performance.now()
  redactDraft('a.b-c_d%e+'.repeat(20_000))
  redactDraft('DE12 '.repeat(20_000))
  redactDraft('1 '.repeat(40_000))
  expect(performance.now() - start).toBeLessThan(1000)
  // starts of a key and of a quoted password that never end
  redactDraft('_eyJ'.repeat(100_000))
  redactDraft('-eyJaaaaaaaa'.repeat(40_000))
  redactDraft('pin:„ '.repeat(60_000))
  expect(performance.now() - start).toBeLessThan(6000)
})
