import { describe, expect, it } from 'vitest'
import { NOTE_MAX, chatToMarkdown, markdownFileName, noteDraftFrom, rememberDraft, tokensShort } from './chatExport'

describe('chatToMarkdown', () => {
  it('writes title, turns and marks without thinking', () => {
    const md = chatToMarkdown('Steuer', [
      { role: 'user', content: 'Wie lange aufbewahren?' },
      { role: 'assistant', content: 'Zehn Jahre.  \n', stats: { finish_reason: 'stop' } },
      { role: 'assistant', content: 'Halb', stats: { finish_reason: 'length' } },
      { role: 'assistant', content: 'Weg', interrupted: true },
      { role: 'assistant', content: '' },
    ])
    expect(md).toBe(
      '# Steuer\n\n## Du\n\nWie lange aufbewahren?\n\n## Qwen\n\nZehn Jahre.\n\n## Qwen\n\nHalb\n\n_(Antwort gekürzt)_\n\n## Qwen\n\nWeg\n\n_(Abgebrochen)_\n',
    )
  })

  it('lists the passages from your folders so [W1] stays readable', () => {
    const md = chatToMarkdown('Miete', [
      { role: 'user', content: 'Wie hoch ist die Miete?', wissen: [{ n: 1, rel: 'Verträge/miete.pdf', seite: 3 }, { n: 2, rel: 'notiz.md', zeile: 4 }] },
      { role: 'assistant', content: '840 Euro [W1].' },
    ])
    expect(md).toContain('_Fundstellen: W1 Verträge/miete.pdf, S. 3; W2 notiz.md, ab Zeile 4_')
  })
  it('puts persona and summary of a continued chat on top', () => {
    const md = chatToMarkdown('Parser · Fortsetzung', [], { persona: 'Code', summary: '- CSV\n\n- Tests', summary_of: { title: 'Parser' } })
    expect(md).toContain('_Persona: Code_')
    expect(md).toContain('> Fortsetzung von „Parser“. Zusammenfassung:\n>\n> - CSV\n>\n> - Tests')
  })
})

describe('markdownFileName', () => {
  it('drops characters a file name cannot hold', () => {
    expect(markdownFileName('A/B: "C"?', new Date(2026, 11, 16))).toBe('A B C (2026-12-16).md')
    expect(markdownFileName('   ', new Date(2026, 0, 2))).toBe('Chat (2026-01-02).md')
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

  it('leaves complex or separable clauses unrewritten instead of guessing', () => {
    expect(rememberDraft('Merk dir, dass ich morgens früh aufstehe')).toBe('Dass ich morgens früh aufstehe')
    expect(rememberDraft('merk dir dass ich in Hamburg wohne und Rad fahre')).toBe('Dass ich in Hamburg wohne und Rad fahre')
    expect(rememberDraft('merk dir, dass ich, wenn es regnet, Bus fahre')).toBe('Dass ich, wenn es regnet, Bus fahre')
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

  it('ignores other messages and empty requests', () => {
    expect(rememberDraft('Kannst du dir Dinge merken?')).toBeNull()
    expect(rememberDraft('Merk dir das.')).toBeNull()
    expect(rememberDraft('Merkwürdig, dir fehlt was')).toBeNull()
  })
})

describe('tokensShort', () => {
  it('shows thousands as k like "12k / 64k"', () => {
    expect(tokensShort(640)).toBe('640')
    expect(tokensShort(12345)).toBe('12k')
    expect(tokensShort(65536)).toBe('64k')
    expect(tokensShort(3500)).toBe('3,4k')
  })
})

describe('chatToMarkdown with documents', () => {
  it('names attached documents like the server export', () => {
    const md = chatToMarkdown('Vertrag', [
      { role: 'user', content: 'Wie hoch ist die Kaution?', documents: [{ name: 'Mietvertrag.pdf', kind: 'pdf', pages_total: 6 }] },
    ])
    expect(md).toContain('_Angehängt: Mietvertrag.pdf (6 Seiten)_\n\nWie hoch ist die Kaution?')
  })
})
