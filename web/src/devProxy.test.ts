import { EventEmitter } from 'node:events'
import { expect, it } from 'vitest'
import config from '../vite.config'

/** The Origin that Studio gets when the development server forwards a request with these headers. */
function forwardedOrigin(headers: Record<string, string>): string | undefined {
  const proxy = new EventEmitter()
  const rule = config.server?.proxy?.['/api']
  if (typeof rule !== 'object') throw new Error('no proxy rule for /api')
  rule.configure?.(proxy as never, rule)
  let origin = headers.origin
  proxy.emit('proxyReq', { setHeader: (_: string, value: string) => (origin = value) }, { headers })
  return origin
}

it('turns only the own origin of the development server into the one of Studio', () => {
  const host = 'localhost:5173'
  expect(forwardedOrigin({ host, origin: 'http://localhost:5173' })).toBe('http://127.0.0.1:8790')
  for (const origin of ['http://evil.example', 'http://localhost:3000', 'https://localhost:5173', 'null'])
    expect(forwardedOrigin({ host, origin })).toBe(origin)
  expect(forwardedOrigin({ host })).toBeUndefined()
})
