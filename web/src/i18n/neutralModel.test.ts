import { describe, expect, it } from 'vitest'
import { DICTIONARIES } from './dictionaries'

// Studio runs any chat model, so no text may call the chat model "Qwen". Names of real catalog
// entries stay: the image model, the search model and the small helper model.
const CATALOG = /Qwen Image|Qwen3 Embedding|Qwen3\.5[ -]4B/g

function texts(node: unknown, path = ''): [string, string][] {
  if (typeof node === 'string') return [[path, node]]
  if (node && typeof node === 'object') return Object.entries(node).flatMap(([k, v]) => texts(v, path ? `${path}.${k}` : k))
  return []
}

describe('chat model wording', () => {
  for (const [lang, dict] of Object.entries(DICTIONARIES)) {
    it(`never calls the chat model Qwen (${lang})`, () => {
      const found = texts(dict)
        // search words of the command palette are not shown
        .filter(([key]) => !/^(find|models)\.words\./.test(key))
        .filter(([, text]) => /qwen/i.test(text.replace(CATALOG, '')))
      expect(found).toEqual([])
    })
    it(`has one name for the chat model (${lang})`, () =>
      expect(texts(dict).filter(([, text]) => /Chat-Modell|\bTextmodell|\btext model\b/i.test(text))).toEqual([]))
  }
})
