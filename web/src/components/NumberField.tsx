import { useState } from 'react'

/**
 * A number that counts when it is complete: on Enter or when the field is left. While someone types
 * "29.5" or "-0.5", the parts ("2", "-") must not cut a clip or turn into another number.
 * The arrows of the field apply at once.
 */
export function NumberField({ value, onValue, min, max, step = 1, ...rest }: {
  value: number; onValue: (value: number) => void; min: number; max: number; step?: number
  'aria-label'?: string; 'aria-describedby'?: string; disabled?: boolean
}) {
  const [typed, type] = useState<string>()
  function apply(text: string | undefined) {
    type(undefined)
    const next = Number(text)
    if (!text?.trim() || !Number.isFinite(next)) return
    const allowed = Math.min(max, Math.max(min, step === 1 ? Math.round(next) : next))
    if (allowed !== value) onValue(allowed)
  }
  return <input {...rest} type="number" min={min} max={max} step={step} value={typed ?? value}
    onChange={event => {
      const text = event.target.value
      // Only typing has an inputType; the arrows have none. An unfinished "-" reads as empty.
      if ((event.nativeEvent as InputEvent).inputType) type(text)
      else apply(text)
    }}
    onBlur={event => { if (typed !== undefined) apply(event.target.value) }}
    onKeyDown={event => {
      if (event.key === 'Enter') { event.preventDefault(); apply(event.currentTarget.value) }
      if (event.key === 'Escape' && typed !== undefined) { event.preventDefault(); event.stopPropagation(); type(undefined) }
    }} />
}
