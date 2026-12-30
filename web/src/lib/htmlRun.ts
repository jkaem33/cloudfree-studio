/**
 * An HTML page the model wrote, made ready to run with its scripts in a sealed frame (`HtmlRun.tsx`).
 *
 * The seal is the frame, not this file: `sandbox` without an origin of its own, and the policy that the server sends
 * with the empty page (`server/src/studio_server/html_run.py`). A page in `srcdoc` would take over the policy of
 * Studio, which allows no script inside a page. What happens here makes pages work without a network and storage,
 * tells Studio what goes wrong inside, and closes the ways a policy does not cover (hints to connect, WebRTC).
 * A new Chromium closes those itself (`Connection-Allowlist` of the server), for the others it is what `start` does:
 * it takes WebRTC away. Every document inside the page would have it again, so there is none: no element for one, no
 * HTML with one, and whatever gets in all the same is gone before anything in it runs.
 */
import { guardLoops } from './loopGuard'

/** `allow-forms`: without it a page does not even hear that the button of a form was pressed. Nothing is ever sent (form-action 'none'). */
export const RUN_SANDBOX = 'allow-scripts allow-forms'
export const RUN_PAGE = '/api/preview/page'
const POLICY = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data: blob:; media-src data: blob:; form-action 'none'; base-uri 'none'; require-trusted-types-for 'script'; trusted-types default"
/** Elements that load, refer or open a frame by themselves. They become unknown ones, as in the still preview. */
const SEALED = /<(\/?)(?=(?:[\w.-]+:)?(?:link|meta|base|i?frame|frameset|object|embed|portal|fencedframe)(?![a-z0-9-]))/gi

/** What a running page tells Studio. */
export interface RunMessage { preview: 'ready' | 'error' | 'alert' | 'link' | 'loop'; text?: string }
export function readMessage(data: unknown): RunMessage | null {
  const message = data as RunMessage | null
  if (typeof message !== 'object' || !message || !['ready', 'error', 'alert', 'link', 'loop'].includes(message.preview)) return null
  return { preview: message.preview, text: typeof message.text === 'string' ? message.text.slice(0, 500) : '' }
}

const start = String.raw`(function(){
var tell=function(kind,text){parent.postMessage({preview:kind,text:String(text===undefined?'':text).slice(0,500)},'*')}
var fix=function(name,value,on){try{Object.defineProperty(on||window,name,{value:value,writable:false,configurable:false})}catch(e){}}
var store=function(){var s=Object.create({getItem:function(k){return Object.prototype.hasOwnProperty.call(this,k)?String(this[k]):null},
setItem:function(k,v){this[k]=String(v)},removeItem:function(k){delete this[k]},clear:function(){for(var k of Object.keys(this))delete this[k]},
key:function(n){return Object.keys(this)[n]||null}});Object.defineProperty(s,'length',{get:function(){return Object.keys(this).length},enumerable:false});return s}
fix('localStorage',store());fix('sessionStorage',store())
;['RTCPeerConnection','webkitRTCPeerConnection','RTCDataChannel','WebTransport'].forEach(function(name){fix(name,undefined)})
// no document inside: the page may change every function it can reach, so what is needed later is kept here
var call=Reflect.apply,replace=''.replace,cut=''.slice,exec=Object.freeze(RegExp.prototype).exec,Eye=MutationObserver,see=Eye.prototype.observe
var drop=Element.prototype.remove,inDocument=Document.prototype.querySelectorAll,inRoot=DocumentFragment.prototype.querySelectorAll
var clean=function(html){return call(replace,''+html,[${SEALED},'<$1x-'])}
var watch=function(root){var find=root===document?inDocument:inRoot
call(see,new Eye(function(){for(var i=0,all=call(find,root,['iframe,frame,object,embed,portal,fencedframe']);all[i];i++)call(drop,all[i],[])}),
[root,{__proto__:null,childList:true,subtree:true}]);return root}
watch(document)
// "javascript:" may run, but its value must not become a new document
try{trustedTypes.createPolicy('default',{createHTML:clean,createScriptURL:function(url){return url},
createScript:function(code,type,sink){return /location/i.test(sink)?code+'\n;void 0':code}})}catch(e){}
;['createElement','createElementNS'].forEach(function(name,at){var make=Document.prototype[name]
fix(name,function(a,b,c){var tag=call(cut,clean('<'+(at?b:a)),[1]);return call(make,this,at?[a,tag,c]:[tag,b])},Document.prototype)})
var attach=Element.prototype.attachShadow
fix('attachShadow',function(o){return watch(call(attach,this,[{__proto__:null,mode:o.mode,delegatesFocus:!!o.delegatesFocus,slotAssignment:o.slotAssignment||'named'}]))},Element.prototype)
// new ways to parse HTML (setHTMLUnsafe and its kind) could make a closed shadow root nobody can watch
;[Element,CharacterData,DocumentType,DocumentFragment,ShadowRoot,Document].forEach(function(kind){[kind,kind.prototype].forEach(function(on){
Object.getOwnPropertyNames(on).forEach(function(name){if(/HTML(?:Unsafe)?$/.test(name)&&!/^(?:inner|outer|get|insertAdjacent)/.test(name))fix(name,undefined,on)})})})
// document.write in pieces: the start of a tag waits for the rest of its name. A template could be a shadow root
var written=function(html){return call(replace,clean(html),[/<(\/?)(?=template)/gi,'<$1x-'])}
var write=Document.prototype.write,held=''
;['write','writeln'].forEach(function(name,line){fix(name,function(){var html=held;for(var i=0;i<arguments.length;i++)html+=arguments[i]
html=written(line?html+'\n':html);var open=call(exec,/<\/?[\w.:-]*$/,[html]);held=open?open[0]:''
call(write,this,[open?call(cut,html,[0,open.index]):html])},Document.prototype)})
window.alert=function(t){tell('alert',t)};window.confirm=function(t){tell('alert',t);return true}
window.prompt=function(t,d){tell('alert',t);return d===undefined?'':String(d)};window.print=function(){}
var since=0,count=0
fix('__loop',function(){if(++count%16)return true;var now=Date.now()
if(!since){since=now;setTimeout(function(){since=0},0)}else if(now-since>4000){tell('loop');throw new Error('This loop ran too long and was stopped.')}return true})
addEventListener('error',function(e){if(e.message&&e.message.indexOf('ran too long')<0)tell('error',e.message)},true)
addEventListener('unhandledrejection',function(e){tell('error',e.reason&&e.reason.message||e.reason)})
addEventListener('click',function(e){var a=e.target&&e.target.closest&&e.target.closest('a[href]');if(!a)return;var to=a.getAttribute('href')
if(to.charAt(0)==='#'||/^javascript:/i.test(to))return;e.preventDefault();tell('link',to)},true)
addEventListener('submit',function(e){if(e.defaultPrevented)return;e.preventDefault();var to=e.target.getAttribute('action');if(to)tell('link',to)})
})()`

const attr = (attrs: string, name: string) => {
  const m = new RegExp(`(?:^|\\s)${name}\\s*=\\s*(?:"([^"]*)"|'([^']*)'|([^\\s"'>]+))`, 'i').exec(attrs)
  return m ? m[1] ?? m[2] ?? m[3] : null
}
const has = (attrs: string, name: string) => new RegExp(`(?:^|\\s)${name}(?=[\\s=/>]|$)`, 'i').test(attrs)
const isScript = (type: string | null) => !type || /^(?:module|(?:text|application)\/(?:x-)?(?:java|ecma)script)$/i.test(type.trim())
// "</script" inside a file would end the element early
const inScript = (text: string) => text.replace(/<(?=\/script|!--)/gi, '\\x3c')

export interface OtherFile { name: string; text: string }

/**
 * The page for the frame. `missing`: what it wants to load and cannot, by address. `others`: open files it may use.
 * Without `running` only the other files are put in, for the still preview, which seals the page itself.
 */
export function runDocument(code: string, others: OtherFile[] = [], running = true): { page: string; missing: string[] } {
  const missing: string[] = []
  const late: string[] = []
  const find = (address: string | null): OtherFile | undefined => {
    if (!address || /^(?:[a-z][a-z0-9+.-]*:|\/\/)/i.test(address)) return undefined
    const path = decode(address.replace(/[?#].*$/, '')).replace(/^\.?\//, ''), name = path.split('/').at(-1)
    return others.find(f => f.name === path) ?? others.find(f => f.name.split('/').at(-1) === name)
  }
  const note = (address: string) => { if (!/^(?:data|blob|#)/i.test(address) && !missing.includes(address)) missing.push(address) }

  // scripts and styles apart from the rest: "a<base" in a script is no element
  const parts = code.split(/(<script\b[^>]*>[\s\S]*?<\/script(?=[\s/>])[^>]*>|<style\b[^>]*>[\s\S]*?<\/style(?=[\s/>])[^>]*>)/i)
  const body = parts.map((part, n) => {
    if (n % 2) {
      const [, attrs, text] = /^<script\b([^>]*)>([\s\S]*?)<\/script(?=[\s/>])[^>]*>$/i.exec(part) ?? []
      if (attrs === undefined || !isScript(attr(attrs, 'type'))) return part
      const src = attr(attrs, 'src')
      const file = find(src)
      if (src !== null && !file) {
        note(src)
        return ''
      }
      const kind = /^module$/i.test(attr(attrs, 'type') ?? '') ? ' type="module"' : ''
      const script = `<script${kind}>${file ? inScript(guardLoops(file.text)) : guardLoops(text)}</script>`
      // a script of its own file with "defer" waits for the page; written into the page it would not
      if (file && !kind && has(attrs, 'defer')) {
        late.push(script)
        return ''
      }
      return script
    }
    return part
      .replace(/<link\b([^>]*)>/gi, (all, attrs: string) => {
        if (!/(?:^|\s)stylesheet(?:\s|$)/i.test(attr(attrs, 'rel') ?? '')) return all
        const href = attr(attrs, 'href'), file = find(href)
        if (file) return `<style>${file.text.replace(/<(?=\/style)/gi, '\\3c ')}</style>`
        if (href) note(href)
        return ''
      })
      .replace(/<img\b[^>]*>/gi, all => {
        const src = attr(all.slice(4, -1), 'src'), file = find(src)
        if (src && file && /\.svg$/i.test(file.name)) return all.replace(src, () => 'data:image/svg+xml,' + encodeURIComponent(file.text))
        if (src) note(src)
        return all
      })
      .replace(SEALED, '<$1x-')
  }).join('')
  if (!running) return { page: body + late.join(''), missing }
  // a shadow root that the page brings along closed: nothing could see a frame in it
  const page = '<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="' + POLICY + '">'
    + '<meta name="referrer" content="no-referrer"><meta http-equiv="x-dns-prefetch-control" content="off">'
    + `<meta name="viewport" content="width=device-width"><script>${start}</script>` + (body + late.join('')).replace(/shadowrootmode/gi, '$&_')
  return { page, missing }
}

function decode(text: string): string {
  try {
    return decodeURIComponent(text)
  } catch {
    return text
  }
}
