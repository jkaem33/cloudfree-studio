import { useEffect, useRef, useState } from 'react'
import { ArrowRight } from 'lucide-react'
import { api, ApiError } from '../api/client'
import { errorText } from '../state/studio'
import { Spinner } from './ui'

export function Login({ onSuccess }: { onSuccess: () => void }) {
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const input = useRef<HTMLInputElement>(null)

  useEffect(() => {
    input.current?.focus()
  }, [])

  const submit = async () => {
    const c = code.replace(/[\s-]/g, '')
    if (!c || busy) return
    setBusy(true)
    setError(null)
    try {
      await api.login(c)
      onSuccess()
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) setError(err.message || 'Der Code stimmt nicht.')
      else setError(errorText(err))
      input.current?.select()
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="login">
      <form
        className="login__card"
        onSubmit={(e) => {
          e.preventDefault()
          submit()
        }}
        aria-labelledby="login-title"
      >
        <span className="brand__mark brand__mark--lg" aria-hidden />
        <h1 id="login-title" className="login__title">
          Studio
        </h1>
        <p className="login__text">
          Du greifst aus dem Heimnetz zu. Gib den Zugangscode ein, den Studio beim Start auf dem Mac anzeigt.
        </p>
        <label htmlFor="login-code" className="field__label">
          Zugangscode
        </label>
        <input
          id="login-code"
          ref={input}
          className="input login__input"
          value={code}
          onChange={(e) => setCode(e.target.value.toUpperCase())}
          autoComplete="one-time-code"
          autoCapitalize="characters"
          autoCorrect="off"
          spellCheck={false}
          maxLength={12}
          placeholder="z. B. K7MP4XQ9"
          aria-invalid={!!error}
          aria-describedby={error ? 'login-error' : 'login-help'}
        />
        {error ? (
          <p className="login__error" id="login-error" role="alert">
            {error}
          </p>
        ) : (
          <p className="login__help" id="login-help">
            Steht auch auf dem Mac in daten/zugangscode.txt.
          </p>
        )}
        <button type="submit" className="btn btn--primary btn--lg btn--block" disabled={!code.trim() || busy}>
          {busy ? <Spinner size={16} /> : null}
          Anmelden
          {!busy && <ArrowRight width={16} height={16} aria-hidden />}
        </button>
        <p className="login__foot">Die Anmeldung gilt 30 Tage auf diesem Gerät.</p>
      </form>
    </div>
  )
}
