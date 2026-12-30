/**
 * A dictation of up to ten minutes. The server takes two minutes at a time (its upload limit and the
 * memory of Whisper), so the recorder is exchanged on the way: at the first pause after a minute, or
 * after 110 seconds without one. The next recorder starts before the old one stops, so nothing is
 * lost between two parts. Every part is a complete recording of its own and can be written, tried
 * again or thrown away by itself. Nothing here touches the disk.
 */
import { pickRecorderType } from './dictation'

export const LONG_SECONDS = 600
/** From here a pause ends the part … */
const SOFT = 60
/** … and here it ends in any case, with room below the 120 seconds of the server. */
const HARD = 110
const PAUSE_MS = 350
/** Below this level nobody speaks (the same measure as in a spoken conversation). */
const QUIET = 0.015

/** When does a part end? Once per tick, with the level now (null: this browser cannot measure it). */
export class PartClock {
  private quietFrom: number | null = null

  ends(level: number | null, seconds: number, now: number): boolean {
    if (level === null || level > QUIET) this.quietFrom = null
    else this.quietFrom ??= now
    if (seconds >= HARD) return true
    return seconds >= SOFT && this.quietFrom !== null && now - this.quietFrom >= PAUSE_MS
  }
}

export interface Part { blob: Blob; seconds: number }

export class PartRecorder {
  private current: MediaRecorder | null = null
  private clock = new PartClock()
  private from = 0
  private slots: (Part | null | undefined)[] = []
  private handed = 0
  private closing = false
  private discarded = false

  /**
   * `onPart`: a finished part, in order. `onEnd`: the last one is through (`discarded`: thrown away).
   * Also called when the browser ends the recording itself, e.g. because the microphone is gone.
   */
  constructor(private stream: MediaStream, private onPart: (part: Part) => void, private onEnd: (discarded: boolean) => void) {
    this.open()
  }

  get recording() { return !this.closing && this.current?.state === 'recording' }

  private open() {
    const type = pickRecorderType()
    const recorder = new MediaRecorder(this.stream, type ? { mimeType: type } : undefined)
    const slot = this.slots.length
    const chunks: Blob[] = []
    const from = performance.now()
    recorder.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data) }
    recorder.onstop = () => {
      this.slots[slot] = chunks.length && !this.discarded
        ? { blob: new Blob(chunks, { type: recorder.mimeType || chunks[0].type || 'audio/webm' }), seconds: (performance.now() - from) / 1000 }
        : null
      this.deliver()
    }
    recorder.start()
    this.slots.push(undefined)
    this.current = recorder
    this.from = from
    this.clock = new PartClock()
  }

  /** Parts can finish out of order: a recorder reports its end late. They are handed on in order. */
  private deliver() {
    while (this.handed < this.slots.length && this.slots[this.handed] !== undefined) {
      const part = this.slots[this.handed++]
      if (part) this.onPart(part)
    }
    // all are through and none is running any more
    if (this.handed === this.slots.length && this.current?.state !== 'recording') this.onEnd(this.discarded)
  }

  tick(level: number | null, now = performance.now()) {
    if (!this.recording || !this.clock.ends(level, (now - this.from) / 1000, now)) return
    const old = this.current
    try { this.open() }
    catch { return this.stop() } // no second recorder: what was said until here is written
    old?.stop()
  }

  stop(discard = false) {
    if (this.closing) return
    this.closing = true
    this.discarded = discard
    if (this.current?.state === 'recording') this.current.stop()
  }
}

/** Words a dictation needs to be sent by itself: a cough or a "yes" by mistake stays in the field. */
export const SEND_WORDS = 3
export const wordCount = (text: string) => text.match(/[\p{L}\p{N}]+(?:['’-][\p{L}\p{N}]+)*/gu)?.length ?? 0
