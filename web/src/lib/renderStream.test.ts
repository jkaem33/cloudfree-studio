import {afterEach,it,expect,vi} from 'vitest'
import {receiveRender} from './renderStream'

const encoder=new TextEncoder()
const source=encoder.encode('{"done":2,"total":3}\n{"media":"image/png","size":4,"frames":3}\n')
const data=Uint8Array.of(...source,0,10,128,255)
function stream(...parts:Uint8Array[]){
  return new Response(new ReadableStream({start(ctrl){for(const p of parts)ctrl.enqueue(p);ctrl.close()}}))
}
it('handles every split point including mixed binary and JSON packets',async()=>{
  for(let i=0;i<=data.length;i++){
    const report=vi.fn()
    const {blob,frames}=await receiveRender(stream(data.slice(0,i),data.slice(i)),report,'failed')
    expect(report).toHaveBeenCalledWith({done:2,total:3})
    expect(frames).toBe(3)
    expect(blob.type).toBe('image/png')
    expect(new Uint8Array(await blob.arrayBuffer())).toEqual(data.slice(-4))
  }
})
it('rejects truncation, surplus bytes, and late errors',async()=>{
  await expect(receiveRender(stream(data.slice(0,-1)),vi.fn(),'missing')).rejects.toThrow('missing')
  await expect(receiveRender(stream(data,data),vi.fn(),'invalid')).rejects.toThrow('invalid')
  await expect(receiveRender(stream(encoder.encode('{"error":"Model"}\n')),vi.fn(),'missing')).rejects.toThrow('Model')
  const page='{"media":"text/html","size":4,"frames":1}\n<b>x'
  await expect(receiveRender(stream(encoder.encode(page)),vi.fn(),'wrong type')).rejects.toThrow('wrong type')
})
it('returns faces and tracking without a file, and the pause with its reason',async()=>{
  const report=vi.fn()
  const tracking={synced:3,skipped:2,stopped_at:.12,segments:[{from:0,to:.12,state:'synced'},{from:.12,to:.2,state:'cut'}]}
  const lines=[{done:1,total:5,paused:'Battery'},{frames:5,size:0,tracking}].map(line=>JSON.stringify(line)+'\n').join('')
  const result=await receiveRender(stream(encoder.encode(lines)),report,'failed')
  expect(report).toHaveBeenCalledWith({done:1,total:5,paused:'Battery'})
  expect(result.tracking).toEqual(tracking)
  expect(result.blob.size).toBe(0)
})
it('keeps bytes in order when it packs a long film into parts',async()=>{
  const size=130*1024**2, piece=new Uint8Array(13*1024**2)
  const response=new Response(new ReadableStream({start(ctrl){
    ctrl.enqueue(encoder.encode(JSON.stringify({media:'video/mp4',size,frames:1})+'\n'))
    for(let i=0;i<10;i++){const part=piece.slice();part[0]=i+1;ctrl.enqueue(part)}
    ctrl.close()
  }}))
  const {blob}=await receiveRender(response,vi.fn(),'failed')
  expect(blob.size).toBe(size)
  for(let i=0;i<10;i++)expect(new Uint8Array(await blob.slice(i*piece.length,i*piece.length+1).arrayBuffer())[0]).toBe(i+1)
})

/** A film of four bytes that the server keeps as `f1` until it is confirmed. */
const kept=(bytes:number[],broken?:unknown)=>new Response(new ReadableStream({start(ctrl){
  ctrl.enqueue(Uint8Array.of(...encoder.encode('{"media":"video/mp4","size":4,"frames":3,"kept":"f1"}\n'),...bytes))
  if(broken)queueMicrotask(()=>ctrl.error(broken));else ctrl.close()
}}))
const calls:string[]=[]
function server(answers:(()=>Response)[]) {
  calls.length=0
  vi.stubGlobal('window',new EventTarget())
  vi.stubGlobal('fetch',async(path:string,init:RequestInit={})=>{
    calls.push((init.method??'GET')+' '+path)
    return init.method==='DELETE'?Response.json({removed:true}):answers.shift()!()
  })
}
afterEach(()=>{vi.unstubAllGlobals()})
it('confirms a film only after its last byte',async()=>{
  server([])
  const {blob,...notes}=await receiveRender(kept([1,2,3,4]),vi.fn(),'failed')
  expect(blob.size).toBe(4)
  expect(notes).toEqual({frames:3})
  expect(calls).toEqual(['DELETE /api/workspace/films/f1'])
})
it('fetches a finished film again when the handover breaks off',async()=>{
  for(const broken of [undefined,TypeError('network')]){
    server([()=>{throw TypeError('still down')},()=>new Response(Uint8Array.of(9)),()=>new Response(Uint8Array.of(1,2,3,4))])
    const {blob,frames}=await receiveRender(kept([1,2],broken),vi.fn(),'failed')
    expect([...new Uint8Array(await blob.arrayBuffer())]).toEqual([1,2,3,4])
    expect(blob.type).toBe('video/mp4')
    expect(frames).toBe(3)
    expect(calls).toEqual([...Array(3).fill('GET /api/workspace/films/f1'),'DELETE /api/workspace/films/f1'])
  }
})
it('leaves the film on the server when it cannot be fetched, and after Stop',async()=>{
  const down=()=>{throw TypeError('down')}
  server([down,down,down])
  const changed=vi.fn()
  window.addEventListener('studio:films',changed)
  await expect(receiveRender(kept([1,2]),vi.fn(),'failed')).rejects.toThrow('did not arrive')
  expect(changed).toHaveBeenCalledTimes(1)
  expect(calls).not.toContain('DELETE /api/workspace/films/f1')
  server([])
  await expect(receiveRender(kept([1],new DOMException('stop','AbortError')),vi.fn(),'failed')).rejects.toThrow('stop')
  expect(calls).toEqual([])
})
