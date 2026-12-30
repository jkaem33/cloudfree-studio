import { afterEach, expect, it, vi } from 'vitest'
import { blobAddress } from './blobAddress'

const answer = (url: string) => {
  const revoke = vi.fn()
  vi.stubGlobal('URL', Object.assign(class extends URL {}, { createObjectURL: () => url, revokeObjectURL: revoke }))
  return revoke
}
afterEach(() => vi.unstubAllGlobals())

it('gives the address of a file', () => {
  for (const url of ['blob:http://localhost:8790/0f3a', 'blob:http://[::1]:8790/0f3a', 'blob:null/0f3a']) {
    const revoke = answer(url)
    expect(blobAddress(new Blob(['x']))).toBe(url)
    expect(revoke).not.toHaveBeenCalled()
  }
})

it('shows nothing that is not such an address', () => {
  for (const url of ['javascript:alert(1)', 'data:text/html,x', 'blob:"><img src=x>', 'blob:x&#34;']) {
    const revoke = answer(url)
    expect(blobAddress(new Blob(['x']))).toBe('')
    expect(revoke).toHaveBeenCalledWith(url)
  }
})
