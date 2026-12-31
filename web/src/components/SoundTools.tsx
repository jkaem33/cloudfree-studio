import { useEffect, useState } from 'react'
import type { Model } from '../api/models'
import { formatNumber, useT } from '../i18n'
import { SPEECH_CHARS, separateMusic, speechBlob } from '../lib/audioTools'
import { canDictate, cannotRecordText } from '../lib/dictation'
import { hush } from '../lib/readAloud'
import { speak } from '../lib/conversation'
import { useDraft } from '../lib/drafts'
import { TEXT_FILES } from '../lib/readFiles'
import { ToTimeline } from './Creative'
import { FileField } from './FileField'
import { ModelsButton } from './ModelsButton'
import { Go, More } from './ToolPane'
import { WorkText, type Put } from './WorkText'

type Perform = (task: (signal: AbortSignal) => Promise<void>) => Promise<void>
export const SYSTEM_VOICE = 'system'

/** A voice for reading aloud and for talking: the ones of the Models page can also write a file. */
export interface Voices {
  /** Installed voices of the Models page. */
  models: Model[]
  /** The chosen one of them. Without it the voice of the computer reads. */
  chosen?: string
  system?: SpeechSynthesisVoice
  pick: (id: string) => void
  speed: number
  setSpeed: (speed: number) => void
}

function VoiceChoice({ voices, disabled }: { voices: Voices; disabled: boolean }) {
  const t = useT()
  const { models, chosen, system, pick, speed, setSpeed } = voices
  return <div className="form-row">
    <label>{t('models.workspace.voiceSelect')} <select value={chosen || SYSTEM_VOICE} disabled={disabled} onChange={event => pick(event.target.value)}>
      {system && <option value={SYSTEM_VOICE}>{t('models.workspace.systemVoice')}</option>}
      {models.map(voice => <option value={voice.id} key={voice.id}>{voice.name}</option>)}
    </select></label>
    <label>{t('models.workspace.audioSpeed')} · {formatNumber(speed)}× <input type="range" min=".6" max="1.6" step=".05" value={speed} disabled={disabled}
      onChange={event => setSpeed(Number(event.target.value))} /></label>
  </div>
}

export function ReadAloud({ voices, take, busy, blocked, listen, perform, progress }: {
  voices: Voices
  take: (files: File[], put: Put) => void
  busy: boolean
  /** Why there is no sound here, null: there is. */
  blocked: string | null
  listen: boolean
  perform: Perform
  progress: (text: string) => void
}) {
  const t = useT()
  const [text, put] = useDraft('work.speech')
  const [clip, setClip] = useState<{ blob: Blob; url: string; from: string }>()
  const url = clip?.url
  useEffect(() => () => { if (url) URL.revokeObjectURL(url) }, [url])
  const { chosen, system, speed } = voices
  const from = JSON.stringify([text, chosen, speed])
  const none = !chosen && !system
  const why = blocked || !text.trim() && t('work.sound.needText') ||
    chosen && text.length > SPEECH_CHARS && t('work.sound.tooLong', { count: formatNumber(text.length), max: formatNumber(SPEECH_CHARS) })
  return <div className="tool-form">
    <WorkText label={t('work.sound.text')} placeholder={t('work.sound.textDrop')} rows={9} value={text} put={put} take={files => take(files, put)} accept={TEXT_FILES + ',.pdf,.docx,.doc,.odt,.rtf'} disabled={busy} listen={listen} />
    {none ? !blocked && <p className="tool-need">{t('work.sound.noVoice')} <ModelsButton purpose="voice" primary label={t('work.sound.getVoice')} /></p>
      : <VoiceChoice voices={voices} disabled={busy} />}
    {(!none || blocked) && <Go label={t('work.sound.read')} disabled={busy} why={why} onClick={() => void perform(async signal => {
      if (!chosen) {
        progress(t('work.sound.reading'))
        hush()
        return speak(text, system!, signal, speed)
      }
      progress(t('work.sound.making'))
      const blob = await speechBlob(text, chosen, speed, signal)
      if (!signal.aborted) setClip({ blob, url: URL.createObjectURL(blob), from })
    })} />}
    {!chosen && system && <p className="tool-note">{t('work.sound.systemOnly')} <ModelsButton purpose="voice" label={t('work.sound.getVoice')} /></p>}
    {/* it stays while the window is closed: a new player would begin to play by itself */}
    {clip && <section className="tool-result" aria-label={t('work.sound.ready')}>
      <h4>{t('work.sound.ready')}</h4>
      {clip.from !== from && <p className="tool-note">{t('work.sound.outdated')}</p>}
      <audio controls autoPlay src={clip.url} aria-label={t('work.sound.ready')} />
      <div className="library-tools">
        <a className="btn btn--secondary btn--sm" href={clip.url} download="Studio.wav">{t('models.workspace.audioDownload')}</a>
        <ToTimeline blob={clip.blob} disabled={busy} />
      </div>
    </section>}
  </div>
}

/** Speech recognition: which one, and whether the speakers are told apart. */
export interface Recognition {
  models: Model[]
  /** '' is the Whisper that Studio uses for dictation. */
  chosen: string
  /** Its name, '' without one. */
  own: string
  pick: (id: string) => void
  ready: boolean
  speakers: boolean
  setSpeakers: (on: boolean) => void
  /** The detection of speakers is installed; without it two voices are guessed by their pitch. */
  detects: boolean
  count: number
  setCount: (count: number) => void
}

export function Transcribe({ recognition: r, take, busy, blocked, listen, use }: {
  recognition: Recognition
  take: (files: File[], put: Put) => void
  busy: boolean
  blocked: string | null
  listen: boolean
  /** Goes on with the text in the steps. */
  use: (text: string) => void
}) {
  const t = useT()
  const [text, put] = useDraft('work.transcript')
  return <div className="tool-form">
    {blocked ? <p className="tool-need">{blocked}</p> : !r.ready ? <p className="tool-need">{t('work.sound.noRecognizer')} <ModelsButton purpose="voice" primary label={t('work.sound.getRecognizer')} /></p>
      : <>
        <FileField label={t('work.sound.record')} accept="audio/*" multiple files={[]} disabled={busy} onFiles={files => take(files, put)} />
        <More state={r.speakers ? t('work.sound.who') : undefined} open={r.speakers || undefined}>
          <label><input type="checkbox" checked={r.speakers} disabled={busy} onChange={event => r.setSpeakers(event.target.checked)} /> {t('work.sound.who')}</label>
          {r.speakers && (r.detects ? <label>{t('models.workspace.speakerCount')} <select disabled={busy} value={r.count} onChange={event => r.setCount(Number(event.target.value))}>
            <option value="0">{t('models.workspace.automatic')}</option>
            {Array.from({ length: 12 }, (_, i) => <option key={i}>{i + 1}</option>)}
          </select></label> : <p>{t('models.workspace.voicesHint')}</p>)}
          {!!r.models.length && <label>{t('models.workspace.audioModel')} <select value={r.chosen} disabled={busy} onChange={event => r.pick(event.target.value)}>
            {r.own && <option value="">{r.own}</option>}
            {r.models.map(model => <option key={model.id} value={model.id}>{model.name} {model.variant}</option>)}
          </select></label>}
        </More>
      </>}
    <WorkText label={t('work.sound.transcript')} placeholder={t('work.sound.transcriptEmpty')} rows={10} value={text} put={put} disabled={busy} listen={listen && !blocked} out="Studio-Text.txt">
      {text.trim() && <button type="button" className="btn btn--secondary btn--sm" disabled={busy} onClick={() => use(text)}>{t('work.sound.toSteps')}</button>}
    </WorkText>
  </div>
}

/** Talking with the chat model, hands free. What was said stands below as results. */
export function Talk({ voices, missing, busy, blocked, start }: {
  voices: Voices
  missing: ('Voice' | 'Ears')[]
  busy: boolean
  blocked: React.ReactNode
  start: () => void
}) {
  const t = useT()
  if (!blocked && !canDictate()) return <p className="tool-need">{cannotRecordText()}</p>
  return <div className="tool-form">
    {!blocked && missing.length > 0 && <p className="tool-need">{t('work.sound.talkNeed', { what: missing.map(part => t(`work.sound.part.${part}`)).join(t('work.sound.talkAnd')) })} <ModelsButton purpose="voice" primary /></p>}
    {!missing.includes('Voice') && <VoiceChoice voices={voices} disabled={busy} />}
    {(blocked || !missing.length) && <Go label={t('work.sound.talkStart')} disabled={busy} why={blocked} onClick={start} />}
  </div>
}

export function SplitMusic({ models, chosen, pick, busy, blocked, perform }: {
  models: Model[]
  chosen?: Model
  pick: (id: string) => void
  busy: boolean
  blocked: string | null
  perform: Perform
}) {
  const t = useT()
  const [song, setSong] = useState<File>()
  const [result, setResult] = useState('')
  useEffect(() => () => { if (result) URL.revokeObjectURL(result) }, [result])
  if (blocked) return <p className="tool-need">{blocked}</p>
  if (!chosen) return <p className="tool-need">{t('work.sound.noSplit')} <ModelsButton purpose="voice" primary label={t('work.sound.getSplit')} /></p>
  return <div className="tool-form">
    <FileField label={t('work.sound.song')} accept="audio/*" files={song ? [song] : []} disabled={busy} onFiles={([file]) => { setSong(file); setResult('') }} onClear={() => { setSong(undefined); setResult('') }} />
    <Go label={t('work.sound.separate')} disabled={busy} why={!song && t('creative.guided.needFile')} onClick={() => void perform(async signal => {
      setResult('')
      const zip = await separateMusic(song!, signal, chosen.id)
      if (!signal.aborted) setResult(URL.createObjectURL(zip))
    })} />
    {models.length > 1 && <More>
      <label>{t('work.sound.model')} <select value={chosen.id} disabled={busy} onChange={event => pick(event.target.value)}>
        {models.map(model => <option key={model.id} value={model.id}>{model.name} {model.variant}</option>)}
      </select></label>
    </More>}
    {result && <section className="tool-result">
      <h4>{t('work.sound.splitReady')}</h4>
      <a className="btn btn--secondary btn--sm" href={result} download="Studio-Stems.zip">{t('models.workspace.stems')}</a>
    </section>}
  </div>
}
