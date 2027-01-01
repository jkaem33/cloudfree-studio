import type {Model} from '../api/models'
import { FileField } from './FileField'
import { FlowNodes, FlowWords } from './FlowNodes'
import { readStep } from './StepList'
import { Markdown } from './Markdown'
import { Go, More } from './ToolPane'
import { ResultActions, ResultText } from './ResultActions'
import { useToast } from './ui'
import type { Form } from '../lib/results'
import { useUndoable } from '../lib/undoable'
import { FlowDraft } from './FlowDraft'
import {earlierGraph,FLOWS_MAX,formsOf,keepGraph,keepValues,keptValues,lostStep,restoreFlow,recoveryKey,savedFlows,setEarlierGraph,storeFlows,unchanged,type Roles,type SavedFlow,type Snapshot} from '../lib/flow'
import {CutOff,runStep} from '../lib/step'
import {useDraft} from '../lib/drafts'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useT } from '../i18n'
import { executeFlow, inRow, validFlow, type FlowNode } from '../lib/flow'
import { downloadText } from '../lib/chatExport'

/** The same object when nothing falls away: moving a step must not save every result again. */
const only=<T,>(values:Record<number,T>,ids:Set<number>):Record<number,T>=>
  Object.keys(values).every(id=>ids.has(+id))?values:Object.fromEntries(Object.entries(values).filter(([id])=>ids.has(+id)))

/** What a step came to. The bar leads to the last one. */
const Result=({text,form}:{text:string;form?:Form})=><div className="flow-result result-card__text md" data-result tabIndex={-1}><ResultText text={text} form={form}/></div>

/** What one place for a workflow without a name held until 4.0.1. It stays in the list until it has a name or is removed. */
function earlier(flows:SavedFlow[]):FlowNode[]|undefined{
  try{
    const text=earlierGraph(),nodes:unknown=JSON.parse(text||'null')
    if(validFlow(nodes)&&!flows.some(v=>JSON.stringify(v.nodes)===text))return nodes
  }catch{ /* damaged: there is nothing to show */ }
}

/** A saved workflow: what it does, in words, before it takes the place of the one on screen. */
function Saved({name,nodes,open,drop}:{name:string;nodes:FlowNode[];open:()=>void;drop:()=>void}){
  const t=useT()
  return <details>
    <summary>{name}</summary>
    <FlowWords nodes={nodes}/>
    <div className="library-tools">
      <button type="button" className="btn btn--secondary btn--sm" onClick={open}>{t('work.flow.openSaved')}</button>
      <button type="button" className="btn btn--ghost btn--sm" onClick={drop}>{t('models.library.remove')}</button>
    </div>
  </details>
}

type Props = {models:Model[]
  /** What the settings picked for this tool; without it the chosen chat model works. */
  model?:string
  propose:(plan:{action:NonNullable<FlowNode['output']>;value:string})=>void; nodes:FlowNode[]; set:(nodes:FlowNode[])=>void; source:string; steps:string[]; profile:string; busy:boolean; onOutput:(text:string)=>void
  /** The input with passages from the shared folders, when the person allowed it. */
  material:()=>Promise<string>
  progress:(text:string)=>void
  /** Why workflows may not run, null: they may. */
  blocked:ReactNode
  /** 'own': the tool shows the result itself, the bar leads there. */
  perform:(task:(signal:AbortSignal)=>Promise<void>,result?:'own')=>Promise<void>
  fail:(error:unknown)=>void}
export function FlowEditor({models,model,propose,nodes,set,source,steps,profile,busy,onOutput,perform,fail,material,progress,blocked}:Props) {
  const t = useT()
  const undoable=useUndoable()
  const toast=useToast()
  const [flows,listFlows]=useState(savedFlows)
  const [name,setName]=useDraft('work.tool')
  const old=earlier(flows)
  const [roles,assign]=useState<Roles>({})
  const roleOptions=models.filter(m=>!m.retired&&m.compatibility?.level!=='incompatible'&&m.compatibility?.check!=='failed'&&
    (!m.license.requires_acceptance||m.license.accepted))
  /** Not with `perform`: "Undo" in a notice works while a workflow runs, and the run must stay the one that can be stopped. */
  function write(change:()=>void){
    try{change()}catch(e){fail(e);return false}
    listFlows(savedFlows())
    return true
  }
  /** One entry changes; the others stay as they are stored now, another window may have added some. */
  const store=(entry:SavedFlow|undefined,gone=entry?.name)=>write(()=>{
    const list=savedFlows(),at=list.findIndex(v=>v.name===gone),next=list.filter(v=>v.name!==gone)
    if(entry)next.splice(at<0?next.length:at,0,entry)
    storeFlows(next)
  })
  function saveFlow(){
    const entry={name:name.trim(),nodes},before=savedFlows().find(v=>v.name===entry.name)
    if(!store(entry))return
    if(before&&JSON.stringify(before.nodes)!==JSON.stringify(nodes))undoable('replaced',entry.name,()=>store(before))
    else toast(t('work.flow.kept',{name:entry.name}))
  }
  const [values,update] = useState(()=>keptValues(nodes))
  const current=useRef(nodes)
  useEffect(()=>{current.current=nodes},[nodes])
  // the steps they belong to are saved with them: that is enough when only the steps change
  useEffect(()=>keepValues(current.current,values),[values])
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
    const state:Snapshot=!snapshot?{nodes,source:await material(),profile,values:{},roles,...(model&&{model})}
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
        const own=role&&state.roles?.[role]
        if(own&&!models.some(m=>m.id===own))throw Error(t('work.flow.roleGone',{role:t(`models.workspace.${role}`)}))
        // a saved run can be older than what is installed now
        const picked=own||(models.some(m=>m.id===state.model)?state.model:undefined)
        const key=JSON.stringify([instruction,text,picked])
        const before=answers.current.get(key)
        if(goOn&&before?.whole)return before.text
        progress([role&&t(`models.workspace.${role}`),instruction.slice(0,80)].filter(Boolean).join(' · '))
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
  const row=inRow(steps.map(readStep))
  const empty=nodes.find(n=>['infer','team'].includes(n.kind)&&!n.instruction.trim())
  const lost=lostStep(nodes),forms=formsOf(nodes,values)
  const full=flows.length>=FLOWS_MAX&&!flows.some(v=>v.name===name.trim())
  const roleChoice=nodes.some(n=>n.kind==='team')&&roleOptions.length>1
  return <div className="flow-editor">
    <fieldset disabled={busy} className="tool-form">
      <FlowDraft blocked={blocked} perform={perform} progress={progress} onDraft={replace}/>
      {replaced&&<p role="status">{t('work.flow.replaced')} <button type="button" className="btn btn--ghost btn--sm"
        onClick={()=>{set(replaced.nodes);assign(replaced.roles);remember(undefined);update({});show({});stopAt(undefined)}}>{t('work.flow.undo')}</button></p>}
      <div className="tool-row"><h4>{t('work.flow.steps')}</h4>
        <button type="button" className="btn btn--ghost btn--sm" disabled={!row.length || row.length>16}
          onClick={() => replace(row)}>
          {t('models.workspace.fromSteps')}</button></div>
      {row.length>16&&<p className="tool-note">{t('work.flow.fromFull',{tool:t('work.tool.steps.name'),max:16})}</p>}
      <FlowNodes nodes={nodes} set={change}>{n=><>
        {reports[n.id]?.map((text,index)=>{
          // "Stage · what it wrote"
          const at=text.indexOf(' · ')
          return <details className="flow-report" key={index}><summary>{text.slice(0,at)}</summary><div className="result-card__text md"><Markdown text={text.slice(at+3)}/></div></details>
        })}
        {!!values[n.id]&&n.output&&<button type="button" className="btn btn--secondary btn--sm" disabled={values[n.id]!.length>(n.output==='export'?100000:2000)}
          onClick={()=>propose({action:n.output!,value:values[n.id]!})}>{t('models.workspace.approveFlow')}</button>}
        {cut?.node===n.id&&<><Result text={cut.text}/><p className="result-cut">{t('work.cut.note')} {nodes.some(v=>v!==n&&!Object.hasOwn(values,v.id))&&t('work.cut.chain')}</p>
          <button type="button" className="btn btn--primary btn--sm" onClick={()=>void perform(signal=>run(signal,cut.state,true),'own')}>{t('work.cut.go')}</button></>}
        {Object.hasOwn(values,n.id) && (values[n.id]==null ? <p className="tool-note">{t('models.workspace.skipped')}</p> : values[n.id] && <Result text={values[n.id]!} form={forms.get(n.id)}/>)}
        {values[n.id] && <ResultActions text={values[n.id]!} title={t('work.result.one')} form={forms.get(n.id)} busy={busy} use={onOutput}/>}
      </>}</FlowNodes>
      <Go label={t('models.workspace.runGraph')} disabled={busy} why={blocked||!source.trim()&&t('work.flow.needsInput')||empty&&t('work.flow.needsStep',{n:empty.id})||lost&&t('work.flow.noStep',lost)} onClick={()=>void perform(signal=>run(signal),'own')}>
        {Object.keys(values).length>0&&<button type="button" className="btn btn--ghost btn--sm" onClick={()=>{
          const before=values
          update({});show({});stopAt(undefined)
          undoable('gone',t('models.workspace.output'),()=>update(now=>Object.keys(now).length?now:only(before,unchanged(nodes,current.current))))
        }}>{t('work.batch.clear')}</button>}
      </Go>
      {saved && <details className="tool-more">
        <summary><span>{t('models.workspace.resumeFlow')} · {Object.keys(saved.values).length} / {saved.nodes.length}</span></summary>
        <div className="tool-more__body">
          <pre>{saved.source}</pre>
          <FlowWords nodes={saved.nodes}/>
          <div className="library-tools">
            <button type="button" className="btn btn--secondary btn--sm" disabled={!!blocked} onClick={()=>void perform(signal=>run(signal,saved),'own')}>{t('models.workspace.resumeFlow')}</button>
            <button type="button" className="btn btn--ghost btn--sm" onClick={()=>{localStorage.removeItem(recoveryKey);refresh(undefined)}}>{t('models.workspace.forgetFlow')}</button>
          </div>
        </div>
      </details>}
      <More title="work.flow.keep" state={flows.length||old?t('work.steps.saved',{count:flows.length+(old?1:0)}):undefined}>
        {flows.map(v=><Saved key={v.name} name={v.name} nodes={v.nodes} open={()=>{replace(v.nodes);setName(v.name)}} drop={()=>{
          if(store(undefined,v.name))undoable('gone',v.name,()=>store(v))
        }}/>)}
        {old&&<Saved name={t('work.flow.earlier')} nodes={old} open={()=>replace(old)} drop={()=>{
          const text=earlierGraph()
          const put=(value:string|null)=>write(()=>{setEarlierGraph(value);keepGraph(current.current)})
          if(put(null))undoable('gone',t('work.flow.earlier'),()=>put(text))
        }}/>}
        <div className="tool-row">
          <input type="text" value={name} placeholder={t('models.workspace.name')} aria-label={t('models.workspace.name')} maxLength={60} onChange={e=>setName(e.target.value)}/>
          <button type="button" className="btn btn--secondary btn--sm" disabled={!name.trim()||full} onClick={saveFlow}>{t('models.workspace.save')}</button>
        </div>
        {full&&<p>{t('work.flow.full',{max:FLOWS_MAX})}</p>}
        <div className="library-tools">
          <button type="button" className="btn btn--ghost btn--sm" onClick={() => downloadText('Studio-flow.json',JSON.stringify(nodes,null,2),'application/json')}>{t('work.flow.save')}</button>
          <FileField label={t('work.flow.open')} accept=".json" onFiles={([file])=>void perform(async ()=>{
            let data:unknown
            try{data=JSON.parse(await file.text())}catch{throw Error(t('work.error.json'))}
            if(file.size>500000||!validFlow(data)) throw Error(t('work.flow.notFlow'))
            replace(data)
          })}/>
        </div>
        <label><input type="checkbox" checked={recover} onChange={e=>enable(e.target.checked)}/> {t('models.workspace.rememberFlow')}</label>
      </More>
      {roleChoice&&<More title="models.workspace.roleModels">
        <p>{t('work.flow.roles')}</p>
        <div className="form-row">
          {(['outline','writer','reviewer','editedAnswer'] as const).map(role=><label key={role}>
            {t(`models.workspace.${role}`)}
            <select value={roles[role]||''} onChange={e=>assign({...roles,[role]:e.target.value})}>
              <option value="">{t('models.workspace.teamActive')}</option>
              {roleOptions.map(m=><option key={m.id} value={m.id}>{m.name} · {m.variant}</option>)}
            </select>
          </label>)}
        </div>
      </More>}
    </fieldset>
  </div>
}
