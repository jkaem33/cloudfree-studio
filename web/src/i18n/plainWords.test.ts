import { describe, expect, it } from 'vitest'
import { DICTIONARIES } from './dictionaries'

// Words about the inside of a model or of Studio. A beginner cannot know them and the texts do
// without them (DESIGN.md, plain words). Names of real things stay: ControlNet, Pyannote, MIDI.
const JARGON = new RegExp([
  'embedding[- ]model', 'inference', 'quanti[sz]', 'vocoder', '\\bVAE\\b', 'text[- ]encoder', '\\bCFG\\b',
  'repositor', 'manifest', 'weight files', 'Gewichtsdatei', 'metadat', 'latency', 'latenz', '\\bmedian\\b',
  'markov', 'Shotliste', 'Kontaktbogen', 'contact sheet', 'transfer service', '\\bvolumes?\\b(?=.*(encrypt|verschlüsselt))', '\\bgraph(en)?\\b',
].join('|'), 'i')

function texts(node: unknown, path = ''): [string, string][] {
  if (typeof node === 'string') return [[path, node]]
  if (node && typeof node === 'object') return Object.entries(node).flatMap(([k, v]) => texts(v, path ? `${path}.${k}` : k))
  return []
}

describe('plain words', () => {
  for (const [lang, dict] of Object.entries(DICTIONARIES)) {
    it(`explains or avoids jargon (${lang})`, () => {
      const found = texts(dict)
        // search words of the command palette are not shown; the agent's instruction goes to the model
        .filter(([key]) => !/^(find|models)\.words\.|settings\.words\.|voiceInstruction/.test(key))
        .filter(([, text]) => JARGON.test(text))
      expect(found).toEqual([])
    })
  }
})
