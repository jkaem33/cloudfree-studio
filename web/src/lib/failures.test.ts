import { expect, it } from 'vitest'
import type { Job } from '../api/types'
import { addFailure, type Failures } from './failures'

const failed = (id: string, error = 'no memory', retry_of: string | null = null) => ({ id, error, retry_of }) as Job
const all = (jobs: Job[], every = 10_000) => jobs.reduce<Failures | null>((last, job, i) => addFailure(last, job, jobs.slice(0, i + 1), i * every), null)!

it('counts pictures that fail one after another for the same reason', () => {
  expect(all([failed('a'), failed('b'), failed('b')])).toMatchObject({ key: 'a', ids: ['a', 'b'] })
  expect(all([failed('a'), failed('b', 'no space')])).toMatchObject({ key: 'b', ids: ['b'] })
  expect(all([failed('a'), failed('b')], 60_000)).toMatchObject({ key: 'b', ids: ['b'] })
})

it('a picture that was tried again and failed again counts once', () => {
  expect(all([failed('a'), failed('b'), failed('a2', 'no memory', 'a'), failed('b2', 'no memory', 'b')])).toMatchObject({ key: 'a', ids: ['a2', 'b2'] })
  // both are waiting again when the first one fails
  const again = [failed('a2', 'no memory', 'a'), failed('b2', 'no memory', 'b')]
  expect(addFailure({ error: 'no memory', key: 'a', ids: ['a', 'b'], at: 0 }, again[0], again, 1000).ids).toEqual(['a2'])
})
