import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it } from 'vitest'
import { ChoiceBlock, ChoiceContext } from './ChoiceBlock'

/** The texts of the buttons. */
const show = (options: string[], answered?: string) =>
  [...renderToStaticMarkup(
    <ChoiceContext.Provider value={answered == null ? { onAnswer: () => {}, onOther: () => {} } : { answered }}>
      <ChoiceBlock choice={{ question: 'Tea or coffee?', options, multiple: false }} />
    </ChoiceContext.Provider>,
  ).matchAll(/<button[^>]*>(.*?)<\/button>/g)].map((m) => m[1].replace(/<svg.*<\/svg>/, ''))

it('offers "something else" once, also if the model names it too', () => {
  expect(show(['Tea', 'Coffee', 'Etwas anderes …'])).toEqual(['Tea', 'Coffee', 'Something else …'])
})

it('keeps it where it is one of two answers, or was the answer', () => {
  expect(show(['Tea', 'Something else'])).toEqual(['Tea', 'Something else', 'Something else …'])
  expect(show(['Tea', 'Coffee', 'Other'], 'Other')).toEqual(['Tea', 'Coffee', 'Other'])
})
