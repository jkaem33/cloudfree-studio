import {useState,type RefObject} from 'react'
import {formatNumber,useT} from '../i18n'
import type {Face,Tracking} from '../lib/renderStream'
import {NumberField} from './NumberField'

/** A face from a time on. The person allows each one separately. */
export type Target={at:number;point:[number,number];rights:boolean}
const MAX_TARGETS=32

/** 65.2 -> "1:05.2" (German "1:05,2"): a cut is often less than a second away. */
export const moment=(seconds:number)=>{
  const tenths=Math.round(seconds*10)
  return Math.floor(tenths/600)+':'+formatNumber(tenths%600/10,{minimumIntegerDigits:2,minimumFractionDigits:1,maximumFractionDigits:1})
}

/** The frame can show other faces than the one that was allowed, so every new place needs a new yes. */
export function LipTargets({video,targets,setTargets,chosen,choose,find,busy}:{
  video:RefObject<HTMLVideoElement|null>; targets:Target[]; setTargets:(targets:Target[])=>void
  chosen:number; choose:(index:number)=>void; busy:boolean
  find:(at:number)=>Promise<{faces:Face[];at:number}|undefined>
}) {
  const t=useT()
  const [found,setFound]=useState<{faces:Face[];at:number}>()
  const [error,setError]=useState('')
  const target=targets[chosen]
  const change=(patch:Partial<Target>)=>setTargets(targets.map((item,i)=>i===chosen?{...item,rights:false,...patch}:item))

  /** The crosshair in the middle at the start is only a preset: the first real choice replaces it. */
  function add(at:number,[x,y,w,h]:Face){
    const kept=targets.filter(item=>item.rights||item.at!==0||item.point.some(v=>v!==.5))
    if(kept.some(item=>Math.abs(item.at-at)<.05))return setError(t('creative.lips.order'))
    if(kept.length>=MAX_TARGETS)return setError(t('creative.lips.full',{count:MAX_TARGETS}))
    const next:Target={at,point:[x+w/2,y+h/2],rights:false}
    const all=[...kept,next].sort((a,b)=>a.at-b.at)
    setError('')
    setFound(undefined)
    setTargets(all)
    choose(all.indexOf(next))
  }

  return <fieldset className="lip-targets"><legend>{t('creative.lips.targets')}</legend>
    <p>{t('creative.lips.help')}</p>
    <button type="button" className="btn btn--secondary btn--sm" disabled={busy} onClick={()=>{
      const view=video.current
      view?.pause()
      setError('')
      void find(view?.currentTime??0).then(setFound)
    }}>{t('creative.lips.find')}</button>
    {found && <div className="library-tools" role="group" aria-label={moment(found.at)}>
      {found.faces.length?found.faces.map((face,i)=><button type="button" key={i} className="btn btn--secondary btn--sm" disabled={busy}
        onClick={()=>add(found.at,face)}>{t('creative.lips.choose',{n:i+1})} · {moment(found.at)}</button>)
        :<p>{t('creative.lips.none')}</p>}
    </div>}
    {error && <p role="alert">{error}</p>}
    <ul>{targets.map((item,i)=><li key={item.at}>
      <button type="button" className="btn btn--ghost btn--sm" aria-pressed={i===chosen} disabled={busy} onClick={()=>{
        choose(i)
        if(video.current)video.current.currentTime=item.at
      }}>{t('creative.lips.target',{time:moment(item.at)})}</button>
      <label><input type="checkbox" checked={item.rights} disabled={busy}
        onChange={e=>setTargets(targets.map((other,j)=>i===j?{...other,rights:e.target.checked}:other))}/> {t('models.workspace.lipConsent')}</label>
      {targets.length>1 && <button type="button" className="btn btn--ghost btn--sm" disabled={busy} onClick={()=>{
        setTargets(targets.filter((_,j)=>i!==j))
        choose(Math.max(0,chosen-(i<=chosen?1:0)))
      }}>{t('creative.lips.remove',{time:moment(item.at)})}</button>}
    </li>)}</ul>
    {target && <div className="library-tools" role="group" aria-label={t('models.workspace.lipPoint')}>
      {(['X','Y'] as const).map((name,i)=><label key={name}>{name} (%)
        <NumberField min={0} max={100} value={Math.round(target.point[i]*100)} disabled={busy}
          onValue={v=>change({point:target.point.map((old,j)=>i===j?v/100:old) as [number,number]})}/></label>)}
    </div>}
    <p>{target && t('creative.lips.chosen',{time:moment(target.at)})}</p>
  </fieldset>
}

/** What happened when: in words and times, not only as a colour. */
export function Passages({tracking,onlyFound,pick,busy}:{tracking:Tracking;onlyFound:boolean;pick?:(at:number)=>void;busy:boolean}) {
  const t=useT()
  const {synced,skipped,segments}=tracking
  return <section aria-label={t('creative.lips.segments')} className="lip-passages">
    <p>{t(onlyFound?'creative.lips.checked':'creative.lips.summary',{synced:formatNumber(synced),skipped:formatNumber(skipped)})}</p>
    <ul>{segments.map(({from,to,state})=><li key={from}>
      <span>{t('creative.lips.passage',{from:moment(from),to:moment(to)})}</span>
      <strong>{t(state==='synced'&&onlyFound?'creative.lips.found':`creative.lips.${state}`)}</strong>
      {pick && state!=='synced' && <button type="button" className="btn btn--ghost btn--sm" disabled={busy}
        onClick={()=>pick(from)}>{t('creative.lips.here',{time:moment(from)})}</button>}
    </li>)}</ul>
  </section>
}
