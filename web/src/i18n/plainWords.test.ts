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

// One thing has one name (DESIGN.md, plain words). The older or technical name stays only as a search word.
const OLD_NAMES: Record<string, RegExp> = {
  de: /hochskal|größer machen|\bseed\b|blattnummer|tastaturkürzel|\btimeline\b|\bworkspace\b|\bprompts?\b|-prompt|videoprompt|\bviewer\b|\brender(n|s)?\b|\bbefunde?\b|\bticks?\b|volllast|befehlspalette|\bfokus (ins?|auf)\b/i,
  en: /upscal|make larger|\bseeds?\b|sheet number|starting number|\bprompts?\b|\bviewer\b|\bticks\b|full load|command palette|focus on the|\brender(s|ed|ing)?\b/i,
}

// Words of the Mac. They may stand only in texts that the page shows on a Mac alone, or that name every system.
const MAC_WORDS = /\bMacs?\b|MacBook|macOS|Finder|[⌘⌥]|Spotlight|caffeinate|Systemeinstellung|System Settings/
const FOR_THE_MAC = ['shell.settings.notify.blockedMac', 'shell.settings.about.again.mac', 'shell.mic.blockedMac', 'models.reason.mlx_needs_apple_silicon', 'platform.os.macos', 'platform.bin.macos', 'look.settings.modesOnlyApp']

const shown = (dict: unknown) => texts(dict).filter(([key]) => !/^(find|models)\.words\.|settings\.words\.|voiceInstruction/.test(key))

describe('plain words', () => {
  for (const [lang, dict] of Object.entries(DICTIONARIES)) {
    it(`explains or avoids jargon (${lang})`, () => {
      const found = texts(dict)
        // search words of the command palette are not shown; the agent's instruction goes to the model
        .filter(([key]) => !/^(find|models)\.words\.|settings\.words\.|voiceInstruction/.test(key))
        .filter(([, text]) => JARGON.test(text))
      expect(found).toEqual([])
    })
    it(`has one name for each thing (${lang})`, () => {
      expect(shown(dict).filter(([, text]) => OLD_NAMES[lang].test(text.replace(/\{\w+\}/g, '')))).toEqual([])
    })
    it(`speaks of the Mac only on a Mac (${lang})`, () => {
      expect(shown(dict).filter(([key, text]) => MAC_WORDS.test(text) && !FOR_THE_MAC.includes(key))).toEqual([])
    })
    it(`names no start command of one system (${lang})`, () => {
      expect(shown(dict).filter(([, text]) => /start\.(sh|ps1)|setup\.(sh|ps1)/.test(text))).toEqual([])
    })
  }
})
