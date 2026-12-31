import {useRef,useState} from 'react'
import {useT} from '../i18n'
import type {Clip} from '../lib/timeline'

type Edge='start'|'end'
/**
 * The place of a clip in the film; a clip that goes on after the film has a longer track. Both ends can be dragged;
 * the fields "From" and "To" do the same with the keyboard.
 * While an end is held the scale stays as it was, so that the end stays under the pointer.
 */
export function TimelineTrack({clip,length,onTrim,onDone}:{clip:Clip;length:number;onTrim:(edge:Edge,seconds:number)=>void;onDone:()=>void}) {
  const t=useT()
  const box=useRef<HTMLDivElement>(null)
  const held=useRef<{edge:Edge;x:number;from?:number}>(undefined)
  const [scale,hold]=useState<number>()
  const all=scale??(length||1), left=Math.min(100,clip.at/all*100)
  const release=()=>{
    if(!held.current)return
    held.current=undefined
    hold(undefined)
    onDone()
  }
  return <div className="timeline-track" ref={box} tabIndex={-1}>
    <span style={{marginLeft:left+'%',width:Math.min(100-left,(clip.end-clip.start)/all*100)+'%'}}>
      {(['start','end'] as const).map(edge=><i key={edge} data-edge={edge} aria-hidden title={t(edge==='start'?'creative.timeline.dragStart':'creative.timeline.dragEnd')}
        onPointerDown={e=>{
          if(e.button || e.currentTarget.closest('fieldset:disabled'))return
          e.preventDefault()
          // Undo works where the focus is. A number typed in a field counts now, so the drag begins with the first move
          box.current?.focus({preventScroll:true})
          e.currentTarget.setPointerCapture(e.pointerId)
          held.current={edge,x:e.clientX}
          hold(all)
        }}
        onPointerMove={e=>{
          const width=box.current?.clientWidth
          if(held.current && width)onTrim(edge,Math.round(((held.current.from??=clip[edge])+(e.clientX-held.current.x)/width*all)*100)/100)
        }}
        onPointerUp={release} onPointerCancel={release} onLostPointerCapture={release}/>)}
    </span>
  </div>
}
