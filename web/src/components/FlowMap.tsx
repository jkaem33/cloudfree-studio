import {useId,useRef,useState} from 'react'
import {useT} from '../i18n'
import type {FlowNode} from '../lib/flow'

type Point={x:number;y:number}
const WIDTH=168,HEIGHT=60 // of a box, see .flow-map button
/** Where a line from the middle of a box to another point leaves the box. */
function edge({x,y}:Point,to:Point):Point{
  const dx=to.x-x,dy=to.y-y
  const part=Math.min(dx?WIDTH/2/Math.abs(dx):Infinity,dy?HEIGHT/2/Math.abs(dy):Infinity,1)
  return {x:x+dx*part,y:y+dy*part}
}
export function FlowMap({nodes,set}:{nodes:FlowNode[];set:(nodes:FlowNode[])=>void}){
  const t=useT()
  const arrow=useId()
  const [selected,select]=useState<number>()
  const drag=useRef<{id:number;start:Point;origin:Point;moved:boolean}|null>(null)
  const positions=new Map<number,Point>()
  nodes.forEach((n,i)=>positions.set(n.id,n.position??{x:16+i%2*206,y:16+Math.floor(i/2)*96}))
  const width=Math.max(370,...Array.from(positions.values(),p=>p.x+WIDTH+16))
  const height=Math.max(110,...Array.from(positions.values(),p=>p.y+HEIGHT+16))
  function move(id:number,x:number,y:number){
    const limit=(v:number)=>Math.round(Math.max(8,Math.min(3000,v)))
    set(nodes.map(n=>n.id===id?{...n,position:{x:limit(x),y:limit(y)}}:n))
  }
  function link(id:number){
    if(!selected || !positions.has(selected))return select(id)
    select(undefined)
    if(id===selected)return
    const [a,b]=nodes.filter(n=>[selected,id].includes(n.id))
    set(nodes.map(n=>n===b?{...b,parents:b.parents.includes(a.id)?b.parents.filter(p=>p!==a.id):[...b.parents,a.id]}:n))
  }
  return <section>
    <div className="library-tools"><strong>{t('models.workspace.flowMap')}</strong>
      <button className="btn btn--ghost btn--sm" onClick={()=>set(nodes.map(n=>({...n,position:undefined})))}>{t('models.workspace.autoLayout')}</button></div>
    <p>{t('models.workspace.moveNode')}</p>
    <div className="flow-map"><div style={{position:'relative',width,height}}>
      <svg width={width} height={height} aria-hidden="true">
        <defs><marker id={arrow} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" markerHeight="5" orient="auto"><path d="M0 0L10 5L0 10z" fill="var(--accent-ink)"/></marker></defs>
        {nodes.flatMap(n=>n.parents.map(id=>{
          const middle=(p:Point)=>({x:p.x+WIDTH/2,y:p.y+HEIGHT/2}),from=middle(positions.get(id)!),to=middle(positions.get(n.id)!)
          const a=edge(from,to),b=edge(to,from)
          return <line key={id+'-'+n.id} x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke="var(--accent-ink)" strokeWidth="2" markerEnd={`url(#${arrow})`}/>
        }))}
      </svg>
      {nodes.map(n=>{
        const p=positions.get(n.id)!
        const does=n.instruction.trim()&&!['unique','sortLines','mergeText'].includes(n.kind)?n.instruction.trim():t(`models.workspace.${n.kind}`)
        return <button key={n.id} type="button" className="btn btn--secondary" style={{left:p.x,top:p.y}} aria-pressed={selected===n.id} title={does}
          onClick={e=>{if(!e.detail||!drag.current?.moved)link(n.id);drag.current=null}}
          onPointerDown={e=>{if(!e.isPrimary)return
            drag.current={id:n.id,start:{x:e.clientX,y:e.clientY},origin:p,moved:false}
            e.currentTarget.setPointerCapture(e.pointerId)
          }}
          onPointerMove={e=>{
            const d=drag.current
            if(!d||d.id!==n.id||!e.currentTarget.hasPointerCapture(e.pointerId))return
            const dx=e.clientX-d.start.x,dy=e.clientY-d.start.y
            if(Math.hypot(dx,dy)>4)d.moved=true
            if(d.moved)move(n.id,d.origin.x+dx,d.origin.y+dy)
          }}
          onKeyDown={e=>{
            if(!e.key.startsWith('Arrow'))return
            e.preventDefault()
            const d=e.shiftKey?30:6
            move(n.id,p.x+(e.key==='ArrowRight'?d:e.key==='ArrowLeft'?-d:0),p.y+(e.key==='ArrowDown'?d:e.key==='ArrowUp'?-d:0))
          }}><b>{n.id}</b><span>{does}</span></button>
      })}
    </div></div>
  </section>
}
