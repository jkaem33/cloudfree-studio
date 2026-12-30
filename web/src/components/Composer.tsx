import { useEffect, useRef, useState, type ReactNode } from 'react'
import { request } from '../api/client'
import type { Model } from '../api/models'
import { formatNumber, useT } from '../i18n'
import { downloadText } from '../lib/chatExport'
import { encodeWav } from '../lib/dictation'
import { undoKeys, useHistory, useUndoAnywhere } from '../lib/history'
import { firstJson } from '../lib/jsonFormat'
import { arrange, compose, readScore, variation, type Arrangement } from '../lib/music'
import { DRAFT_KEY, EIGHTH, deleteNote, emptyDraft, insertNote, madeFrom, openDraft, saveDraft, typeNotes, withNotes, wrongWord, type Draft } from '../lib/scoreDraft'
import { ask, useUnsaved } from '../lib/unsaved'
import { errorText } from '../state/studio'
import { ToTimeline } from './Creative'
import { FileField } from './FileField'
import { ModelsButton } from './ModelsButton'
import { useDraft } from '../lib/drafts'
import { Go, More } from './ToolPane'
import { WorkText } from './WorkText'
import { NumberField } from './NumberField'

/** A finished recording with the version of the composition it was made from. */
type Take = { blob: Blob; url: string; from: string; saved: boolean; role?: string }
const take = (blob: Blob, from: string, role?: string): Take => ({ blob, url: URL.createObjectURL(blob), from, saved: false, role })
function useTake() {
  const [value, set] = useState<Take>()
  const url = value?.url
  useEffect(() => () => { if (url) URL.revokeObjectURL(url) }, [url])
  return [value, set, (url: string) => set(old => old?.url === url ? { ...old, saved: true } : old)] as const
}

function stored(): Draft {
  try { return openDraft(localStorage.getItem(DRAFT_KEY) ?? '') }
  catch { return emptyDraft }
}

export function Composer({busy,perform,singers,selected,blocked}: {
  /** Why the chat model cannot write music right now, with the way out. The notes work without it. */
  blocked?: ReactNode
  singers: Model[]; selected:string
  busy: boolean; perform: (fn: (signal: AbortSignal) => Promise<void>) => Promise<void>
}) {
  const t = useT()
  const [source, setSource] = useDraft('work.music')
  const panel = useRef<HTMLDivElement>(null)
  const { now: draft, past, future, change, replace, undo, redo, events } = useHistory<Draft>(stored)
  const { text: notes, tempo, shift, soft, song, settings, lyrics, vibrato, breath, steps } = draft
  const edit = (patch: Partial<Draft>, gesture?: string) => change(old => ({ ...old, ...patch }), gesture)
  useUndoAnywhere(panel, !busy, undo, redo)
  useEffect(() => {
    try { localStorage.setItem(DRAFT_KEY, saveDraft(draft)) }
    catch { /* The browser store is full: the composition stays on the page and can be saved as a file. */ }
  }, [draft])

  const [output, setOutput] = useState<{wav:string; midi:string; blob:Blob; from:string}>()
  useEffect(() => () => {
    if (output) { URL.revokeObjectURL(output.wav); URL.revokeObjectURL(output.midi) }
  },[output])
  const [vocal, setVocal, vocalSaved] = useTake()
  const [mix, setMix, mixSaved] = useTake()
  const unsaved = !!vocal && !vocal.saved && !mix?.saved || !!mix && !mix.saved && !vocal?.saved
  useUnsaved(unsaved)
  const [approved,accept]=useState('')
  const [error, setError] = useState('')
  // The tool stays between two openings of the workspace; the Models page can ask for another voice
  const [requested,note]=useState('')
  if(requested!==selected){
    note(selected)
    if(selected){replace(old=>({...old,singer:selected}));accept('')}
  }
  const artist=singers.find(m=>m.id===draft.singer)||singers[0]
  const hybrid=artist?.role==='tts'
  const version=madeFrom(draft,false), sung=madeFrom({...draft,singer:artist?.id??''},true)

  let valid=true
  try { readScore(notes) } catch { valid=false }
  const melody=(song&&draft.notes.some(Boolean)?variation(draft.notes,settings.bars,settings.seed):draft.notes).map(n=>n?n+shift:0)
  const ticks=song?undefined:draft.ticks
  const validTime=!ticks || (ticks.reduce((a,b)=>a+b,0)<=24576 && ticks.every(v=>Number.isInteger(v)&&v>=12&&v<=384))
  const sounds=melody.filter(Boolean).length
  const words=lyrics.trim()?lyrics.trim().split(/\s+/):[]
  const wrong=hybrid&&words.length?wrongWord(lyrics,melody):undefined
  const missing=!valid?t('models.workspace.badScore'):!sounds?t('creative.music.needNotes'):
    !validTime||!hybrid&&ticks?.some(v=>v<24)?t('creative.music.needTime',{min:hybrid?12:24}):
    ![1,sounds].includes(words.length)?t('creative.music.needWords',{sounds:formatNumber(sounds),count:formatNumber(words.length)}):
    wrong!==undefined?t('creative.music.needWord',{word:wrong}):
    !Number.isInteger(settings.seed)||settings.seed<0||settings.seed>2147483647?t('creative.music.needSeed'):
    approved!==artist?.id?t('creative.music.needLicense'):''

  async function open(file: File) {
    setError('')
    try {
      const next = openDraft(await file.text())
      change(() => next)
    } catch { setError(t('creative.music.badFile')) }
  }
  async function sing(signal:AbortSignal){
    if(!artist)return
    const response=await request('/api/workspace/audio/sing',{method:'POST',signal,body:JSON.stringify({
      model:artist.id,notes:melody,ticks,lyrics,tempo,breath,vibrato,steps,seed:settings.seed,
      swing:song && settings.style==='swing',consent:true
    })})
    const blob=await response.blob()
    signal.throwIfAborted()
    // First the vocals: they took minutes, and a failed mix must not cost them
    setVocal(take(blob,sung,artist.role))
    setMix(undefined)
    try{
      const backing=song?arrange(notes,tempo,shift,settings):compose(notes,tempo,shift,soft,ticks)
      const context=new OfflineAudioContext(2,1,44100)
      const [instrument,lead]=await Promise.all([backing.wav,blob].map(async track=>context.decodeAudioData(await track.arrayBuffer())))
      const render=new OfflineAudioContext(2,Math.max(instrument.length,lead.length),44100)
      for(const buffer of [instrument,lead]){
        const audio=render.createBufferSource(),gain=render.createGain()
        audio.buffer=buffer;gain.gain.value=buffer===lead?.64:.36
        audio.connect(gain);gain.connect(render.destination);audio.start()
      }
      const result=await render.startRendering()
      signal.throwIfAborted()
      setMix(take(encodeWav(result.getChannelData(0),44100,result.getChannelData(1)),sung))
    }catch(e){
      signal.throwIfAborted()
      throw Error(t('creative.music.mixFailed',{reason:errorText(e)}),{cause:e})
    }
  }
  function startSinging() {
    if (missing || unsaved && !ask(panel.current, t('creative.music.replace'))) return
    void perform(sing)
  }
  const arranged = (patch: Partial<Arrangement>, gesture?: string) => edit({ settings: { ...settings, ...patch } }, gesture)

  const why = blocked || !source.trim() && t('work.compose.needText') || source.length > 10000 && t('creative.guided.needShorter')
  const seed = <label>{t('creative.words.seed')} <NumberField value={settings.seed} min={0} max={2147483647} onValue={seed=>arranged({seed})}/></label>

  return <div ref={panel} {...events} className="tool-form" onKeyDown={event => { if (!busy) undoKeys(event, undo, redo) }}>
    <fieldset className="tool-form" disabled={busy}>
      <WorkText label={t('work.compose.describe')} placeholder={t('work.compose.example')} rows={2} value={source} put={setSource} disabled={busy} listen={!busy} />
      <Go label={t('models.workspace.createTrack')} disabled={busy} why={why} onClick={()=>void perform(async signal=>{
        const instruction='Compose a complete instrumental from this description. Return only JSON with notes (32 MIDI integers 36..84 or 0 for rest), tempo (50..200), style (house, swing or ballad), instrument (0 piano,24 guitar,73 flute,89 pad), bars (8,16,32 or 64), bass and drums (boolean).'
        const res=await request('/api/workspace/step',{method:'POST',signal,body:JSON.stringify({instruction,text:source,profile:'kreativ'})})
        const data=await res.json()
        signal.throwIfAborted()
        try{
          const {notes,tempo,style,instrument,bars,bass,drums}=JSON.parse(firstJson(data.text)) as Pick<Draft,'notes'|'tempo'>&Arrangement
          const list=readScore(JSON.stringify(notes)), score=JSON.stringify(list)
          if(!['house','swing','ballad'].includes(style)||![0,24,73,89].includes(instrument)||typeof bass!=='boolean'||typeof drums!=='boolean')throw RangeError()
          const arrangement={style,instrument,bars,drums,bass,seed:settings.seed}
          const song=arrange(score,tempo,0,arrangement)
          // the lyrics, the voice and its settings stay as they are
          const next:Draft={...withNotes(draft,list,list.map(()=>EIGHTH)),settings:arrangement,tempo,shift:0,song:true}
          change(()=>next)
          setOutput({from:madeFrom(next,false),blob:song.wav,wav:URL.createObjectURL(song.wav),midi:URL.createObjectURL(song.midi)})
        }catch{throw Error(t('work.error.song'))}
      })}>
        <button type="button" className="btn btn--secondary" disabled={!!why} onClick={() => void perform(async signal => {
          const instruction = 'Compose a melody inspired by the input. Return ONLY a JSON array of 32 integer MIDI pitches 36 to 84, 0 for rest. Each step is an eighth note.'
          const res = await request('/api/workspace/step', {method:'POST',signal,
            body: JSON.stringify({instruction,text:source,profile:'kreativ'})})
          const result = await res.json()
          signal.throwIfAborted()
          try { const score=readScore(firstJson(result.text)); change(old=>withNotes(old,score,score.map(()=>EIGHTH))) }
          catch { throw Error(t('work.error.song')) }
        })}>{t('models.workspace.compose')}</button>
      </Go>
    </fieldset>
    {output && <section className="tool-result" aria-label={t('creative.music.instrumental')}>
      <h4>{t('creative.music.instrumental')}</h4>
      <audio controls src={output.wav} aria-label={t('creative.music.instrumentalPlayer')}/>
      <div className="library-tools">
        <a className="btn btn--secondary btn--sm" href={output.wav} download="Studio.wav">{t('models.workspace.download')} · WAV</a>
        <a className="btn btn--secondary btn--sm" href={output.midi} download="Studio.mid">{t('models.workspace.download')} · MIDI</a>
        <ToTimeline blob={output.blob} disabled={busy}/>
      </div>
      {output.from!==version && <p>{t('creative.music.outdated')}</p>}
    </section>}
    <section className="tool-part" aria-label={t('work.compose.notes')}>
      <div className="tool-row"><h4>{t('work.compose.notes')}</h4>
        <button type="button" className="btn btn--ghost btn--sm" disabled={busy||!past.length} onClick={undo}>{t('models.workspace.back')}</button>
        <button type="button" className="btn btn--ghost btn--sm" disabled={busy||!future.length} onClick={redo}>{t('models.workspace.forward')}</button>
      </div>
      <fieldset className="tool-form" disabled={busy}>
        <label>{t('work.compose.list')}
          <textarea rows={2} maxLength={1024} value={notes} aria-invalid={!valid} aria-describedby="note-hint" onChange={e => change(old=>typeNotes(old,e.target.value),'notes')}/>
        </label>
        <p id="note-hint">{t('models.workspace.noteHint')}</p>
        {!valid && <p role="alert">{t('models.workspace.badScore')}</p>}
        <div className="form-row">
          <label>{t('work.song.tempo')} · {tempo}<input type="range" min={50} max={200} value={tempo} onChange={e => edit({tempo:+e.target.value},'tempo')}/></label>
          <label>{t('models.workspace.pitch')} · {shift}<input type="range" min={-12} max={12} value={shift} onChange={e => edit({shift:+e.target.value},'shift')}/></label>
        </div>
        <label><input type="checkbox" checked={song} onChange={e=>edit({song:e.target.checked})}/> <span>{t('models.workspace.arrange')} · {t('models.workspace.arrangeHint')}</span></label>
        {song ? <div className="form-row">
          <label>{t('models.workspace.bars')} <select value={settings.bars} onChange={e=>arranged({bars:+e.target.value})}>
            {[4,8,16,32,64].map(n=><option key={n}>{n}</option>)}
          </select></label>
          <label>{t('models.workspace.instrument')} <select value={settings.instrument} onChange={e=>arranged({instrument:+e.target.value as Arrangement['instrument']})}>
            <option value="0">Piano</option><option value="24">{t('models.workspace.guitar')}</option>
            <option value="73">{t('models.workspace.flute')}</option><option value="89">{t('creative.words.pad')}</option>
          </select></label>
          <label>{t('models.workspace.rhythm')} <select value={settings.style} onChange={e=>arranged({style:e.target.value as Arrangement['style']})}>
            <option value="house">{t('creative.words.house')}</option><option value="swing">{t('creative.words.swing')}</option><option value="ballad">{t('models.workspace.ballad')}</option>
          </select></label>
          {seed}
          <label><input type="checkbox" checked={settings.bass} onChange={e=>arranged({bass:e.target.checked})}/> {t('creative.words.bass')}</label>
          <label><input type="checkbox" checked={settings.drums} onChange={e=>arranged({drums:e.target.checked})}/> {t('models.workspace.drums')}</label>
        </div> : <label><input type="checkbox" checked={soft} onChange={e => edit({soft:e.target.checked})}/> {t('models.workspace.softTone')}</label>}
        <div className="tool-row"><button type="button" className="btn btn--secondary" disabled={!valid||!validTime||!sounds} onClick={() => void perform(async () => {
          try {
            const data = song ? arrange(notes,tempo,shift,settings) : compose(notes,tempo,shift,soft,ticks)
            setOutput({from:version,blob:data.wav,wav:URL.createObjectURL(data.wav),midi:URL.createObjectURL(data.midi)})
          } catch { throw Error(t('models.workspace.badScore')) }
        })}>{t('models.workspace.synth')}</button></div>
        {!validTime && <p role="alert">{t('models.workspace.tickHelp')}</p>}
        {ticks && valid && <details className="score-editor">
          <summary>{t('models.workspace.noteEditor')}</summary>
          <p>{t('models.workspace.tickHelp')}</p>
          <div className="studio-score">{ticks.map((v,i)=>
            <div className="library-tools" key={i}>
              <strong>#{i+1}</strong>
              <label>MIDI <select aria-label={'MIDI · '+(i+1)} value={draft.notes[i]} onChange={e=>
                change(old=>withNotes(old,old.notes.map((n,j)=>j===i?+e.target.value:n),old.ticks))
              }>{[0,...Array.from({length:73},(_,j)=>j+24)].map(n=>
                <option key={n} value={n}>{n?n+' · '+['C','C♯','D','D♯','E','F','F♯','G','G♯','A','A♯','B'][n%12]+(Math.floor(n/12)-1):'0 · '+t('creative.music.rest')}</option>)}</select></label>
              <label>{t('creative.words.ticks')} <NumberField aria-label={t('creative.words.ticks')+' · '+(i+1)} min={12} max={384} value={v}
                onValue={n=>change(old=>({...old,ticks:old.ticks.map((tick,j)=>j===i?n:tick)}),'ticks'+i)}/></label>
              <span>{formatNumber(Math.round(v*60000/tempo/96))} ms</span>
              <button type="button" className="btn btn--ghost btn--sm" disabled={ticks.length>=128} aria-label={t('creative.music.insert',{n:i+1})}
                onClick={()=>change(old=>insertNote(old,i))}>{t('creative.music.insertShort')}</button>
              <button type="button" className="btn btn--ghost btn--sm" disabled={ticks.length<2} aria-label={t('creative.music.remove',{n:i+1})}
                onClick={()=>change(old=>deleteNote(old,i))}>{t('creative.music.removeShort')}</button>
            </div>)}</div>
          <button type="button" className="btn btn--ghost btn--sm" onClick={()=>change(old=>({...old,ticks:old.notes.map(()=>EIGHTH)}))}>{t('models.workspace.equalTime')}</button>
        </details>}
      </fieldset>
    </section>
    <details className="tool-more song-vocals" open={selected.startsWith('diffsinger-')||selected.startsWith('hf-singer-')||undefined}>
      <summary><span>{t('models.workspace.vocals')}</span></summary>
      <div className="tool-more__body">
      {!artist ? <p className="tool-need">{t('models.workspace.installSinger')} <ModelsButton purpose="voice"/></p> : <fieldset className="tool-form" disabled={busy}>
        <label className="field-short">{t('models.workspace.singer')} <select value={artist.id} onChange={e=>{edit({singer:e.target.value});accept('')}}>
          {singers.map(m=><option key={m.id} value={m.id}>{m.name}</option>)}
        </select></label>
        <p>{t(hybrid?'models.workspace.hybrid':'models.workspace.lyricHelp')}</p>
        <label>{t('models.workspace.syllables')} · {sounds}
          <textarea value={lyrics} maxLength={4096} rows={3} onChange={e=>edit({lyrics:e.target.value},'lyrics')}/>
        </label>
        <div className="form-row">
          <label>Vibrato · {Math.round(vibrato*100)}%
            <input type="range" min={0} max={1} step={.05} value={vibrato} onChange={e=>edit({vibrato:+e.target.value},'vibrato')}/></label>
          <label>{t('models.workspace.air')} · {breath} dB
            <input type="range" min={-60} max={-10} value={breath} onChange={e=>edit({breath:+e.target.value},'breath')}/></label>
          {artist.role==='singing' && <label>{t('models.workspace.guideSteps')} <select value={steps} onChange={e=>edit({steps:+e.target.value})}>
            {[10,20,40].map(n=><option key={n}>{n}</option>)}</select></label>}
          {!song && seed}
        </div>
        <label><input type="checkbox" checked={approved===artist.id} onChange={e=>accept(e.target.checked?artist.id:'')}/>
          <span>{t('models.workspace.agree')} · {hybrid?artist.name:'Hinase Toki · openvpi'} · {artist.license.name}</span></label>
        <Go label={t('models.workspace.sing')} disabled={busy} why={missing&&<span id="song-missing">{missing}</span>} onClick={startSinging}/>
      </fieldset>}
      {mix && <Recording take={mix} title={t('creative.music.mix')} player={t('creative.music.mixPlayer')} file="Studio-Mix.wav"
        outdated={mix.from!==sung} busy={busy} onSaved={mixSaved}/>}
      {vocal && <Recording take={vocal} title={t(vocal.role==='singing'?'creative.music.diffsinger':'creative.music.hybrid')} player={t('creative.music.vocalPlayer')}
        file={vocal.role==='singing'?'Studio-Hinase-Toki.wav':'Studio-Vocal.wav'} outdated={vocal.from!==sung} busy={busy} onSaved={vocalSaved}/>}
      </div>
    </details>
    <More title="work.compose.file">
      <p>{t('creative.music.kept')}</p>
      <div className="library-tools">
        <button type="button" className="btn btn--secondary btn--sm" disabled={busy} onClick={() => downloadText('Studio.cfscore', saveDraft(draft), 'application/json')}>{t('creative.music.save')}</button>
        <FileField label={t('creative.music.open')} accept=".cfscore" disabled={busy} onFiles={([file]) => void open(file)}/>
      </div>
      {error && <p role="alert">{error}</p>}
    </More>
  </div>
}

function Recording({take,title,player,file,outdated,busy,onSaved}:{
  take:Take; title:string; player:string; file:string; outdated:boolean; busy:boolean; onSaved:(url:string)=>void
}) {
  const t=useT()
  return <div className="tool-result">
    <h4>{title}</h4>
    <audio controls src={take.url} aria-label={player}/>
    <div className="library-tools">
      <a className="btn btn--secondary btn--sm" href={take.url} download={file} onClick={()=>onSaved(take.url)}>{t('models.workspace.download')} · WAV</a>
      <ToTimeline blob={take.blob} disabled={busy} onAdd={()=>onSaved(take.url)}/>
    </div>
    {outdated && <p>{t('creative.music.outdated')}</p>}
  </div>
}
