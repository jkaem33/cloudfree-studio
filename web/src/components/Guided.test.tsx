// @vitest-environment jsdom
import {act} from 'react'
import {createRoot,type Root} from 'react-dom/client'
import {afterEach,beforeEach,expect,it,vi} from 'vitest'
import type {Model} from '../api/models'
import type {Video} from '../api/videos'
import {setDraft} from '../lib/drafts'
import {anyUnsaved} from '../lib/unsaved'
import {dropVideo,putVideo} from '../state/videos'
import {Guided} from './Guided'

;(globalThis as {IS_REACT_ACT_ENVIRONMENT?:boolean}).IS_REACT_ACT_ENVIRONMENT=true
vi.mock('../state/studio',async original=>({...await original<object>(),useStudio:()=>({status:{},jobs:[]})}))
vi.mock('./LayerEditor',()=>({LayerEditor:({onDirty}:{onDirty?:(dirty:boolean)=>void})=><button onClick={()=>onDirty?.(true)}>add layer</button>}))

type Header={kind:string;model:string;strength:number;targets?:{at:number;point:number[];rights:boolean}[];gallery:boolean}
const model=(id:string,extra={})=>({id,name:id,variant:'',role:'image',backend:'x',requires:[],license:{name:'License'},...extra}) as unknown as Model
const tracking={synced:2,skipped:3,stopped_at:.1,segments:[{from:0,to:.1,state:'synced'},{from:.1,to:.4,state:'ambiguous'}]}
let host:HTMLElement, root:Root, sent:Header[], fail:boolean

const button=(text:string)=>[...host.querySelectorAll('button')].find(b=>b.textContent?.includes(text))!
const press=(text:string)=>act(async()=>{button(text).click();await new Promise(ok=>setTimeout(ok,40))})
const check=(text:string)=>act(async()=>{[...host.querySelectorAll('label')].filter(l=>l.textContent?.includes(text)).forEach(l=>{const box=l.querySelector('input')!;if(!box.checked)box.click()})})
const reason=()=>host.querySelector('#guided-missing')?.textContent
async function pick(select:HTMLSelectElement,value:string){
  await act(async()=>{
    Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype,'value')!.set!.call(select,value)
    select.dispatchEvent(new Event('change',{bubbles:true}))
  })
}
async function file(name:string,type:string){
  const fields=host.querySelectorAll<HTMLInputElement>('.file-field input')
  const input=[...fields].find(i=>i.accept.includes(type.split('/')[0]))!
  Object.defineProperty(input,'files',{value:[new File(['x'],name,{type})],configurable:true})
  await act(async()=>{input.dispatchEvent(new Event('change',{bubbles:true}))})
}
/** The person first says what should happen; then only the models for that are offered. */
const aim=(name:string)=>act(async()=>{[...host.querySelectorAll<HTMLButtonElement>('.work-choice')].find(b=>b.textContent!.startsWith(name))!.click()})
const models=()=>[...host.querySelectorAll('label')].find(l=>l.textContent?.startsWith('Transformation model'))!.querySelector('select')!
beforeEach(async()=>{
  localStorage.clear();setDraft('work.prompt','a prompt')
  sent=[];fail=false
  let n=0
  URL.createObjectURL=()=>'blob:'+n++
  URL.revokeObjectURL=()=>{}
  HTMLMediaElement.prototype.pause=()=>{}
  vi.stubGlobal('fetch',async(path:string,init:RequestInit={})=>{
    if(path.endsWith('/cache'))return Response.json({jobs:2,bytes:1.5e9,oldest:1.7e9,folder:'/data/frames'})
    const all=await new Promise<Uint8Array>(ok=>{const r=new FileReader();r.onload=()=>ok(new Uint8Array(r.result as ArrayBuffer));r.readAsArrayBuffer(init.body as Blob)})
    const size=new DataView(all.buffer).getUint32(0,true)
    const h=JSON.parse(new TextDecoder().decode(all.slice(4,4+size))) as Header
    sent.push(h)
    const line=(o:object)=>JSON.stringify(o)+'\n'
    if(fail)return new Response(line({error:'Broken'}))
    if(h.kind==='faces')return new Response(line({frames:1,size:0,at:0,faces:[[.1,.1,.2,.2],[.5,.4,.2,.2]]}))
    if(h.kind==='track')return new Response(line({frames:5,size:0,tracking}))
    return new Response(line({frames:5,size:3,media:h.kind==='video'?'video/mp4':'image/png',...(h.targets&&{tracking})})+'abc')
  })
  host=document.createElement('div');document.body.append(host);root=createRoot(host)
  await act(async()=>root.render(<Guided catalog={{list:null,reload:async()=>null}} busy={false} selected="wav2lip-96"
    models={[model('realesrgan'),model('wav2lip-96'),model('wan-2.2-ti2v-5b',{role:'video'}),model('lineart',{role:'control',compatibility:{architecture:'sd15-controlnet-lineart'}}),
      model('canny',{role:'control',compatibility:{architecture:'sd15-controlnet-canny'}})]}
    perform={async task=>{await task(new AbortController().signal).catch(()=>{})}}/>))
})
afterEach(()=>{act(()=>root.unmount());host.remove();vi.unstubAllGlobals();vi.restoreAllMocks()})

it('starts Wan at the size it was trained for, and marks the small one as rough',async()=>{
  const edge=()=>[...host.querySelectorAll('label')].find(l=>l.textContent?.startsWith('Long edge'))!.querySelector('select')!
  await aim('Keep the outline');await pick(models(),'canny');expect(edge().value).toBe('512')
  await aim('Change the look');expect(host.textContent).toContain('wan-2.2-ti2v-5b · License');expect(edge().value).toBe('832')
  expect([...edge().options].map(o=>o.text)).toEqual(['512 · faster, but rough','832'])
  await pick(edge(),'512');expect(edge().value).toBe('512')
  await aim('Keep the outline');expect(edge().value).toBe('512')
})
it('says what is missing, and sends full strength where the result replaces the picture',async()=>{
  vi.spyOn(window,'confirm').mockReturnValue(true)
  expect(reason()).toContain('Choose a file')
  await aim('Keep the outline');await pick(models(),'lineart');await file('a.png','image/png')
  expect(reason()).toContain('license')
  await check('License');expect(reason()).toBeUndefined()
  expect(host.textContent).not.toContain('Redraw strength')
  await press('Create the new picture')
  await pick(models(),'canny');await check('License');await press('Create the new picture')
  expect(sent.map(h=>h.strength)).toEqual([1,.6])
})
it('asks for every face, sends the targets and shows skipped passages in words',async()=>{
  await file('a.mp4','video/mp4');await check('License')
  expect(reason()).toContain('permission')
  await press('Find faces');await press('Use face 2')
  expect(reason()).toContain('permission')
  await check('I have permission')
  await press('Check where')
  expect(sent.at(-1)).toMatchObject({kind:'track',strength:1,targets:[{at:0,point:[.6,.5],rights:true}]})
  expect(host.querySelector('.lip-passages')!.textContent).toContain('two faces could not be told apart')
  await press('Transform full video')
  expect(sent.at(-1)!.kind).toBe('video')
  expect(host.textContent).toContain('Lips changed in 2 frames, unchanged in 3 frames')
})
it('does not decode a voice file that is hours long',async()=>{
  const decode=vi.fn()
  vi.stubGlobal('OfflineAudioContext',class{decodeAudioData=decode})
  vi.stubGlobal('Audio',class{
    duration=3*3600
    set src(_:string){queueMicrotask(()=>(this as {onloadedmetadata?:()=>void}).onloadedmetadata?.())}
    removeAttribute(){}
    load(){}
  })
  await file('a.mp4','video/mp4');await file('voice.flac','audio/flac');await check('License');await check('I have permission')
  await press('Transform full video')
  expect(decode).not.toHaveBeenCalled()
  expect(sent).toHaveLength(0)
})
it('keeps a finished film when the next run fails, and asks before it is replaced',async()=>{
  const question=vi.spyOn(window,'confirm').mockReturnValue(false)
  await file('a.mp4','video/mp4');await check('License');await check('I have permission')
  await press('Transform full video')
  expect(anyUnsaved()).toBe(true)
  await press('Transform full video')
  expect([question.mock.calls.length,sent.length]).toEqual([1,1])
  question.mockReturnValue(true);fail=true
  await press('Transform full video')
  expect(sent).toHaveLength(2)
  expect(host.querySelector('a[download]')).not.toBeNull()
  await act(async()=>{const a=host.querySelector<HTMLAnchorElement>('a[download]')!;a.addEventListener('click',e=>e.preventDefault());a.click()})
  expect(anyUnsaved()).toBe(false)
})
it('names size, age and folder of the frames that are still on the disk',()=>
  expect(host.textContent).toMatch(/1[.,]5.GB from 2 jobs.*\/data\/frames/))
it('asks before a new result replaces unsaved layers on a saved picture or on a preview',async()=>{
  const question=vi.spyOn(window,'confirm').mockReturnValue(false)
  await aim('Keep the outline');await pick(models(),'lineart');await file('a.png','image/png');await check('License')
  await press('Create the new picture')
  await act(async()=>{const a=host.querySelector<HTMLAnchorElement>('a[download]')!;a.addEventListener('click',e=>e.preventDefault());a.click()})
  await press('add layer');await press('Create the new picture')
  expect([question.mock.calls.length,sent.length]).toEqual([1,1])
  expect(question.mock.calls[0][0]).toContain('layers')
  question.mockReturnValue(true)
  await file('a.mp4','video/mp4');await check('License')
  const preview=()=>act(async()=>{host.querySelector<HTMLButtonElement>('.tool-go .btn--secondary')!.click();await new Promise(ok=>setTimeout(ok,40))})
  await preview()
  expect([question.mock.calls.length,sent.at(-1)!.kind]).toEqual([2,'preview'])
  await preview()
  expect([question.mock.calls.length,sent.length]).toEqual([2,3])
  question.mockReturnValue(false)
  await press('add layer');await preview()
  expect([question.mock.calls.length,sent.length]).toEqual([3,3])
})
it('takes one of the own videos in place of a file',async()=>{
  // as in a browser: closing gives the focus back
  let from:HTMLElement|null
  HTMLDialogElement.prototype.showModal=function(){from=document.activeElement as HTMLElement;this.open=true}
  HTMLDialogElement.prototype.close=function(){if(this.open)from?.focus();this.open=false}
  Element.prototype.scrollTo=()=>{}
  expect(button('From your videos')).toBeUndefined()
  const own=(id:string,title:string)=>({id,title,state:'done',created_at:'2026-12-30T01:00:00Z',prompt:'',duration:2,type:'video/mp4',url:`/api/videos/${id}/file`,poster:`/${id}.jpg`}) as unknown as Video
  act(()=>{putVideo(own('a','Waves'));putVideo(own('b','Dunes'))})
  try{
    button('From your videos').focus()
    await press('From your videos')
    const dialog=host.querySelector('dialog')!, item=(name:string)=>dialog.querySelector<HTMLButtonElement>(`[aria-label^="${name}"]`)!
    expect(dialog.querySelector('h2')!.textContent).toBe('Choose a video')
    act(()=>item('Waves').click());act(()=>item('Dunes').click())
    expect([item('Waves'),item('Dunes')].map(i=>i.getAttribute('aria-pressed'))).toEqual(['false','true'])
    let at:Element|null=null
    const loaded=vi.fn(async()=>{at=document.activeElement;return new Response('film')})
    vi.stubGlobal('fetch',loaded)
    act(()=>button('Take 1 video').focus())
    await press('Take 1 video')
    // what runs next remembers where the focus was, to bring it back there
    expect(at).toBe(button('From your videos'))
    expect(loaded.mock.calls[0]).toContain('/api/videos/b/file')
    expect(host.querySelector('dialog')).toBeNull()
    expect(host.querySelector('.file-field')!.textContent).toContain('Dunes.mp4')
  }finally{act(()=>{dropVideo('a');dropVideo('b')})}
})
it('takes the size WebKit corrects after the first picture',async()=>{
  const film=async(event:string,width:number)=>{
    const video=host.querySelector('video')!
    Object.defineProperties(video,{videoWidth:{value:width,configurable:true},videoHeight:{value:192,configurable:true}})
    await act(async()=>{video.dispatchEvent(new Event(event))})
  }
  await aim('Enlarge');expect(host.textContent).toContain('realesrgan · License');await file('wide.mp4','video/mp4')
  await film('loadedmetadata',320)
  expect(host.textContent).toContain('320 × 192')
  await film('resize',640)
  expect(host.textContent).toContain('640 × 192')
})

const choice=(name:string)=>[...host.querySelectorAll<HTMLButtonElement>('.work-choice')].find(b=>b.textContent!.startsWith(name))!
const offered=()=>host.querySelector('.get-model__names')?.textContent
it('offers the models for a pose, lines or depth right there, together with the one that finds them',async()=>{
  const entry=(id:string,gb:number,extra={})=>model(id,{state:'not_installed',supported:true,edits:false,size_bytes:gb*1e9,remaining_bytes: gb*1e9, missing_bytes: gb*1e9,license:{name:'License',requires_acceptance:false},fit:{fit:'good',reason:null},...extra})
  const pose=entry('sd15-controlnet-openpose-sdcpp',5.7,{role:'control',backend:'sdcpp'}), lines=entry('sd15-controlnet-canny-sdcpp',5.7,{role:'control',backend:'sdcpp'})
  const all=[entry('sd15-controlnet-openpose',2.9,{role:'control',supported:false}),pose,lines,entry('sd15-controlnet-depth-sdcpp',5.7,{role:'control',backend:'sdcpp'}),
    entry('dwpose-384',.4,{role:'vision'}),entry('depth-anything-v2-small',.1,{role:'vision'}),entry('realesrgan-sdcpp',.1,{role:'upscale',backend:'sdcpp'})]
  const show=(installed:string[])=>act(async()=>root.render(<Guided key="offer" busy={false} selected="" perform={async()=>{}}
    models={all.filter(m=>installed.includes(m.id))} catalog={{reload:async()=>null,list:{models:all.map(m=>installed.includes(m.id)?{...m,state:'installed'}:m)} as never}}/>))
  await show([])
  expect(offered()).toBe('realesrgan-sdcpp · 100 MB')
  await aim('Keep the outline')
  expect(['Pose','Lines','Depth'].map(name=>choice(name).textContent)).toEqual([
    'PoseHow the people stand and moveStill to download: 6.1 GB','LinesThe outlines and edgesStill to download: 5.7 GB','DepthWhat is near and what is farStill to download: 5.8 GB'])
  expect([choice('Pose').ariaPressed??choice('Pose').getAttribute('aria-pressed'),offered()]).toEqual(['true','sd15-controlnet-openpose-sdcpp · 5.7 GB + dwpose-384 · 400 MB'])
  await act(async()=>choice('Lines').click())
  expect(offered()).toBe('sd15-controlnet-canny-sdcpp · 5.7 GB')
  // It has arrived: the tool goes on with what was chosen
  await show([lines.id,pose.id])
  expect([offered(),choice('Lines').getAttribute('aria-pressed'),!!host.querySelector('.file-field')]).toEqual([undefined,'true',true])
  // The one for poses works only with a finished stick figure as long as the second model is missing
  await act(async()=>choice('Pose').click())
  await file('a.png','image/png')
  expect([offered(),reason()]).toEqual(['dwpose-384 · 400 MB','First download the model that is still missing above.'])
  await check('is already')
  expect([offered(),reason()]).toEqual([undefined,'Accept the license of the model.'])
})
