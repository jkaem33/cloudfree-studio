const key='studio.imageTimes.v1'
type RecordTime={key:string;seconds:number}
export type Native={kind:string;sha256:string;profile?:string;steps?:number}
function read():RecordTime[]{
  try{
    const rows:unknown[]=JSON.parse(localStorage.getItem(key)||'[]')
    return rows.filter((v):v is RecordTime=>!!v&&typeof v==='object'&&'key' in v&&typeof v.key==='string'&&
      'seconds' in v&&typeof v.seconds==='number'&&v.seconds>0&&Number.isFinite(v.seconds)).slice(-240)
  }catch{return []}
}
function id(m:Native,mode:string){return JSON.stringify([m.sha256,m.profile,m.steps,mode])}
export function timeRender(m:Native,mode:string,seconds:number){
  if(!m.profile || m.kind!=='image'||!Number.isFinite(seconds)||seconds<=0)return
  try{localStorage.setItem(key,JSON.stringify([...read().slice(-239),{key:id(m,mode),seconds}]))}catch{return}
}
export function compareNative<T extends Native>(list:T[],selected:T|undefined,mode:string){
  if(!selected?.profile||selected.kind!=='image')return []
  const history=read()
  return list.filter((m,i)=>m.kind==='image'&&m.profile===selected.profile&&m.steps===selected.steps&&
    list.findIndex(o=>o.sha256===m.sha256)===i).flatMap(model=>{
    const values=history.filter(v=>v.key===id(model,mode)).slice(-7).map(v=>v.seconds).sort((a,b)=>a-b)
    const n=values.length
    if(!n)return []
    return [{model,n,seconds:(values[Math.floor((n-1)/2)]+values[Math.floor(n/2)])/2}]
  }).sort((a,b)=>a.seconds-b.seconds)
}
export function resetNative(){try{localStorage.removeItem(key)}catch{return}}
