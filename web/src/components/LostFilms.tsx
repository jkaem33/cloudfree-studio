import {useEffect, useEffectEvent, useRef, useState} from 'react'
import {request} from '../api/client'
import {formatDate, useT} from '../i18n'
import {formatBytes} from '../lib/models'
import {FILMS, FILMS_CHANGED} from '../lib/renderStream'
import {ask} from '../lib/unsaved'
import {errorText} from '../state/studio'
import {ToTimeline} from './Creative'

type Film={id:string;name:string;at:string;size:number;media:string}

/** Videos that were finished while no window could receive them. Nothing is shown without one. */
export function LostFilms({busy}:{busy:boolean}) {
  const t=useT()
  const box=useRef<HTMLElement>(null)
  const [films,setFilms]=useState<Film[]>([])
  const [clips,setClips]=useState<Record<string,Blob>>({})
  const [error,setError]=useState('')
  const look=useEffectEvent(()=>{
    request(FILMS).then(r=>r.json()).then((found?:{films?:Film[]})=>setFilms(Array.isArray(found?.films)?found.films:[])).catch(()=>{})
  })
  useEffect(()=>{
    const changed=()=>look()
    window.addEventListener(FILMS_CHANGED,changed)
    return ()=>window.removeEventListener(FILMS_CHANGED,changed)
  },[])
  // A job of another window may have ended meanwhile
  useEffect(()=>{if(!busy)look()},[busy])
  const attempt=(task:()=>Promise<void>)=>{
    setError('')
    task().catch(e=>setError(errorText(e)))
  }
  if(!films.length && !error)return null
  return <section ref={box} className="lost" aria-label={t('creative.films.title')}>
    <h3>{t('creative.films.title')}</h3>
    <p>{t('creative.films.help')}</p>
    <ul className="lost-films">
      {films.map(film=><li key={film.id}>
        <p>{t('creative.films.one',{name:film.name,date:formatDate(film.at),size:formatBytes(film.size)})}</p>
        <video controls preload="metadata" className="timeline-view" src={FILMS+'/'+film.id} aria-label={film.name}/>
        <div className="library-tools">
          <a className="btn btn--secondary btn--sm" href={FILMS+'/'+film.id} download={film.media==='video/webm'?'Studio.webm':'Studio.mp4'}>{t('creative.films.save')}</a>
          {clips[film.id]?<ToTimeline blob={clips[film.id]} disabled={busy}/>
            :<button type="button" className="btn btn--secondary btn--sm" disabled={busy} onClick={()=>attempt(async()=>{
              const blob=await (await request(FILMS+'/'+film.id)).blob()
              setClips(all=>({...all,[film.id]:blob}))
              window.dispatchEvent(new CustomEvent('studio:clip',{detail:{file:new File([blob],'Studio.'+(film.media==='video/webm'?'webm':'mp4'),{type:film.media})}}))
            })}>{t('models.workspace.addTimeline')}</button>}
          <button type="button" className="btn btn--ghost btn--sm" onClick={()=>{
            if(ask(box.current,t('creative.films.sure')))attempt(async()=>{
              await request(FILMS+'/'+film.id,{method:'DELETE'})
              window.dispatchEvent(new Event(FILMS_CHANGED))
            })
          }}>{t('creative.films.remove')}</button>
        </div>
      </li>)}
    </ul>
    {error && <p role="alert">{error}</p>}
  </section>
}
