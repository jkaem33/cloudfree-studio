import type {Model} from '../api/models'
import { FileField } from './FileField'
import {FlowMap} from './FlowMap'
import { FlowDraft } from './FlowDraft'
import {restoreFlow,recoveryKey,unchanged,type Roles,type Snapshot} from '../lib/flow'
import {CutOff,runStep} from '../lib/step'
import {useDraft} from '../lib/drafts'
import { useRef, useState } from 'react'
import { useT } from '../i18n'
import { executeFlow, node, validFlow, graphKey, type FlowNode } from '../lib/flow'
import { downloadText } from '../lib/chatExport'

type Tool={name:string;nodes:FlowNode[]}
const toolKey='studio.localTools.v1'
function readTools():Tool[]{
  try {
    const data=JSON.parse(localStorage.getItem(toolKey)||'[]')
    return data.filter((v:Tool)=>typeof v?.name==='string' && v.name.length<=60 && validFlow(v.nodes)).slice(0,24)
  }catch{return []}
}

const only=<T,>(values:Record<number,T>,ids:Set<number>):Record<number,T>=>
  Object.fromEntries(Object.entries(values).filter(([id])=>ids.has(+id)))

type Props = {models:Model[]; propose:(plan:{action:NonNullable<FlowNode['output']>;value:string})=>void; nodes:FlowNode[]; set:(nodes:FlowNode[])=>void; source:string; steps:string[]; profile:string; busy:boolean; onOutput:(text:string)=>void
  /** The input with passages from the shared folders, when the person allowed it. */
  material:()=>Promise<string>
  progress:(text:string)=>void
  /** Why workflows may not run, null: they may. */
  blocked:string|null
  perform:(task:(signal:AbortSignal)=>Promise<void>)=>Promise<void>}
export function FlowEditor({models,propose,nodes,set,source,steps,profile,busy,onOutput,perform,material,progress,blocked}:Props) {
  const t = useT()
  const [tools,save]=useState(readTools)
  const [tool,title]=useDraft('work.tool')
  const [roles,assign]=useState<Roles>({})
  const roleOptions=models.filter(m=>!m.retired&&m.compatibility?.level!=='incompatible'&&m.compatibility?.check!=='failed'&&
    (!m.license.requires_acceptance||m.license.accepted))
  function store(data:Tool[]){
    void perform(async()=>{localStorage.setItem(toolKey,JSON.stringify(data));save(data);title('')})
  }
  const [values,update] = useState<Record<number,string|undefined>>({})
  const [recover,enable]=useState(false)
  const [saved,refresh]=useState(()=>restoreFlow())
  const [reports,show]=useState<Record<number,string[]>>({})
  /** The node whose answer stopped at the length limit, and the run it belongs to. */
  const [cut,stopAt]=useState<{node:number;text:string;state:Snapshot;kept:boolean}>()
  // Answers of the current run: "Continue" must not ask again for what is already there
  const answers=useRef(new Map<string,{text:string;whole:boolean}>())
  const [replaced,remember]=useState<{nodes:FlowNode[];roles:Roles}>()
  /** The graph on screen can come back after another one took its place. */
  const keepFor=(next:FlowNode[])=>{
    if((nodes.length>1||nodes.some(n=>n.instruction.trim()))&&JSON.stringify(nodes)!==JSON.stringify(next))remember({nodes,roles})
  }

  /** `snapshot`: a saved run, which brings its own graph. With `goOn` the cut run: it goes on with the graph
   *  on screen, because steps after the cut one may have changed since; input and style stay as they were. */
  async function run(signal:AbortSignal,snapshot?:Snapshot,goOn=false){
    const state:Snapshot=!snapshot?{nodes,source:await material(),profile,values:{},roles}
      :goOn?{...snapshot,nodes,roles,values:only(snapshot.values,unchanged(snapshot.nodes,nodes))}
      :{...snapshot,values:{...snapshot.values}}
    if(!goOn){
      if(snapshot){keepFor(snapshot.nodes);set(snapshot.nodes);assign(snapshot.roles??{})}
      answers.current.clear()
      // going on keeps the partial answer until there is a whole one: the next request may fail
      update({});stopAt(undefined)
    }
    // the finished stages of a cut review come again from the kept answers, those of a finished one do not
    show(goOn?only(reports,new Set(Object.keys(state.values).map(Number))):{})
    // a run that was being saved goes on being saved after "Continue the answer"
    const kept=recover||(goOn?!!cut?.kept:!!snapshot)
    const persist=()=>{
      if(kept){
        localStorage.setItem(recoveryKey,JSON.stringify(state))
        refresh({...state,values:{...state.values}})
      }
    }
    persist()
    try{
      await executeFlow(state.nodes,state.source,signal,async(instruction,text,role)=>{
        const picked=role&&state.roles?.[role]
        if(picked&&!models.some(m=>m.id===picked))throw Error(t('work.flow.roleGone',{role:t(`models.workspace.${role}`)}))
        const key=JSON.stringify([instruction,text,picked])
        const before=answers.current.get(key)
        if(goOn&&before?.whole)return before.text
        progress([t('models.workspace.graph'),role&&t(`models.workspace.${role}`),instruction.slice(0,80)].filter(Boolean).join(' · '))
        const answer=await runStep({instruction,text,profile:state.profile,...(picked&&{model:picked})},signal,goOn?before?.text:'')
        answers.current.set(key,{text:answer.text,whole:!answer.truncated})
        if(answer.truncated)throw new CutOff(answer.text)
        return answer.text
      },(id,text)=>{
        state.values[id]=text??null
        update(old=>({...old,[id]:text}))
        if(id===cut?.node)stopAt(undefined)
        persist()
      },t('models.workspace.flowError'),state.values,(id,stage,text)=>{
        show(old=>({...old,[id]:[...old[id]||[],t(`models.workspace.${stage}`)+' · '+text]}))
      })
    }catch(e){
      // stages that did not come again before the error are still there
      if(goOn)show(now=>({...reports,...now}))
      if(!(e instanceof CutOff)||!e.node)throw e
      stopAt({node:e.node,text:e.text,state,kept})
    }
  }
  /** Moving a node or choosing an output keeps every result; a changed step drops its own and the later ones. */
  const change=(list:FlowNode[])=>{
    const same=unchanged(nodes,list)
    set(list);update(old=>only(old,same));show(old=>only(old,same))
    if(cut&&!same.has(cut.node))stopAt(undefined)
  }
  /** Another workflow takes the place of this one. The old one can come back. */
  const replace=(list:FlowNode[])=>{
    keepFor(list)
    set(list);update({});show({});stopAt(undefined)
  }
  return <details>
    <summary>{t('models.workspace.graph')}</summary>
    <p>{t('models.workspace.flowHelp')}</p>
    <fieldset disabled={busy} className="layer-tools">
      <FlowDraft blocked={blocked} perform={perform} progress={progress} onDraft={replace}/>
      <div className="library-tools">
        <button className="btn btn--secondary btn--sm" disabled={!steps.length || steps.length>16}
          onClick={() => replace(steps.map((instruction,i) => ({...node(i+1,i?[i]:[]),instruction})))}>
          {t('models.workspace.fromSteps')}</button>
        <button className="btn btn--secondary btn--sm" onClick={() => void perform(async () => {
          localStorage.setItem(graphKey,JSON.stringify(nodes))
        })}>{t('models.workspace.save')}</button>
        <button className="btn btn--secondary btn--sm" onClick={() => downloadText('Studio-flow.json',JSON.stringify(nodes,null,2),'application/json')}>{t('work.flow.save')}</button>
        <FileField label={t('work.flow.open')} accept=".json" onFiles={([file])=>void perform(async ()=>{
          let data:unknown
          try{data=JSON.parse(await file.text())}catch{throw Error(t('work.error.json'))}
          if(file.size>500000||!validFlow(data)) throw Error(t('work.flow.notFlow'))
          replace(data)
        })}/>
      </div>
      {replaced&&<p role="status">{t('work.flow.replaced')} <button className="btn btn--ghost btn--sm"
        onClick={()=>{set(replaced.nodes);assign(replaced.roles);remember(undefined);update({});show({});stopAt(undefined)}}>{t('work.flow.undo')}</button></p>}
      <details>
        <summary>{t('models.workspace.toolsGuide')} · {tools.length}</summary>
        <p>{t('models.workspace.toolsHint')}</p>
        <div className="library-tools">
          <input value={tool} placeholder={t('models.workspace.toolTitle')} aria-label={t('models.workspace.toolTitle')} maxLength={60} onChange={e=>title(e.target.value)}/>
          <button className="btn btn--secondary btn--sm" disabled={!tool.trim()||tools.length>=24||tools.some(v=>v.name===tool.trim())}
            onClick={()=>store([...tools,{name:tool.trim(),nodes}])}>{t('models.workspace.addTool')}</button>
        </div>
        {tools.map(v=><details key={v.name}>
          <summary>{v.name}</summary>
          <pre>{v.nodes.map(n=>'#'+n.id+' '+n.kind+' '+n.instruction).join('\n')}</pre>
          <button className="btn btn--secondary btn--sm" onClick={()=>replace(v.nodes)}>{t('models.workspace.previewTool')}</button>
          <button className="btn btn--ghost btn--sm" onClick={()=>store(tools.filter(k=>k!==v))}>{t('models.library.remove')}</button>
        </details>)}
      </details>
      {nodes.some(n=>n.kind==='team')&&roleOptions.length>1&&<details>
        <summary>{t('models.workspace.roleModels')}</summary>
        <p>{t('work.flow.roles')}</p>
        {(['outline','writer','reviewer','editedAnswer'] as const).map(role=><label key={role}>
          {t(`models.workspace.${role}`)}
          <select value={roles[role]||''} onChange={e=>assign({...roles,[role]:e.target.value})}>
            <option value="">{t('models.workspace.teamActive')}</option>
            {roleOptions.map(m=><option key={m.id} value={m.id}>{m.name} · {m.variant}</option>)}
          </select>
        </label>)}
      </details>}
      <FlowMap nodes={nodes} set={change}/>
      {nodes.map((n,i)=>{
        const patch=(changes:Partial<FlowNode>)=>change(nodes.map(v=>v===n?{...v,...changes}:v))
        return <section className="flow-node" key={n.id}>
          <strong>{n.parents.length?n.parents.map(id=>'#'+id).join(' + '):t('models.workspace.source')} → #{n.id}</strong>
          <div className="library-tools">
            {nodes.slice(0,i).map(p=><label key={p.id}><input type="checkbox" checked={n.parents.includes(p.id)}
              onChange={e=>patch({parents:e.target.checked?[...n.parents,p.id]:n.parents.filter(id=>id!==p.id)})}/> #{p.id}</label>)}
          </div>
          <select aria-label={t('models.workspace.step')+' '+n.id} value={n.kind} onChange={e=>patch({kind:e.target.value as FlowNode['kind']})}>
            {(['infer','team','unique','sortLines','mergeText','substitute'] as const).map(k=><option key={k} value={k}>{t(`models.workspace.${k}`)}</option>)}
          </select>
          {n.kind==='team' && <p>{t('models.workspace.teamHint')}</p>}
          {['infer','team','substitute'].includes(n.kind) && <textarea aria-label={'#'+n.id} maxLength={4000} value={n.instruction} onChange={e=>patch({instruction:e.target.value})}/>}
          <div className="library-tools">
            <label>{t('models.workspace.contains')} <input maxLength={200} value={n.condition} onChange={e=>patch({condition:e.target.value})}/></label>
            <label><input type="checkbox" checked={n.invert} onChange={e=>patch({invert:e.target.checked})}/> {t('models.workspace.invert')}</label>
            <label>{t('models.workspace.repeat')} <select value={n.repeat} onChange={e=>patch({repeat:+e.target.value})}>{[1,2,3,4].map(v=><option key={v}>{v}</option>)}</select></label>
            {n.kind==='infer' && <label>{t('models.workspace.retries')} <select value={n.retries} onChange={e=>patch({retries:+e.target.value})}>{[0,1,2].map(v=><option key={v}>{v}</option>)}</select></label>}
            <button disabled={nodes.length===1 || nodes.some(v=>v.parents.includes(n.id))} className="btn btn--ghost btn--sm" onClick={()=>change(nodes.filter(v=>v!==n))}>{t('models.library.remove')}</button>
          </div>
          <label>{t('models.workspace.attachFlow')}
            <select value={n.output||''} onChange={e=>patch({output:e.target.value as FlowNode['output']||undefined})}>
              <option value="">{t('models.workspace.toolNone')}</option>
              {(['speech','draft','video','export'] as const).map(k=><option key={k} value={k}>{t(`models.workspace.tool_${k}`)}</option>)}
            </select>
          </label>
          {reports[n.id]?.map((text,index)=><details key={index}><summary>#{n.id} · {index+1}</summary><pre>{text}</pre></details>)}
          {!!values[n.id]&&n.output&&<button className="btn btn--secondary" disabled={values[n.id]!.length>(n.output==='export'?100000:2000)}
            onClick={()=>propose({action:n.output!,value:values[n.id]!})}>{t('models.workspace.approveFlow')}</button>}
          {cut?.node===n.id&&<><pre>{cut.text}</pre><p className="result-cut">{t('work.cut.note')} {nodes.some(v=>v!==n&&!Object.hasOwn(values,v.id))&&t('work.cut.chain')}</p>
            <button className="btn btn--primary btn--sm" onClick={()=>void perform(signal=>run(signal,cut.state,true))}>{t('work.cut.go')}</button></>}
          {Object.hasOwn(values,n.id) && <pre>{values[n.id] ?? t('models.workspace.skipped')}</pre>}
          {values[n.id] && <button className="btn btn--secondary btn--sm" onClick={()=>onOutput(values[n.id]!)}>{t('models.workspace.takeOutput')}</button>}
        </section>
      })}
      <button className="btn btn--secondary" disabled={nodes.length>=16} onClick={()=>change([...nodes,node(Math.max(...nodes.map(n=>n.id))+1,[nodes.at(-1)!.id])])}>+ {t('models.workspace.step')}</button>
      <label><input type="checkbox" checked={recover} onChange={e=>enable(e.target.checked)}/> {t('models.workspace.rememberFlow')}</label>
      {saved && <details>
        <summary>{t('models.workspace.resumeFlow')} · {Object.keys(saved.values).length} / {saved.nodes.length}</summary>
        <pre>{saved.source}</pre>
        <pre>{saved.nodes.map(n=>'#'+n.id+' '+n.kind+' '+n.instruction).join('\n')}</pre>
        <button className="btn btn--secondary" disabled={!!blocked} onClick={()=>void perform(signal=>run(signal,saved))}>{t('models.workspace.resumeFlow')}</button>
        <button className="btn btn--ghost" onClick={()=>{localStorage.removeItem(recoveryKey);refresh(undefined)}}>{t('models.workspace.forgetFlow')}</button>
      </details>}
      {(blocked||!source.trim())&&<p>{blocked||t('work.flow.needsInput')}</p>}
      <button className="btn btn--primary" disabled={!!blocked||!source.trim()} onClick={()=>void perform(signal=>run(signal))}>{t('models.workspace.runGraph')}</button>
    </fieldset>
  </details>
}
