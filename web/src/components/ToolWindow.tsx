import {useCallback,useEffect,useEffectEvent,useLayoutEffect,useRef,useState,type ReactNode} from 'react'
import {createPortal} from 'react-dom'
import {AppWindow, GripHorizontal, PanelsTopLeft, PictureInPicture2} from 'lucide-react'
import {useT} from '../i18n'
import {EditorDocument} from '../lib/history'
import {shellApp} from '../lib/shellApp'
import './creative.css'

type Bounds={x:number;y:number;width:number;height:number}
function clamp(box:Bounds):Bounds{
  const w=Math.min(innerWidth-16,Math.max(300,box.width))
  const h=Math.min(innerHeight-16,Math.max(220,box.height))
  return {x:Math.min(innerWidth-w-8,Math.max(8,box.x)),y:Math.min(innerHeight-h-8,Math.max(8,box.y)),width:w,height:h}
}
function start(id:string):Bounds{
  try {
    const saved=JSON.parse(localStorage.getItem('studio.tool.'+id)||'null')
    if(saved && [saved.x,saved.y,saved.width,saved.height].every(Number.isFinite))return clamp(saved)
  }catch{ /* Ignore incomplete layouts. */ }
  return clamp({x:innerWidth*.35,y:innerHeight*.15,width:560,height:540})
}

/** In the workspace, over it as a panel, or in a browser window of its own. */
export type Where='page'|'float'|'window'
type Props={children:ReactNode;title:string;
  /** How to begin, under the title while the tool stands in its place. */
  hint?:string
  id:string;/** The workspace is open. A window of its own stays when it closes. */ open:boolean;onPlace?:(where:Where)=>void
  /** Opens the workspace at the tool: docked into a hidden area it would vanish. */
  reveal?:()=>void
  /** What runs in the workspace. A tool in its own window shows it as well: the main window can be hidden behind it. */
  run?:{busy:boolean;text:string;error:string;stop:()=>void}}
let topLayer=12
/** A window that is moved keeps its `open` but is no longer above the page: it would lie in the middle of the tool. */
function place(host:HTMLElement,target:HTMLElement){
  target.append(host)
  for(const inner of host.querySelectorAll<HTMLDialogElement>('dialog[open]')){
    inner.close()
    // Chromium can lose this event together with the window the tool comes from
    inner.dispatchEvent(new Event('close'))
  }
}
export function ToolWindow({children,title,hint,id,open,onPlace,reveal,run}:Props){
  const t=useT()
  const app=shellApp()  // the one for Windows and Linux opens no further windows
  const [host]=useState(()=>document.createElement('div'))
  const slot=useRef<HTMLDivElement>(null)
  const [popup,attach]=useState<Window>()
  const [floating,float]=useState(false)
  const [blocked,warn]=useState(false)
  const [box,set]=useState(()=>start(id))
  const drag=useRef<{x:number;y:number;size:boolean;before:Bounds}|null>(null)
  const detached=!!popup||floating
  const docked=useRef(false)
  const lift=useCallback(()=>{host.style.zIndex=String(++topLayer)},[host])
  const dock=()=>{
    float(false);attach(undefined);warn(false)
    if(!open||slot.current?.closest('[hidden]'))reveal?.()
    else docked.current=true
  }
  function separate(){
    const child=window.open('about:blank','_blank','popup,width='+Math.round(box.width)+',height='+Math.round(box.height))
    if(!child){warn(true);return}
    const doc=child.document
    doc.title=title+' · Cloudfree Studio'
    for(const style of document.head.querySelectorAll('link[rel=stylesheet],style'))doc.head.append(style.cloneNode(true))
    doc.body.className='workspace studio-tool-page'
    warn(false)
    float(false)
    attach(child)
  }
  useLayoutEffect(()=>{
    const target=slot.current!
    if(popup?.closed){attach(undefined);return}
    const dialog=target.closest('dialog')!
    host.className=popup?'tool-frame tool-browser':floating?'tool-frame tool-float':'tool-frame'
    const destination=popup?.document.body || (floating?dialog:target)
    place(host,destination)
    // the browser drops the focus of what moves, also on the way back
    if(detached||docked.current)host.querySelector('button')?.focus()
    if(detached)lift()
    docked.current=false
    return ()=>{host.remove()}
  // The host stays mounted while its document changes so controls retain edits.
  },[host,popup,floating,detached,lift])
  const placed=useEffectEvent(()=>onPlace?.(popup?'window':floating?'float':'page'))
  useLayoutEffect(()=>{placed()},[popup,floating])
  // Closed by the person while something runs: it goes on where it can be seen and stopped
  const closed=useEffectEvent(()=>{if(!open&&run?.busy)reveal?.()})
  useLayoutEffect(()=>{
    if(!floating){host.removeAttribute('style');return}
    const {x,y,width,height}=box
    Object.assign(host.style,{left:x+'px',top:y+'px',width:width+'px',height:height+'px'})
    const timer=setTimeout(()=>{try{localStorage.setItem('studio.tool.'+id,JSON.stringify(box))}catch{return}},180)
    return ()=>clearTimeout(timer)
  },[box,host,id,floating])
  useEffect(()=>{
    if(!popup)return
    const theme=()=>{
      if(popup.closed)return
      const root=popup.document.documentElement
      root.lang=document.documentElement.lang
      root.dataset.theme=document.documentElement.dataset.theme||''
      root.dataset.colors=document.documentElement.dataset.colors||''
      popup.document.title=title+' · Cloudfree Studio'
    }
    theme()
    const observer=new MutationObserver(theme)
    observer.observe(document.documentElement,{attributes:true})
    return ()=>observer.disconnect()
  },[popup,title])
  useEffect(()=>{
    if(!popup)return
    const close=()=>{
      // WebKit removes listeners from nodes still owned by a closing document.
      // Adopt the live subtree back synchronously before React's state update.
      if(slot.current && host.ownerDocument!==document)place(host,slot.current)
      attach(active=>active===popup?undefined:active)
      closed()
    }
    const stop=()=>popup.close()
    const poll=setInterval(()=>{if(popup.closed)close()},350)
    popup.addEventListener('beforeunload',close)
    popup.addEventListener('pagehide',close)
    popup.addEventListener('studio:dock',close)
    window.addEventListener('pagehide',stop)
    return ()=>{
      clearInterval(poll)
      window.removeEventListener('pagehide',stop)
      if(!popup.closed){
        popup.removeEventListener('beforeunload',close)
        popup.removeEventListener('pagehide',close)
        popup.removeEventListener('studio:dock',close)
        popup.close()
      }
    }
  },[popup,host])
  // Escape also works when nothing in the window has the focus
  const escape=useEffectEvent((e:KeyboardEvent)=>{
    if(e.key!=='Escape'||e.defaultPrevented||e.target!==popup?.document.body)return
    e.preventDefault()
    dock()
  })
  useEffect(()=>{
    if(!popup)return
    const doc=popup.document,press=(e:KeyboardEvent)=>escape(e)
    doc.addEventListener('keydown',press)
    return ()=>doc.removeEventListener('keydown',press)
  },[popup])
  // A run disables what started it: the focus goes to Stop and afterwards back, as in the workspace
  const used=useRef<HTMLElement|null>(null)
  const halt=useRef<HTMLButtonElement>(null)
  const busy=!!run?.busy
  useEffect(()=>{
    if(!popup||!busy)return
    const opener=used.current,doc=popup.document
    const nowhere=()=>!doc.activeElement||doc.activeElement===doc.body||doc.activeElement.matches(':disabled')
    const timer=setTimeout(()=>{if(nowhere())halt.current?.focus({preventScroll:true})},300)
    return ()=>{
      clearTimeout(timer)
      setTimeout(()=>{
        if(popup.closed||!nowhere())return
        if(opener?.isConnected)opener.focus({preventScroll:true})
        if(nowhere())host.querySelector('button')?.focus()
      },0)
    }
  },[busy,popup,host])
  useEffect(()=>{
    const reset=()=>{attach(undefined);float(false)}
    const resize=()=>set(prev=>clamp(prev))
    window.addEventListener('studio:dockAll',reset)
    window.addEventListener('resize',resize)
    return ()=>{window.removeEventListener('studio:dockAll',reset);window.removeEventListener('resize',resize)}
  },[])
  useEffect(()=>{if(!open)float(false)},[open])
  const label=t('models.workspace.dockTool')+' · '+title
  const move=t('models.workspace.moveTool')
  const controls=(size:boolean)=>({
    onPointerDown:(e:React.PointerEvent)=>{
      if(!floating||!e.isPrimary)return
      e.currentTarget.setPointerCapture(e.pointerId)
      drag.current={x:e.clientX,y:e.clientY,before:box,size}
    },
    onPointerMove:(e:React.PointerEvent)=>{
      const d=drag.current
      if(!d||!e.currentTarget.hasPointerCapture(e.pointerId))return
      const dx=e.clientX-d.x,dy=e.clientY-d.y,p=d.before
      set(clamp(d.size?{...p,width:p.width+dx,height:p.height+dy}:{...p,x:p.x+dx,y:p.y+dy}))
    },
    onKeyDown:(e:React.KeyboardEvent)=>{
      if(!floating||!e.key.startsWith('Arrow'))return
      e.preventDefault()
      const a=e.key==='ArrowRight'?12:e.key==='ArrowLeft'?-12:0
      const b=e.key==='ArrowDown'?12:e.key==='ArrowUp'?-12:0
      set(clamp(size||e.shiftKey?{...box,width:box.width+a,height:box.height+b}:{...box,x:box.x+a,y:box.y+b}))
    }
  })
  return <>
    {detached&&<button className="btn btn--ghost btn--sm" onClick={dock}>{label}</button>}
    <div ref={slot}/>
    {createPortal(<div className="tool-content" onKeyDown={e=>{
      // Escape puts a tool window back; inside the workspace it would close everything
      if(popup&&e.key==='Escape'&&!e.defaultPrevented&&e.currentTarget.contains(e.target as Node)&&!(e.target as Element).closest('dialog')){e.preventDefault();e.stopPropagation();dock()}
    }} onPointerDownCapture={floating?lift:undefined} onFocusCapture={e=>{
      if(floating)lift()
      const at=e.target as HTMLElement
      if(at!==halt.current)used.current=at
    }}>
      <div className="tool-strip">
        {floating?<button type="button" className="tool-handle" {...controls(false)} title={move} aria-label={title+' · '+move}><GripHorizontal size={16}/>{title}</button>:hint||popup?<h3>{title}</h3>:<span className="tool-strip__name" />}
        {detached?<button type="button" className="icon-btn" onClick={dock} aria-label={label} title={label}><PanelsTopLeft size={17}/></button>:
          <button type="button" className="icon-btn" onClick={()=>float(true)} aria-label={t('models.workspace.floatTool')+' · '+title} title={t('models.workspace.floatTool')}><PictureInPicture2 size={17}/></button>}
        {!popup&&app!=='desktop'&&<button type="button" className="icon-btn" onClick={separate} aria-label={t('models.workspace.externalTool')+' · '+title} title={t('models.workspace.externalTool')}><AppWindow size={17}/></button>}
      </div>
      {hint&&!detached&&<p className="tool-hint">{hint}</p>}
      {popup&&run&&<div className="tool-run">
        <p role="status" className={run.busy?'is-working':undefined}>{run.text||(run.busy?t('creative.tool.running'):'')}</p>
        {run.busy&&<button ref={halt} type="button" className="btn btn--secondary btn--sm" onClick={run.stop}>{t('models.workspace.cancel')}</button>}
        {run.error&&<p role="alert">{run.error}</p>}
      </div>}
      {blocked&&<p role="alert">{t(app==='mac'?'models.workspace.windowLimit':'models.workspace.windowRefused')}</p>}
      <div className="tool-body"><EditorDocument value={popup?.document??null}>{children}</EditorDocument></div>
      {floating&&<button type="button" className="tool-resize" {...controls(true)} aria-label={title+' · '+t('creative.tool.resize')} title={t('creative.tool.resize')}>◢</button>}
    </div>,host)}
  </>
}
