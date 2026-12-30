import {useEffect, useRef, useState} from 'react'
import {request} from '../api/client'
import type {Model} from '../api/models'
import {useT} from '../i18n'
import {draftOf, setDraft} from '../lib/drafts'
import {ask, useUnsaved} from '../lib/unsaved'
import {ToTimeline} from './Creative'
import {Go, More} from './ToolPane'

type Props={model:Model;busy:boolean;
  /** Why there is no sound here, null: there is. */
  blocked:string|null
  perform:(task:(signal:AbortSignal)=>Promise<void>)=>Promise<void>}

const MODES=['song','solo','instrumental'], LANGUAGES=['de','en'], LENGTHS=[6,12,24,48,96]
const DRAFT='song'
/** What a person entered for a song. Accepting the license is not part of it. */
function stored(){
  const fresh={mode:'song',language:document.documentElement.lang.startsWith('de')?'de':'en',caption:'',lyrics:'',seconds:12,seed:42,bpm:110}
  try{
    const data=JSON.parse(draftOf(DRAFT)||'{}') as Partial<typeof fresh>
    const {mode,language,caption,lyrics,seconds,seed,bpm}={...fresh,...data}
    if(MODES.includes(mode)&&LANGUAGES.includes(language)&&LENGTHS.includes(seconds)&&Number.isFinite(seed)&&Number.isFinite(bpm)&&
      typeof caption==='string'&&caption.length<=600&&typeof lyrics==='string'&&lyrics.length<=4096)return {mode,language,caption,lyrics,seconds,seed,bpm}
  }catch{ /* damaged: start empty */ }
  return fresh
}

export function SongStudio({model,busy,blocked,perform}:Props){
  const t=useT()
  const [entry,change]=useState(stored)
  const {mode,language,caption,lyrics,seconds,seed,bpm}=entry
  const edit=(patch:Partial<typeof entry>)=>change(old=>({...old,...patch}))
  useEffect(()=>setDraft(DRAFT,entry.caption||entry.lyrics?JSON.stringify(entry):''),[entry])
  const [approved,accept]=useState('')
  const [result,set]=useState<{blob:Blob;url:string;name:string;saved:boolean}>()
  const panel=useRef<HTMLDivElement>(null)
  const url=result?.url
  useEffect(()=>()=>{if(url)URL.revokeObjectURL(url)},[url])
  const unsaved=!!result&&!result.saved
  useUnsaved(unsaved)
  const keep=(url:string)=>set(old=>old?.url===url?{...old,saved:true}:old)
  const missing=!caption.trim()?'needStyle':mode!=='instrumental'&&!lyrics.trim()?'needLyrics':
    !Number.isInteger(bpm)||bpm<40||bpm>220?'needTempo':!Number.isInteger(seed)||seed<0||seed>2147483647?'needSeed':
    approved!==model.id?'needLicense':undefined
  if(blocked)return <p className="tool-need">{blocked}</p>
  const why=missing&&(missing==='needLicense'?t('creative.guided.needLicense'):t(`creative.music.${missing}`))
  return <div className="song-studio" ref={panel}>
    <fieldset className="tool-form" disabled={busy}>
      <label>{t('models.workspace.songStyle')}<textarea value={caption} rows={2} maxLength={600} placeholder={t('work.song.styleExample')} onChange={e=>edit({caption:e.target.value})}/></label>
      <div className="form-row">
        <label>{t('models.workspace.songMode')}
          <select value={mode} onChange={e=>edit({mode:e.target.value})}>
            <option value="song">{t('models.workspace.songFull')}</option>
            <option value="solo">{t('models.workspace.songDry')}</option>
            <option value="instrumental">{t('models.workspace.songInst')}</option>
          </select>
        </label>
        <label>{t('models.workspace.songTime')}<select value={seconds} onChange={e=>edit({seconds:+e.target.value})}>
          {LENGTHS.map(v=><option key={v}>{v}</option>)}
        </select></label>
        {mode!=='instrumental' && <label>{t('models.workspace.songLanguage')}<select value={language} onChange={e=>edit({language:e.target.value})}>
          <option value="de">Deutsch</option><option value="en">English</option>
        </select></label>}
      </div>
      {mode!=='instrumental' && <label>{t('models.workspace.songLyrics')}<textarea rows={6} value={lyrics} maxLength={4096} placeholder={t('work.song.lyricsExample')} onChange={e=>edit({lyrics:e.target.value})}/></label>}
      <label><input type="checkbox" checked={approved===model.id} onChange={e=>accept(e.target.checked?model.id:'')}/>
        <span>{t('models.workspace.agree')} · {model.license.name}</span></label>
      <Go label={t('models.workspace.songGo')} disabled={busy} why={why&&<span id="studio-missing">{why}</span>} onClick={()=>{
        if(unsaved&&!ask(panel.current,t('creative.music.replace')))return
        void perform(async signal=>{
          const body=JSON.stringify({model:model.id,mode,language,lyrics:mode==='instrumental'?'':lyrics,caption,seconds,bpm,seed,consent:true})
          const r=await request('/api/workspace/audio/compose',{method:'POST',signal,body})
          const blob=await r.blob()
          signal.throwIfAborted()
          set({blob,url:URL.createObjectURL(blob),name:'Studio-'+mode+'-'+seed+'.wav',saved:false})
        })
      }}/>
      <More>
        <div className="form-row">
          <label>{t('work.song.tempo')}<input type="number" value={bpm} min={40} max={220} onChange={e=>edit({bpm:+e.target.value})}/></label>
          <label>{t('creative.words.seed')}<input type="number" value={seed} min={0} max={2147483647} onChange={e=>edit({seed:+e.target.value})}/></label>
        </div>
        <p>{t('models.workspace.songHelp')}</p>
      </More>
    </fieldset>
    {result && <section className="tool-result" aria-label={t('creative.music.song')}>
      <h4>{t('creative.music.song')}</h4>
      <audio controls src={result.url} aria-label={t('creative.music.song')}/>
      <div className="library-tools">
        <a className="btn btn--secondary btn--sm" download={result.name} href={result.url} onClick={()=>keep(result.url)}>{t('models.workspace.download')} · WAV</a>
        <ToTimeline blob={result.blob} disabled={busy} onAdd={()=>keep(result.url)}/>
      </div>
    </section>}
  </div>
}
