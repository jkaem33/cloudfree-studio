import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { NOTE_MAX, chatToMarkdown, markdownFileName, noteDraftFrom, rememberDraft } from './chatExport'
import { setLang } from '../i18n'

describe('chatToMarkdown in English', () => {
  it('writes title, turns, marks and sources like the server export', () => {
    const md = chatToMarkdown('Rent', [
      { role: 'user', content: 'How much is the rent?', wissen: [{ n: 1, rel: 'lease.pdf', seite: 3 }, { n: 2, rel: 'note.md', zeile: 4 }] },
      { role: 'assistant', content: 'Half', stats: { finish_reason: 'length', model: 'Gemma 3 12B' } },
      { role: 'assistant', content: 'Gone', interrupted: true },
      { role: 'user', content: 'See this', documents: [{ name: 'Lease.pdf', kind: 'pdf', pages_total: 1 }], images: [{ name: 'a.png' }, { name: 'b.png' }] },
    ])
    expect(md).toContain('# Rent\n\n## You\n\n_Sources: [1] lease.pdf, p. 3; [2] note.md, from line 4_')
    expect(md).toContain('## Gemma 3 12B\n\nHalf\n\n_(Answer cut short)_')
    expect(md).toContain('## Answer\n\nGone\n\n_(Stopped)_')
    expect(md).toContain('_Attached: Lease.pdf (1 page)_\n\n_Images: a.png, b.png_\n\nSee this')
  })
  it('writes times as people read them, and a question that is only a picture', () => {
    const at = new Date(2026, 11, 31, 14, 24).toISOString()
    const messages = [{ role: 'user' as const, content: '', created_at: at, images: [{ name: 'a.png' }] }, { role: 'assistant' as const, content: 'A dog', created_at: at }]
    expect(chatToMarkdown('Photo', messages)).toBe(
      '# Photo\n\n## You · Dec 31, 2026, 2:24 PM\n\n_Image: a.png_\n\n## Answer · Dec 31, 2026, 2:24 PM\n\nA dog\n',
    )
    setLang('de', { persist: false })
    expect(chatToMarkdown('Foto', messages)).toContain('## Du · 31.12.2026, 14:24\n')
    setLang('en', { persist: false })
  })
  it('a question as JSON is readable text in an answer and stays as written in your own words', () => {
    const ask = '{"question": "Tea or coffee?", "options": ["Tea", "Coffee"]}'
    const md = chatToMarkdown('Drinks', [{ role: 'user', content: ask }, { role: 'assistant', content: `Sure.\n\n${ask}` }])
    expect(md).toContain(`## You\n\n${ask}`)
    expect(md.split('## Answer')[1]).not.toContain('"options"')
    expect(md.split('## Answer')[1]).toContain('- Coffee')
  })
  it('puts persona and summary of a continued chat on top', () => {
    expect(chatToMarkdown('Parser', [], { persona: 'Code', summary: 'CSV', summary_of: { title: 'Parser' } })).toContain(
      '_Persona: Code_\n\n> Continues “Parser”. Summary:\n>\n> CSV',
    )
    expect(chatToMarkdown('Parser', [], { summary: 'CSV' })).toContain('> Continues an earlier chat. Summary:')
  })
})

describe('chatToMarkdown in German', () => {
  beforeEach(() => setLang('de', { persist: false }))
  afterEach(() => setLang('en', { persist: false }))
  it('writes title, turns and marks without thinking', () => {
    const md = chatToMarkdown('Steuer', [
      { role: 'user', content: 'Wie lange aufbewahren?' },
      { role: 'assistant', content: 'Zehn Jahre.  \n', stats: { finish_reason: 'stop' } },
      { role: 'assistant', content: 'Halb', stats: { finish_reason: 'length' } },
      { role: 'assistant', content: 'Weg', interrupted: true },
      { role: 'assistant', content: '' },
    ])
    expect(md).toBe(
      '# Steuer\n\n## Du\n\nWie lange aufbewahren?\n\n## Antwort\n\nZehn Jahre.\n\n## Antwort\n\nHalb\n\n_(Antwort gekürzt)_\n\n## Antwort\n\nWeg\n\n_(Abgebrochen)_\n',
    )
  })

  it('lists the passages from your folders with the plain numbers of the screen', () => {
    const md = chatToMarkdown('Miete', [
      { role: 'user', content: 'Wie hoch ist die Miete?', wissen: [{ n: 1, rel: 'Verträge/miete.pdf', seite: 3 }, { n: 2, rel: 'notiz.md', zeile: 4 }] },
      { role: 'assistant', content: '840 Euro ([W1]), auch [W1, W2] und [W7].\n\n`[W1]`' },
      { role: 'user', content: 'Was heißt [W1]?' },
      { role: 'assistant', content: 'Das ist [W1].' },
    ])
    expect(md).toContain('_Fundstellen: [1] Verträge/miete.pdf, S. 3; [2] notiz.md, ab Zeile 4_')
    expect(md).toContain('840 Euro [1], auch [1] [2] und [W7].\n\n`[W1]`')
    expect(md).toContain('Was heißt [W1]?\n\n## Antwort\n\nDas ist [W1].') // this question had no passages
  })
  it('puts persona and summary of a continued chat on top', () => {
    const md = chatToMarkdown('Parser · Fortsetzung', [], { persona: 'Code', summary: '- CSV\n\n- Tests', summary_of: { title: 'Parser' } })
    expect(md).toContain('_Rolle: Code_')
    expect(md).toContain('> Fortsetzung von „Parser“. Zusammenfassung:\n>\n> - CSV\n>\n> - Tests')
  })
})

describe('markdownFileName', () => {
  it('drops characters a file name cannot hold', () => {
    expect(markdownFileName('A/B: "C"?', new Date(2026, 11, 16))).toBe('A B C (2026-12-16).md')
    expect(markdownFileName('   ', new Date(2026, 0, 2))).toBe('Chat (2026-01-02).md')
    expect(markdownFileName('Zahlt der Mieter…', new Date(2026, 0, 2))).toBe('Zahlt der Mieter (2026-01-02).md')
    expect(markdownFileName('Wort '.repeat(30), new Date(2026, 0, 2))).toBe(`${'Wort '.repeat(16)}(2026-01-02).md`)
    expect(markdownFileName('x'.repeat(100), new Date(2026, 0, 2))).toBe(`${'x'.repeat(80)} (2026-01-02).md`)
  })
})

describe('rememberDraft', () => {
  it('turns "merk dir …" into a note draft', () => {
    expect(rememberDraft('Merk dir, dass ich in Hamburg wohne.')).toBe('Ich wohne in Hamburg')
    expect(rememberDraft('merk dir dass ich kein Gluten essen darf')).toBe('Ich darf kein Gluten essen')
    expect(rememberDraft('merke dir: Ich trinke keinen Kaffee!')).toBe('Ich trinke keinen Kaffee')
    expect(rememberDraft('Bitte merk dir das: Mein Steuerberater heißt Weber')).toBe('Mein Steuerberater heißt Weber')
    expect(rememberDraft('Merk dir bitte meine Schuhgröße 44')).toBe('Meine Schuhgröße 44')
  })

  it('takes no time for a text full of dots', () => {
    const before = performance.now()
    rememberDraft('Merk dir, dass ich ' + '.'.repeat(1_000_000) + 'x wohne')
    rememberDraft('Remember that ' + '!'.repeat(1_000_000) + 'x')
    expect(performance.now() - before).toBeLessThan(10_000)
  }, 60_000)

  it.each([
    ['Merk dir bitte, dass ich Vegetarier bin und in Köln wohne.', 'Ich bin Vegetarier und wohne in Köln'],
    ['merk dir dass ich in Hamburg wohne und Rad fahre', 'Ich wohne in Hamburg und fahre Rad'],
    ['Merk dir, daß ich Vegetarier bin', 'Ich bin Vegetarier'],
    ['Merk dir: Daß mir Pünktlichkeit wichtig ist', 'Denk daran, dass mir Pünktlichkeit wichtig ist'],
    ['Merk dir, daß ich weiß, daß du ein Programm bist', 'Denk daran, dass ich weiß, daß du ein Programm bist'],
    ['Merk dir, dass ich in Köln wohne, aber in Bonn arbeite', 'Ich wohne in Köln, aber arbeite in Bonn'],
    ['Merk dir, dass ich Hunde und Katzen mag', 'Ich mag Hunde und Katzen'],
    ['Merk dir, dass ich montags und mittwochs arbeite', 'Ich arbeite montags und mittwochs'],
    ['Merk dir, dass ich eine Katze und einen Hund habe und kein Fleisch esse', 'Ich habe eine Katze und einen Hund und esse kein Fleisch'],
    ['Merk dir, dass ich morgens früh aufstehe', 'Ich stehe morgens früh auf'],
    ['Merk dir, dass ich gern ausführlich antworte', 'Ich antworte gern ausführlich'],
    ['Merk dir, dass wir zwei Kinder haben', 'Wir haben zwei Kinder'],
    ['Merk dir, dass meine Tochter Ida heißt', 'Meine Tochter heißt Ida'],
    ['Merk dir, dass meine Tochter Ida heißt und am 3. Mai Geburtstag hat', 'Meine Tochter heißt Ida und hat am 3. Mai Geburtstag'],
  ])('%s', (said, note) => expect(rememberDraft(said)).toBe(note))

  it('stays a whole sentence in the words of the person where the clause cannot be turned around safely', () => {
    expect(rememberDraft('merk dir, dass ich, wenn es regnet, Bus fahre')).toBe('Denk daran, dass ich, wenn es regnet, Bus fahre')
    expect(rememberDraft('Merk dir, dass ich gern alte und neue Filme mag')).toBe('Denk daran, dass ich gern alte und neue Filme mag')
    expect(rememberDraft('Merk dir, dass meine Schwester Anna in Köln wohnt')).toBe('Denk daran, dass meine Schwester Anna in Köln wohnt')
    expect(rememberDraft('Merk dir, dass mir Pünktlichkeit wichtig ist')).toBe('Denk daran, dass mir Pünktlichkeit wichtig ist')
    expect(rememberDraft('Merk dir, dass ich abends abstürze')).toBe('Denk daran, dass ich abends abstürze')
    expect(rememberDraft('Merk dir, wo mein Pass liegt')).toBe('Denk daran, wo mein Pass liegt')
  })

  it('keeps drafts within the note limit', () => {
    const long = `Merk dir: ${'Wort '.repeat(200)}`
    expect(rememberDraft(long)!.length).toBeLessThanOrEqual(NOTE_MAX)
    const draft = noteDraftFrom(`Zeile eins\n\n${'lang '.repeat(150)}`)
    expect(draft.length).toBeLessThanOrEqual(NOTE_MAX)
    expect(draft.startsWith('Zeile eins lang')).toBe(true)
    expect(draft.endsWith('…')).toBe(true)
    expect(noteDraftFrom('  kurz  ')).toBe('kurz')
  })

  it('turns "remember that …" into a note draft', () => {
    expect(rememberDraft('Remember that I live in Hamburg.')).toBe('I live in Hamburg')
    expect(rememberDraft('please remember: my tax advisor is called Weber!')).toBe('My tax advisor is called Weber')
    expect(rememberDraft('Remember this: I do not drink coffee')).toBe('I do not drink coffee')
    expect(rememberDraft('Remember that.')).toBeNull()
    expect(rememberDraft('Remember when we met?')).toBeNull()
    expect(rememberDraft('Remembering is hard')).toBeNull()
  })

  it('ignores other messages and empty requests', () => {
    expect(rememberDraft('Kannst du dir Dinge merken?')).toBeNull()
    expect(rememberDraft('Merk dir das.')).toBeNull()
    expect(rememberDraft('Merkwürdig, dir fehlt was')).toBeNull()
  })
})

describe('chatToMarkdown with documents', () => {
  beforeEach(() => setLang('de', { persist: false }))
  afterEach(() => setLang('en', { persist: false }))
  it('names attached documents like the server export', () => {
    const md = chatToMarkdown('Vertrag', [
      { role: 'user', content: 'Wie hoch ist die Kaution?', documents: [{ name: 'Mietvertrag.pdf', kind: 'pdf', pages_total: 6 }] },
    ])
    expect(md).toContain('_Angehängt: Mietvertrag.pdf (6 Seiten)_\n\nWie hoch ist die Kaution?')
  })
  it('names the earlier chats a question came with', () => {
    const md = chatToMarkdown('Vertrag', [{ role: 'user', content: 'Und jetzt?', chat_sources: [{ title: 'Heizung' }, { title: 'Dach' }] }])
    expect(md).toContain('_Frühere Chats als Quellen: Heizung; Dach_\n\nUnd jetzt?')
  })
})
