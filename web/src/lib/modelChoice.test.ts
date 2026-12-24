import { expect, it } from 'vitest'
import type { Model } from '../api/models'
import { chooseChat } from './modelChoice'

it('routes short tasks to a small model and complex tasks to a recommendation', () => {
  const small = { state:'installed', verified:true, supported:true, roles:['chat'], requires:[],
    fit:{fit:'good'}, license:{requires_acceptance:false}, size_bytes:10 } as unknown as Model
  const best = { ...small, recommended:true, size_bytes:50 }
  const candidates = [small, best, {...best, size_bytes:70, verified:false}, {...small, size_bytes:1, retired:true}]
  expect(chooseChat(candidates, 'auto', false)).toBe(small)
  expect(chooseChat(candidates, 'auto', true)).toBe(best)
  expect(chooseChat(candidates, 'manual', true)).toBeUndefined()
  for (const unfit of [{ state: 'missing' }, { verified: false }, { compatibility: { level: 'incompatible' } },
    { compatibility: { level: 'compatible', check: 'failed' } }, { requires: [{ installed: false }] }])
    expect(chooseChat([{ ...small, ...unfit } as unknown as Model], 'auto', false), JSON.stringify(unfit)).toBeUndefined()
  expect(chooseChat([{...small, fit:null}], 'speed', false)).toBeUndefined()
  expect(chooseChat([{...small, license:{...small.license, requires_acceptance:true}}], 'quality', true)).toBeUndefined()
})
