import {useState} from 'react'
import {request} from '../api/client'
import {useT} from '../i18n'
import {errorText} from '../state/studio'

/** Saves a finished picture (PNG) of a workspace tool in the gallery. */
export function ToGallery({picture,source,disabled,onSaved}:{picture:()=>Promise<Blob|null>|Blob;/** The gallery picture it was made from. */source?:string;disabled?:boolean;onSaved?:()=>void}) {
  const t=useT()
  const [busy,setBusy]=useState(false)
  const [note,setNote]=useState('')
  const [error,setError]=useState('')
  async function save() {
    setBusy(true)
    setNote('')
    setError('')
    try{
      const blob=await picture()
      if(!blob)throw Error(t('creative.layers.failed'))
      const response=await request('/api/workspace/picture'+(source?'?source_image_id='+encodeURIComponent(source):''),{method:'POST',body:blob,headers:{'Content-Type':'image/png'}})
      setNote(t('creative.gallery.saved',{sheet:(await response.json()).sheet}))
      onSaved?.()
    }catch(e){setError(errorText(e))}
    finally{setBusy(false)}
  }
  return <>
    <button type="button" className="btn btn--secondary btn--sm" disabled={disabled||busy} onClick={()=>void save()}>{t('creative.gallery.add')}</button>
    <span role="status">{note}</span>
    {error && <span role="alert">{error}</span>}
  </>
}
