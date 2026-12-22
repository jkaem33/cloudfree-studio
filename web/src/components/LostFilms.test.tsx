// @vitest-environment jsdom
import {act} from 'react'
import {createRoot,type Root} from 'react-dom/client'
import {afterEach,beforeEach,expect,it,vi} from 'vitest'
import {FILMS_CHANGED} from '../lib/renderStream'
import {LostFilms} from './LostFilms'

;(globalThis as {IS_REACT_ACT_ENVIRONMENT?:boolean}).IS_REACT_ACT_ENVIRONMENT=true
let host:HTMLElement, root:Root, films:object[]
const later=()=>act(async()=>{await new Promise(ok=>setTimeout(ok,10))})
const press=(text:string)=>act(async()=>{[...host.querySelectorAll('button')].find(b=>b.textContent===text)!.click();await new Promise(ok=>setTimeout(ok,10))})
beforeEach(async()=>{
  films=[]
  vi.stubGlobal('fetch',async(path:string,init:RequestInit={})=>{
    if(init.method==='DELETE'){films=[];return Response.json({removed:true})}
    return path.endsWith('/films')?Response.json({films}):new Response('film')
  })
  host=document.createElement('div');document.body.append(host);root=createRoot(host)
  await act(async()=>root.render(<LostFilms busy={false}/>))
  await later()
})
afterEach(()=>{act(()=>root.unmount());host.remove();vi.unstubAllGlobals();vi.restoreAllMocks()})

it('shows nothing until a film is left behind, then offers it for saving, the timeline and deleting',async()=>{
  expect(host.innerHTML).toBe('')
  films=[{id:'f1',name:'Wan 2.2',at:'2026-12-22T10:00:00',size:4,media:'video/mp4'}]
  await act(async()=>{window.dispatchEvent(new Event(FILMS_CHANGED))})
  await later()
  expect(host.textContent).toContain('Wan 2.2')
  const link=host.querySelector('a')!
  expect([link.getAttribute('href'),link.download]).toEqual(['/api/workspace/films/f1','Studio.mp4'])
  const clip=vi.fn()
  window.addEventListener('studio:clip',clip,{once:true})
  await press('Add to timeline')
  expect((clip.mock.calls[0][0] as CustomEvent<{file:File}>).detail.file.type).toBe('video/mp4')
  const sure=vi.spyOn(window,'confirm').mockReturnValue(false)
  await press('Delete')
  expect(films).toHaveLength(1)
  sure.mockReturnValue(true)
  await press('Delete')
  expect(host.innerHTML).toBe('')
})
