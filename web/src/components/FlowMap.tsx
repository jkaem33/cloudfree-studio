import {useRef,useState} from 'react'
import {useT} from '../i18n'
import type {FlowNode} from '../lib/flow'

type Point={x:number;y:number}
export function FlowMap({nodes,set}:{nodes:FlowNode[];set:(nodes:FlowNode[])=>void}){
  const t=useT()
  const [selected,select]=useState<number>()
  const drag=useRef<{id:number;start:Point;origin:Point;moved:boolean}|null>(null)
  const positions=new Map<number,Point>()
  nodes.forEach((n,i)=>positions.set(n.id,n.position??{x:16+i%2*180,y:18+Math.floor(i/2)*94}))
  const width=Math.max(370,...Array.from(positions.values(),p=>p.x+188))
  const height=Math.max(190,...Array.from(positions.values(),p=>p.y+80))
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
        {nodes.flatMap(n=>n.parents.map(id=>{
          const p=positions.get(id)!,q=positions.get(n.id)!
          const x=p.x+75,y=p.y+24,a=q.x+75,b=q.y+24
          return <line key={id+'-'+n.id} x1={x} y1={y} x2={a} y2={b} stroke="var(--accent-ink)" strokeWidth="2"/>
        }))}
      </svg>
      {nodes.map(n=>{
        const p=positions.get(n.id)!
        return <button key={n.id} className="btn btn--secondary" style={{left:p.x,top:p.y}} aria-pressed={selected===n.id}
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
          }}>#{n.id} · {t(`models.workspace.${n.kind}`)}</button>
      })}
    </div></div>
  </section>
}
