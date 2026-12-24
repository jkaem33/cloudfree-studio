import {useEffect, useRef, useState} from 'react'
import {request} from '../api/client'
import type {Model} from '../api/models'
import {useT} from '../i18n'
import {draftOf, setDraft} from '../lib/drafts'
import {ask, useUnsaved} from '../lib/unsaved'
import {ToTimeline} from './Creative'
import {ModelsButton} from './ModelsButton'

type Props={model?:Model;selected:string;busy:boolean;perform:(task:(signal:AbortSignal)=>Promise<void>)=>Promise<void>}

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

export function SongStudio({model,selected,busy,perform}:Props){
  const t=useT()
  const [entry,change]=useState(stored)
  const {mode,language,caption,lyrics,seconds,seed,bpm}=entry
  const edit=(patch:Partial<typeof entry>)=>change(old=>({...old,...patch}))
  useEffect(()=>setDraft(DRAFT,entry.caption||entry.lyrics?JSON.stringify(entry):''),[entry])
  const [approved,accept]=useState('')
  const [result,set]=useState<{blob:Blob;url:string;name:string;saved:boolean}>()
  const panel=useRef<HTMLDetailsElement>(null)
  const url=result?.url
  useEffect(()=>()=>{if(url)URL.revokeObjectURL(url)},[url])
  const unsaved=!!result&&!result.saved
  useUnsaved(unsaved)
  const keep=(url:string)=>set(old=>old?.url===url?{...old,saved:true}:old)
  const missing=!caption.trim()?'needStyle':mode!=='instrumental'&&!lyrics.trim()?'needLyrics':
    !Number.isInteger(bpm)||bpm<40||bpm>220?'needTempo':!Number.isInteger(seed)||seed<0||seed>2147483647?'needSeed':
    approved!==model?.id?'needLicense':undefined
  return <details className="song-studio" ref={panel} open={selected==='ace-step-1.5-turbo'}>
    <summary>{t('models.workspace.songTitle')}</summary>
    {model?<fieldset className="layer-tools" disabled={busy}>
      <p>{t('models.workspace.songHelp')}</p>
      <label>{t('models.workspace.songMode')}
        <select value={mode} onChange={e=>edit({mode:e.target.value})}>
          <option value="song">{t('models.workspace.songFull')}</option>
          <option value="solo">{t('models.workspace.songDry')}</option>
          <option value="instrumental">{t('models.workspace.songInst')}</option>
        </select>
      </label>
      <label>{t('models.workspace.songStyle')}<textarea value={caption} rows={2} maxLength={600} onChange={e=>edit({caption:e.target.value})}/></label>
      {mode!=='instrumental' && <>
        <label>{t('models.workspace.songLanguage')}<select value={language} onChange={e=>edit({language:e.target.value})}>
          <option value="de">Deutsch</option><option value="en">English</option>
        </select></label>
        <label>{t('models.workspace.songLyrics')}<textarea rows={5} value={lyrics} maxLength={4096} onChange={e=>edit({lyrics:e.target.value})}/></label>
      </>}
      <div className="library-tools">
        <label>{t('models.workspace.songTime')}<select value={seconds} onChange={e=>edit({seconds:+e.target.value})}>
          {LENGTHS.map(v=><option key={v}>{v}</option>)}
        </select></label>
        <label>{t('creative.words.bpm')}<input type="number" value={bpm} min={40} max={220} onChange={e=>edit({bpm:+e.target.value})}/></label>
        <label>{t('creative.words.seed')}<input type="number" value={seed} min={0} max={2147483647} onChange={e=>edit({seed:+e.target.value})}/></label>
      </div>
      <label><input type="checkbox" checked={approved===model.id} onChange={e=>accept(e.target.checked?model.id:'')}/>
        {t('models.workspace.agree')} · {model.license.name}</label>
      <button className="btn btn--primary" disabled={!!missing} aria-describedby={missing&&'studio-missing'} onClick={()=>{
        if(unsaved&&!ask(panel.current,t('creative.music.replace')))return
        void perform(async signal=>{
        const body=JSON.stringify({model:model.id,mode,language,lyrics:mode==='instrumental'?'':lyrics,caption,seconds,bpm,seed,consent:true})
        const r=await request('/api/workspace/audio/compose',{method:'POST',signal,body})
        const blob=await r.blob()
        signal.throwIfAborted()
        set({blob,url:URL.createObjectURL(blob),name:'Studio-'+mode+'-'+seed+'.wav',saved:false})
        })
      }}>{t('models.workspace.songGo')}</button>
      {missing && !busy && <p id="studio-missing">{t(`creative.music.${missing}`)}</p>}
    </fieldset>:<p>{t('models.workspace.songMissing')} <ModelsButton/></p>}
    {result && <div className="library-tools"><audio controls src={result.url} aria-label={t('creative.music.song')}/>
      <a className="btn btn--secondary" download={result.name} href={result.url} onClick={()=>keep(result.url)}>{t('models.workspace.download')} · WAV</a>
      <ToTimeline blob={result.blob} disabled={busy} onAdd={()=>keep(result.url)}/>
    </div>}
  </details>
}
