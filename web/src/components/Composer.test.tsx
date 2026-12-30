// @vitest-environment jsdom
import {act} from 'react'
import {createRoot,type Root} from 'react-dom/client'
import {afterEach,beforeEach,expect,it,vi} from 'vitest'
import type {Model} from '../api/models'
import {DRAFT_KEY,openDraft} from '../lib/scoreDraft'
import {anyUnsaved} from '../lib/unsaved'
import {Composer} from './Composer'
import {SongStudio} from './SongStudio'

vi.mock('../state/studio',async original=>({...await original<object>(),useStudio:()=>({status:{},jobs:[]})}))
;(globalThis as {IS_REACT_ACT_ENVIRONMENT?:boolean}).IS_REACT_ACT_ENVIRONMENT=true
let host:HTMLElement, root:Root, failed:string, sent:Record<string,unknown>[]
const voice=(id:string,role:string)=>({id,name:id,role,license:{name:'License'}}) as unknown as Model
const perform=async(task:(signal:AbortSignal)=>Promise<void>)=>{await task(new AbortController().signal).catch(e=>{failed=String(e)})}
const show=()=>act(async()=>root.render(<><Composer busy={false} selected="" perform={perform} singers={[voice('piper','tts'),voice('toki','singing')]}/>
  <SongStudio model={voice('ace','music')} blocked={null} busy={false} perform={perform}/></>))
const button=(name:string)=>[...host.querySelectorAll('button')].find(b=>b.textContent===name||b.getAttribute('aria-label')===name)!
const press=(name:string)=>act(async()=>{button(name).click();await new Promise(ok=>setTimeout(ok,20))})
const type=(field:HTMLTextAreaElement|HTMLSelectElement,value:string)=>act(async()=>{
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field),'value')!.set!.call(field,value)
  field.dispatchEvent(new Event(field.tagName==='SELECT'?'change':'input',{bubbles:true}))
})
const written=()=>host.querySelector<HTMLTextAreaElement>('[aria-describedby=note-hint]')!
const draft=()=>openDraft(localStorage.getItem(DRAFT_KEY)!)
beforeEach(async()=>{
  failed='';sent=[];localStorage.clear()
  let n=0
  URL.createObjectURL=()=>'blob:'+n++;URL.revokeObjectURL=()=>{}
  vi.stubGlobal('fetch',async(_:string,init:RequestInit)=>{sent.push(JSON.parse(String(init.body)));return new Response('wav')})
  vi.stubGlobal('OfflineAudioContext',class{decodeAudioData(){return Promise.reject(Error('decode'))}})
  host=document.createElement('div');document.body.append(host);root=createRoot(host)
  await show()
})
afterEach(()=>{act(()=>root.unmount());host.remove();vi.unstubAllGlobals();vi.restoreAllMocks()})

it('keeps the composition over a new start and undoes one action at a time',async()=>{
  const notes=written()
  await type(notes,'[69,0,72]')
  await press('Insert after note 1')
  expect(draft().notes).toEqual([69,69,0,72])
  await press('Delete note 3')
  await press('Undo')
  expect(draft().notes).toEqual([69,69,0,72])
  act(()=>root.unmount());root=createRoot(host);await show()
  expect(written().value).toBe('[69,69,0,72]')
})
it('says why nothing can be sung, and keeps the vocals when the mix fails',async()=>{
  await type(written(),'[69,0,72]')
  const reason=()=>host.querySelector('#song-missing')?.textContent
  const lyrics=[...host.querySelectorAll('textarea')].find(a=>a.value==='ra')!
  await type(lyrics,'a b c');expect(reason()).toContain('2 syllables')
  await type(lyrics,'la 7');expect(reason()).toContain('“7”')
  await type(lyrics,'la lu');expect(reason()).toContain('license')
  await act(async()=>{host.querySelector<HTMLInputElement>('.song-vocals input[type=checkbox]')!.click()})
  await press('Generate vocals')
  expect(sent[0]).toMatchObject({model:'piper',notes:[69,0,72],lyrics:'la lu'})
  expect(failed).toContain('The vocals are ready')
  expect(host.querySelector('audio')!.getAttribute('aria-label')).toBe('Listen to the vocals')
  expect(anyUnsaved()).toBe(true)
  // The name belongs to the voice that sang, not to the one that is selected now
  await type([...host.querySelectorAll('select')].find(s=>s.value==='piper')!,'toki')
  expect(host.querySelector('a[download]')!.getAttribute('download')).toBe('Studio-Vocal.wav')
  expect(host.textContent).toContain('earlier version')
})
it('asks before a finished song is replaced',async()=>{
  const studio=host.querySelector<HTMLElement>('.song-studio')!
  const areas=studio.querySelectorAll('textarea')
  expect(studio.textContent).toContain('Describe the style')
  await type(areas[0],'jazz');await type(areas[1],'words')
  await act(async()=>studio.querySelector<HTMLInputElement>('input[type=checkbox]')!.click())
  const start=()=>act(async()=>{studio.querySelector<HTMLButtonElement>('.btn--primary')!.click();await new Promise(ok=>setTimeout(ok,20))})
  await start()
  expect([sent.length,anyUnsaved()]).toEqual([1,true])
  const question=vi.spyOn(window,'confirm').mockReturnValue(false)
  await start()
  expect([question.mock.calls.length,sent.length]).toEqual([1,1])
})
it('keeps asking while the timeline has not taken the song',async()=>{
  const studio=host.querySelector<HTMLElement>('.song-studio')!
  const areas=studio.querySelectorAll('textarea')
  await type(areas[0],'jazz');await type(areas[1],'words')
  await act(async()=>studio.querySelector<HTMLInputElement>('input[type=checkbox]')!.click())
  await act(async()=>{studio.querySelector<HTMLButtonElement>('.btn--primary')!.click();await new Promise(ok=>setTimeout(ok,20))})
  let accept=()=>{}
  const receive=(event:Event)=>{accept=(event as CustomEvent).detail.onAdd}
  window.addEventListener('studio:clip',receive)
  await press('Add to timeline')
  window.removeEventListener('studio:clip',receive)
  expect(anyUnsaved()).toBe(true)
  act(()=>accept())
  expect(anyUnsaved()).toBe(false)
})

it('takes an instrumental from a description and keeps lyrics and voice',async()=>{
  await act(async()=>root.render(<Composer busy={false} selected="" perform={perform} singers={[voice('piper','tts')]}/>))
  await type([...host.querySelectorAll('textarea')].find(a=>a.value==='ra')!,'la')
  expect(button('Compose the piece').disabled).toBe(true)
  await type(host.querySelector('textarea')!,'calm evening')
  const before=draft()
  vi.stubGlobal('fetch',async()=>Response.json({text:JSON.stringify({notes:Array(32).fill(60),tempo:90,style:'house',instrument:0,bars:8,bass:true,drums:false})}))
  await press('Compose the piece')
  expect(failed).toBe('')
  expect(draft()).toMatchObject({notes:Array(32).fill(60),tempo:90,song:true,lyrics:'la',vibrato:before.vibrato,breath:before.breath})
  expect(host.querySelector('textarea')!.value).toBe('calm evening')
})
it('keeps what was entered for a song over a new start, but not the consent',async()=>{
  const studio=()=>host.querySelector<HTMLElement>('.song-studio')!
  await type(studio().querySelectorAll('textarea')[0],'jazz');await type(studio().querySelectorAll('textarea')[1],'words')
  await type([...studio().querySelectorAll('select')].find(s=>s.value==='12')!,'48')
  await act(async()=>studio().querySelector<HTMLInputElement>('input[type=checkbox]')!.click())
  act(()=>root.unmount());root=createRoot(host);await show()
  expect([...studio().querySelectorAll('textarea')].map(a=>a.value)).toEqual(['jazz','words'])
  expect([...studio().querySelectorAll('select')].some(s=>s.value==='48')).toBe(true)
  expect(studio().querySelector<HTMLInputElement>('input[type=checkbox]')!.checked).toBe(false)
  // damaged or from another version: an empty form, not a broken page
  act(()=>root.unmount());localStorage.setItem('studio.text.song','{"caption":7,"seconds":"x"}')
  root=createRoot(host);await show()
  expect([...studio().querySelectorAll('textarea')].map(a=>a.value)).toEqual(['',''])
})
