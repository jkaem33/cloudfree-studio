import { describe, expect, it } from 'vitest'
import { normalizeMath } from './math'

describe('normalizeMath', () => {
  it('turns every way to write a formula into the one the page reads, and leaves code and prices alone', () => {
    expect(normalizeMath('With \\(a+b\\) and \\(c\\), or \\( open')).toBe('With $$a+b$$ and $$c$$, or \\( open')
    expect(normalizeMath('\\[x^2\\] then \\[ open')).toBe('\n$$\nx^2\n$$\n then \\[ open')
    expect(normalizeMath('It is $x^2$, not 5 $ and 10 $.')).toBe('It is $$x^2$$, not 5 $ and 10 $.')
    expect(normalizeMath('`$x^2$` and ``a ` $y^2$`` and $z^2$')).toBe('`$x^2$` and ``a ` $y^2$`` and $$z^2$$')
  })

  it.each([
    ['formulas that never close', '\\(a '],
    ['display formulas that never close', '\\[a '],
    ['backticks that never close', '`'],
    ['dollars', '$a '],
  ])('takes no time for %s', (_name, part) => {
    const text = '$$x$$ ' + part.repeat(300_000)
    const before = performance.now()
    normalizeMath(text)
    expect(performance.now() - before).toBeLessThan(10_000)
  }, 60_000)
})
