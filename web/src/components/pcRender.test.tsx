// @vitest-environment jsdom
// The workspace's picture and video tools on Windows and Linux (stable-diffusion.cpp).
import {act} from 'react'
import {createRoot,type Root} from 'react-dom/client'
import {afterEach,beforeEach,expect,it,vi} from 'vitest'
import type {Model} from '../api/models'
import {canRender} from '../lib/platform'
import {pace} from '../lib/renderStream'
import {setDraft} from '../lib/drafts'
import {RenderModels} from './Creative'
import {Guided} from './Guided'

const system=vi.hoisted(()=>({status:{} as object}))
vi.mock('../state/studio',async original=>({...await original<object>(),useStudio:()=>({status:system.status,jobs:[]})}))
vi.mock('./LayerEditor',()=>({LayerEditor:()=>null}))

const pc=(images:object)=>({features:{platform:{os:'linux',apple_silicon:false},images}}) as never
const model=(id:string,extra={})=>({id,name:id,variant:'',role:'image',backend:'sdcpp',requires:[],license:{name:'License'},...extra}) as unknown as Model
const MODELS=[model('klein',{edits:true}),model('z-image'),model('esrgan',{role:'upscale'}),model('wan',{role:'video'}),
  model('canny',{role:'control',compatibility:{architecture:'sd15-controlnet-canny'}}),model('depth',{role:'control',compatibility:{architecture:'sd15-controlnet-depth'}})]
let host:HTMLElement,root:Root,sent:Record<string,unknown>[]
const text=()=>host.textContent??''
const settle=()=>new Promise(ok=>setTimeout(ok,30))
async function pick(select:HTMLSelectElement,value:string){
  await act(async()=>{
    Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype,'value')!.set!.call(select,value)
    select.dispatchEvent(new Event('change',{bubbles:true}))
  })
}
beforeEach(()=>{
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
  system.status=pc({supported:true,available:true})
  sent=[]
  Object.assign(URL,{createObjectURL:()=>'blob:1',revokeObjectURL:()=>{}})
  vi.stubGlobal('fetch',async(path:string,init:RequestInit={})=>{
    if(path.endsWith('/cache'))return Response.json({jobs:0,bytes:0,oldest:null,folder:''})
    if(init.method!=='POST')return Response.json([
      {name:'wan',kind:'video',file:'wan.gguf',license:'License',sha256:'a',label:'Wan',text_only:false},
      {name:'ink',kind:'lora',file:'style-b.safetensors',license:'own',sha256:'b'}])
    const all=await new Promise<Uint8Array>(ok=>{const r=new FileReader();r.onload=()=>ok(new Uint8Array(r.result as ArrayBuffer));r.readAsArrayBuffer(init.body as Blob)})
    sent.push(JSON.parse(new TextDecoder().decode(all.slice(4,4+new DataView(all.buffer).getUint32(0,true)))))
    return new Response(JSON.stringify({frames:1,size:3,media:'image/png'})+'\nabc')
  })
  host=document.body.appendChild(document.createElement('div'));root=createRoot(host)
})
afterEach(()=>{act(()=>root.unmount());host.remove();vi.unstubAllGlobals()})
const perform=async(task:(signal:AbortSignal)=>Promise<void>)=>{await task(new AbortController().signal)}

it('knows where pictures can be made',()=>{
  expect(canRender({})).toBe(true)
  expect(canRender(pc({supported:true,available:false,reason:'model_missing'}))).toBe(true)
  expect(canRender(pc({supported:false,available:false,reason:'platform'}))).toBe(false)
})
it('uses the estimate of the server until the speed is known',()=>{
  const minutes=pace(()=>{})
  expect(minutes({done:0,total:4,estimate:1200})).toBe(20)
  expect(minutes({done:2,total:4,estimate:1200})).toBe(10)
  expect(minutes({done:0,total:0})).toBe(0)
})
it('offers clips and .safetensors styles, and no strength that has no effect',async()=>{
  await act(async()=>root.render(<RenderModels shown busy={false} perform={perform}/>))
  expect(host.querySelector('input[accept=".safetensors"]')).toBeTruthy()
  await act(async()=>{window.dispatchEvent(new CustomEvent('studio:render',{detail:'wan'}));await settle()})
  expect(text()).toContain('wan.gguf')
  const field=[...host.querySelectorAll<HTMLInputElement>('input[type=file]')].find(i=>i.accept.startsWith('image/png'))!
  Object.defineProperty(field,'files',{value:[new File(['x'],'a.png',{type:'image/png'})],configurable:true})
  await act(async()=>{field.dispatchEvent(new Event('change',{bubbles:true}))})
  expect(text()).toContain('a.png')
  expect(text()).not.toContain('Variation from initial image')
  await pick(host.querySelector<HTMLSelectElement>('select[data-render]')!,'ink')
  expect([...host.querySelectorAll('button')].some(b=>b.textContent==='Remove this style')).toBe(true)
})
it('offers only what one run can do',async()=>{
  setDraft('work.prompt','blue')
  await act(async()=>root.render(<Guided catalog={{list:null,reload:async()=>null}} busy={false} selected="canny" models={MODELS} perform={perform}/>))
  // one model needs no choice: then only its license names it
  const offered=()=>{
    const choice=host.querySelector<HTMLSelectElement>('select[data-model]')
    return choice?[...choice.options].map(o=>o.value):MODELS.map(m=>m.id).filter(id=>text().includes(id+' · License'))
  }
  const aim=(name:string)=>act(async()=>{[...host.querySelectorAll<HTMLButtonElement>('.work-choice')].find(b=>b.textContent!.startsWith(name))!.click()})
  await aim('Enlarge');expect(offered()).toEqual(['esrgan'])
  await aim('Change the look');expect(offered()).toEqual(['klein'])
  await aim('Match the lips');expect([offered(),text()]).toEqual([[],expect.stringContaining('This needs a model')])
  await aim('Keep the outline');expect(offered()).toEqual(['canny','depth'])
  expect(text()).toContain('white outlines on black')
  for(const gone of ['Follow the source in several ways','Follow the source from','Follow the source until','Priority'])expect(text()).not.toContain(gone)
  const field=host.querySelector<HTMLInputElement>('.file-field input')!
  Object.defineProperty(field,'files',{value:[new File(['x'],'a.png',{type:'image/png'})],configurable:true})
  await act(async()=>{field.dispatchEvent(new Event('change',{bubbles:true}))})
  const boxes=()=>[...host.querySelectorAll('label')]
  await act(async()=>{for(const label of boxes().filter(l=>/finished guide|I accept/.test(l.textContent??'')))label.querySelector('input')!.click()})
  await act(async()=>{[...host.querySelectorAll('button')].find(b=>b.className.includes('primary'))!.click();await settle()})
  expect(sent[0]).toMatchObject({model:'canny',prepared:true,strength:1,start:0,end:1,importance:'balanced',guides:[]})
})
