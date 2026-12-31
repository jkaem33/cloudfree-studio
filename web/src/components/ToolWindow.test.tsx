// @vitest-environment jsdom
import { act, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import { useHistory, useUndoAnywhere } from '../lib/history'
import { ToolWindow } from './ToolWindow'

function Counter() {
  const [count, set] = useState(0)
  return <button className="counter" onClick={()=>set(x=>x+1)}>{count}</button>
}

it('moves the same controls back before the popup document is discarded', () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
  vi.stubGlobal('localStorage',{getItem:()=>JSON.stringify({x:50,y:70,width:480,height:320}),setItem:vi.fn()})
  const dialog = document.createElement('dialog')
  document.body.append(dialog)
  const root = createRoot(dialog)
  const popup = Object.assign(new EventTarget(), {
    closed:false, document:document.implementation.createHTMLDocument(), close:vi.fn(),
  })
  const open = vi.spyOn(window, 'open').mockReturnValueOnce(null).mockReturnValue(popup as unknown as Window)
  try {
    act(()=>root.render(<ToolWindow open id="example" title="Test"><Counter/></ToolWindow>))
    const button=dialog.querySelector<HTMLButtonElement>('.counter')!
    const separate=()=>dialog.querySelectorAll<HTMLButtonElement>('.tool-strip button')[1].click()
    act(()=>button.click())
    act(separate)
    expect(dialog.querySelector('[role=alert]')?.textContent).toContain('The window could not be opened.')
    act(separate)
    expect(popup.document.querySelector('.counter')).toBe(button)
    act(()=>button.click())
    act(()=>{
      popup.dispatchEvent(new Event('pagehide'))
      expect(button.ownerDocument).toBe(document)
      popup.closed=true
    })
    act(()=>button.click())
    expect(dialog.querySelector('.counter')?.textContent).toBe('3')
    act(()=>dialog.querySelector<HTMLButtonElement>('.tool-strip button')!.click())
    const handle=dialog.querySelector<HTMLButtonElement>('.tool-handle')!
    const panel=dialog.querySelector<HTMLElement>('.tool-float')!
    const before=parseFloat(panel.style.width)
    expect(before).toBe(480)
    act(()=>{handle.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowLeft',shiftKey:true,bubbles:true}))})
    expect(parseFloat(panel.style.width)).toBe(before-12)
    act(()=>{window.dispatchEvent(new Event('studio:dockAll'))})
    expect(dialog.querySelector('.tool-float')).toBeNull()
    expect(dialog.querySelector('.counter')).toBe(button)
  } finally {
    act(()=>root.unmount())
    dialog.remove()
    open.mockRestore()
    vi.unstubAllGlobals()
  }
})

it('opens its area when it is docked into a hidden one, and keeps the focus otherwise', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
  vi.stubGlobal('localStorage',{getItem:()=>null,setItem:vi.fn()})
  const dialog = document.createElement('dialog')
  const area = document.createElement('div')
  dialog.open = true // nothing in a closed dialog takes the focus
  dialog.append(area)
  document.body.append(dialog)
  const root = createRoot(area)
  const reveal = vi.fn()
  const strip = (at:number) => act(async()=>{
    dialog.querySelectorAll<HTMLButtonElement>('.tool-strip button')[at].click()
    await new Promise(ok=>setTimeout(ok,30))
  })
  try {
    act(()=>root.render(<ToolWindow open id="hidden" title="Test" reveal={reveal}><Counter/></ToolWindow>))
    await strip(0)
    area.hidden=true
    await strip(1)
    expect(reveal).toHaveBeenCalledOnce()
    area.hidden=false
    await strip(0)
    await strip(1)
    expect(reveal).toHaveBeenCalledOnce()
    expect(dialog.querySelector('.tool-strip')!.contains(document.activeElement)).toBe(true)
  } finally {
    act(()=>root.unmount())
    dialog.remove()
    vi.unstubAllGlobals()
  }
})

it('shows the state, the error and Stop in a window of its own, and Escape puts it back', () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
  vi.stubGlobal('localStorage',{getItem:()=>null,setItem:vi.fn()})
  const dialog = document.createElement('dialog')
  document.body.append(dialog)
  const root = createRoot(dialog)
  const popup = Object.assign(new EventTarget(), {closed:false, document:document.implementation.createHTMLDocument(), close:vi.fn()})
  const open = vi.spyOn(window, 'open').mockReturnValue(popup as unknown as Window)
  const stop = vi.fn()
  try {
    act(()=>root.render(<ToolWindow open id="run" title="Test" run={{busy:true,text:'Step 1',error:'It failed',stop}}><Counter/></ToolWindow>))
    expect(dialog.querySelector('[role=status]')).toBeNull()
    act(()=>dialog.querySelectorAll<HTMLButtonElement>('.tool-strip button')[1].click())
    expect(popup.document.querySelector('[role=status]')?.textContent).toBe('Step 1')
    expect(popup.document.querySelector('[role=alert]')?.textContent).toBe('It failed')
    act(()=>popup.document.querySelector<HTMLButtonElement>('.tool-run button')!.click())
    expect(stop).toHaveBeenCalledOnce()
    act(()=>{popup.document.querySelector('.counter')!.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true,cancelable:true}))})
    expect(dialog.querySelector('.counter')).toBeTruthy()
  } finally {
    act(()=>root.unmount())
    dialog.remove()
    open.mockRestore()
    vi.unstubAllGlobals()
  }
})

function Editor({ closed }: { closed: () => void }) {
  const box = useRef<HTMLElement>(null)
  const { now, change, undo, redo } = useHistory(0)
  useUndoAnywhere(box, true, undo, redo)
  return <section ref={box}><button className="step" onClick={()=>change(n=>n+1)}>{now}</button><dialog className="inner" onClose={event=>{event.stopPropagation();closed()}}/></section>
}
it('closes an open editor when its tool changes windows, and Cmd+Z works where the tool is', () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
  vi.stubGlobal('localStorage',{getItem:()=>null,setItem:vi.fn()})
  vi.spyOn(Element.prototype,'getClientRects').mockReturnValue([{}] as unknown as DOMRectList)
  // Without its event, as Chromium does when the window closes at the same time
  HTMLDialogElement.prototype.close=function(){this.open=false}
  const dialog = document.createElement('dialog')
  document.body.append(dialog)
  dialog.open=true
  const root = createRoot(dialog)
  const popup = Object.assign(new EventTarget(), {closed:false, document:document.implementation.createHTMLDocument(), close:vi.fn()})
  vi.spyOn(window, 'open').mockReturnValue(popup as unknown as Window)
  const closed=vi.fn()
  const undo=(page:Document)=>act(()=>{page.body.dispatchEvent(new KeyboardEvent('keydown',{key:'z',metaKey:true,bubbles:true,cancelable:true}))})
  try {
    act(()=>root.render(<ToolWindow open id="editor" title="Test"><Editor closed={closed}/></ToolWindow>))
    const step=dialog.querySelector<HTMLButtonElement>('.step')!, inner=dialog.querySelector<HTMLDialogElement>('.inner')!
    act(()=>step.click());act(()=>step.click())
    act(()=>dialog.querySelectorAll<HTMLButtonElement>('.tool-strip button')[1].click())
    expect(inner.ownerDocument).toBe(popup.document)
    undo(popup.document)
    expect(step.textContent).toBe('1')
    undo(document)
    expect(step.textContent).toBe('1')
    // The way back over "Reset windows"
    inner.open=true
    act(()=>{window.dispatchEvent(new Event('studio:dockAll'))})
    expect([inner.ownerDocument===document,inner.open,closed.mock.calls.length]).toEqual([true,false,1])
    undo(document)
    expect(step.textContent).toBe('0')
    // The way back over the close button of the window
    act(()=>dialog.querySelectorAll<HTMLButtonElement>('.tool-strip button')[1].click())
    inner.open=true
    act(()=>{popup.dispatchEvent(new Event('pagehide'));popup.closed=true})
    expect([inner.ownerDocument===document,inner.open,closed.mock.calls.length]).toEqual([true,false,2])
  } finally {
    act(()=>root.unmount())
    dialog.remove()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  }
})

it('offers a window of its own only where the app opens one, and names the limit on the Mac', () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
  vi.stubGlobal('localStorage',{getItem:()=>null,setItem:vi.fn()})
  const dialog = document.createElement('dialog')
  document.body.append(dialog)
  const open = vi.spyOn(window, 'open').mockReturnValue(null)
  const agent = vi.spyOn(navigator, 'userAgent', 'get')
  const show = () => {
    const root = createRoot(dialog)
    act(()=>root.render(<ToolWindow open id="example" title="Test"><Counter/></ToolWindow>))
    return root
  }
  const own = () => dialog.querySelector<HTMLButtonElement>('[aria-label^="Open in separate window"]')
  let root = createRoot(document.createElement('div'))
  try {
    window.__cloudfreeApp = 'desktop'
    root = show()
    expect(own()).toBeNull()
    expect(dialog.querySelector('[aria-label^="Detach tool"]')).toBeTruthy()
    act(()=>root.unmount())
    delete window.__cloudfreeApp
    agent.mockReturnValue('Mozilla/5.0 (Macintosh) AppleWebKit/605.1.15 CloudfreeApp/1.0')
    root = show()
    act(()=>own()!.click())
    expect(dialog.querySelector('[role=alert]')?.textContent).toContain('four separate windows at most. Close one of them, then click again.')
  } finally {
    delete window.__cloudfreeApp
    act(()=>root.unmount())
    dialog.remove()
    open.mockRestore()
    agent.mockRestore()
    vi.unstubAllGlobals()
  }
})

it('keeps its own window when the workspace closes, and leads back to what still runs there', () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
  vi.stubGlobal('localStorage',{getItem:()=>null,setItem:vi.fn()})
  const dialog = document.createElement('dialog')
  document.body.append(dialog)
  const root = createRoot(dialog)
  const popup = Object.assign(new EventTarget(), {closed:false, document:document.implementation.createHTMLDocument(), close:vi.fn()})
  const window_ = vi.spyOn(window, 'open').mockReturnValue(popup as unknown as Window)
  const reveal = vi.fn(), places:string[] = []
  const show = (open:boolean,busy=false) => act(()=>root.render(<ToolWindow open={open} id="stay" title="Test" reveal={reveal} onPlace={at=>places.push(at)}
    run={{busy,text:'',error:'',stop:()=>{}}}><Counter/></ToolWindow>))
  const strip = (at:number) => act(()=>dialog.querySelectorAll<HTMLButtonElement>('.tool-strip button')[at].click())
  const shut = () => act(()=>{popup.dispatchEvent(new Event('pagehide'))})
  try {
    show(true)
    strip(0)
    // a panel lies over the workspace and goes with it
    show(false)
    expect(dialog.querySelector('.tool-float')).toBeNull()
    show(true)
    strip(1)
    show(false)
    expect(popup.document.querySelector('.counter')).toBeTruthy()
    shut()
    expect(dialog.querySelector('.counter')).toBeTruthy()
    expect(reveal).not.toHaveBeenCalled()
    show(true)
    strip(1)
    show(false,true)
    shut()
    expect(reveal).toHaveBeenCalledOnce()
    expect(places).toEqual(['page','float','page','window','page','window','page'])
  } finally {
    act(()=>root.unmount())
    dialog.remove()
    window_.mockRestore()
    vi.unstubAllGlobals()
  }
})
