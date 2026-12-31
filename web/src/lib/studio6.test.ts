import {compareNative,resetNative,timeRender} from './imageTiming'
import {expect, it, vi} from 'vitest'
import {executeFlow, formsOf, node, sortLines, unchanged, validFlow, restoreFlow, type FlowNode} from './flow'
import {lineByLine} from './results'
import {readCut,saveCut} from './cutProject'
import {geometry,interpolate,plain,splitClip,type Clip} from './timeline'

const signal=new AbortController().signal
const graph:FlowNode[]=[{...node(1),kind:'unique',position:{x:77,y:12}},
  {...node(2,[1]),kind:'team',output:'video',instruction:'Answer in German.'}]
it('resumes a team without rerunning the first node, carries the review forward and only returns text',async()=>{
  const infer=vi.fn(async (_prompt:string,data:string)=>{
    const state=JSON.parse(data)
    expect(state.source).toBe('saved')
    return state.reviewer?'final':state.writer?'feedback':state.outline?'draft':'plan'
  })
  const report=vi.fn(), stages=vi.fn()
  await executeFlow(graph,'source',signal,infer,report,'error',{1:'saved'},stages)
  expect(report.mock.calls).toEqual([[1,'saved'],[2,'final']])
  expect(stages.mock.calls.map(x=>x[1])).toEqual(['outline','writer','reviewer','editedAnswer'])
  expect(infer).toHaveBeenCalledTimes(4)
})
it('rejects invalid graph coordinates, outputs and recovery data',()=>{
  expect(validFlow(graph)).toBe(true)
  expect(validFlow([{...node(1),output:'run'}])).toBe(false)
  expect(validFlow([{...node(1),position:{x:5,y:-1}}])).toBe(false)
  const snapshot={nodes:graph,source:'hello',profile:'normal',values:{1:'text',2:null}}
  const getItem=vi.fn(()=>JSON.stringify(snapshot))
  vi.stubGlobal('localStorage',{getItem})
  try{
    expect(restoreFlow()).toEqual(snapshot)
    getItem.mockReturnValueOnce(JSON.stringify({...snapshot,values:{1:{}}}))
    expect(restoreFlow()).toBeUndefined()
  }finally{vi.unstubAllGlobals()}
})
const keys=[{time:1,x:-20,y:10,opacity:0,zoom:.5},{time:3,x:20,y:-10,opacity:1,zoom:1.5}]
const clip:Clip={file:new File(['video'],'clip.mp4',{type:'video/mp4'}),url:'blob:source',video:true,
  id:1,start:1,end:3,duration:4,at:0,pan:0,gain:1,fade:0,motion:{...plain,keys,seconds:2}}
it('uses source time for motion after cuts and preserves picture aspect ratio',()=>{
  expect(interpolate(keys,2)).toEqual({time:2,x:0,y:0,zoom:1,opacity:.5})
  expect(interpolate(keys,6).x).toBe(20)
  expect(interpolate([],2).zoom).toBe(1)
  expect(geometry(1920,1080,800,600,clip,2)).toMatchObject({width:1440,x:240,height:1080,alpha:.25})
  expect(geometry(1920,1080,800,600,{...clip,motion:{...clip.motion!,transition:'wipe'}},2)).toMatchObject({alpha:.5,wipe:.5})
  // The second part goes on where the first ends: the same keys, but no second fade in from black
  expect(splitClip(clip,1,2)![1].motion).toEqual({...clip.motion,seconds:0})
})
it('saves 4K motion and rejects untrusted CSS and duplicate keyframes',async()=>{
  const saved=saveCut({clips:[clip],cues:[],filter:'none',edge:3840})
  const decode=async()=>clip
  const loaded=await readCut(saved,decode,signal)
  expect(loaded.edge).toBe(3840)
  expect(loaded.clips[0].motion).toEqual(clip.motion)
  for(const motion of [{...plain,effect:'url(input)'},{...plain,keys:[...keys,...keys]},{...plain,seconds:-5}]){
    await expect(readCut(saveCut({clips:[{...clip,motion}],cues:[],filter:'none'}),decode,signal)).rejects.toThrow()
  }
  await expect(readCut(saveCut({clips:[clip],cues:[],filter:'none',edge:12800}),decode,signal)).rejects.toThrow()
})

it('compares medians only for compatible variants, sizes and power modes and ignores broken data',()=>{
  let saved='invalid'
  vi.stubGlobal('localStorage',{getItem:()=>saved,setItem:(_:string,s:string)=>{saved=s},removeItem:()=>{saved=''}})
  try{
    const a={kind:'image',profile:'a',steps:4,sha256:'A'}
    const b={...a,sha256:'B'}
    const c={...a,profile:'c',sha256:'C'}
    for(const seconds of [NaN,-1,12,11,190,9]) timeRender(a,'ac',seconds)
    timeRender(a,'battery',2)
    timeRender(b,'ac',10)
    timeRender(c,'ac',1)
    expect(compareNative([a,b,b,c],a,'ac')).toEqual([{model:b,n:1,seconds:10},{model:a,n:4,seconds:11.5}])
    resetNative()
    expect(compareNative([a,b,c],a,'ac')).toEqual([])
  }finally{vi.unstubAllGlobals()}
})
it('stops the current review before requesting any more stages on abort',async()=>{
  const controller=new AbortController()
  const infer=vi.fn(async()=>{controller.abort();return 'partial'})
  const report=vi.fn()
  await expect(executeFlow(graph,'source',controller.signal,infer,report,'error')).rejects.toThrow()
  expect(infer).toHaveBeenCalledTimes(1)
  expect(report).toHaveBeenCalledTimes(1)
})
// The same list is in server/tests/test_schedule_runs.py: a flow gives the same result in the page and by schedule
const sorted=['','- Zebra','Apfel 2','Äpfel 9','Apfel 10','äpfelchen','Apfelsaft','birnen','Nudeln','Öl','Straße 1','Strasse 7','Zucker']
it('sorts lines like words, not by character code',()=>{
  expect(sortLines([...sorted].reverse())).toEqual(sorted)
})
it('keeps two texts apart where they come together, and lines of a list without a gap',async()=>{
  const report=vi.fn(), infer=vi.fn(async (instruction:string)=>instruction==='a'?'First:\n- one':'Second')
  const both:FlowNode[]=[{...node(1),instruction:'a'},{...node(2),instruction:'b'}]
  await executeFlow([...both,{...node(3,[1,2]),kind:'mergeText'},{...node(4,[1,2]),kind:'unique'}],'',signal,infer,report,'error')
  expect(report).toHaveBeenCalledWith(3,'First:\n- one\n\nSecond')
  expect(report).toHaveBeenCalledWith(4,'First:\n- one\nSecond')
})
it('fills a template with the result of any step before it, also of one that takes longer',async()=>{
  const report=vi.fn(), infer=vi.fn(async (instruction:string)=>instruction)
  const flow:FlowNode[]=[{...node(1),instruction:'one'},{...node(2,[1]),instruction:'two'},{...node(3),instruction:'three'},
    {...node(4,[2]),kind:'substitute',instruction:'{{1}}, {{input}}, {{3}}'}]
  await executeFlow(flow,'',signal,infer,report,'error')
  expect(report).toHaveBeenCalledWith(4,'one, two, three')
  // without a connection a change of that step still counts
  expect([...unchanged(flow,flow.map(n=>n.id===3?{...n,instruction:'other'}:n))]).toEqual([1,2])
  await expect(executeFlow([{...node(1),kind:'substitute',instruction:'{{1}}'}],'',signal,infer,report,'error')).rejects.toThrow('error')
})
it('knows whose words a result is made of: only the model writes Markdown',()=>{
  const flow:FlowNode[]=[{...node(1),kind:'sortLines'},{...node(2),instruction:'x'},{...node(3,[2]),kind:'unique'},
    {...node(4,[1]),kind:'substitute',instruction:'a {{input}}'},{...node(5),kind:'substitute',instruction:'{{2}}'},
    {...node(6,[2,1]),kind:'mergeText'},{...node(7,[1,4]),kind:'mergeText'},{...node(8,[2]),kind:'mergeText'}]
  const values=Object.fromEntries(flow.map(n=>[n.id,'x']))
  expect([...formsOf(flow,values).values()]).toEqual(['lines',undefined,'mixed','lines','mixed','mixed','lines',undefined])
  // a branch that was skipped has no part in it
  expect(formsOf(flow,{...values,2:undefined}).get(6)).toBe('lines')
})
// The same cases are in server/tests/test_schedule_runs.py
it('keeps the numbers and stars of lines in Markdown',()=>{
  expect(lineByLine('14. Mai\n3. Mai: 5*3*2\n**fett** Nutzer*innen')).toBe('14\\. Mai  \n3\\. Mai: 5\\*3\\*2  \n**fett** Nutzer\\*innen')
  expect(lineByLine('a\n```\n1. x*y\n```\n`b*c` 2*3')).toBe('a  \n```\n1. x*y\n```  \n`b*c` 2\\*3')
})
