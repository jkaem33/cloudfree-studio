import { ApprovedOutput } from './ApprovedOutput'
import { AreaTabs } from './AreaTabs'
import { AreaArt, type Area } from './AreaArt'
import { LostFilms } from './LostFilms'
import { ToolWindow } from './ToolWindow'
import { SongStudio } from './SongStudio'
import { Guided } from './Guided'
import { keepGraph, openGraph } from '../lib/flow'
import { draftOf, setDraft, useDraft } from '../lib/drafts'
import { useUnsaved } from '../lib/unsaved'
import { Crash } from './Crash'
import { FlowEditor } from './FlowEditor'
import { Timeline } from './Timeline'
import { Composer } from './Composer'
import { Collections } from './Collections'
import { decodeAudio, separateMusic, speechBlob, transcribe, turns as detectTurns } from '../lib/audioTools'
import { estimateTurns } from '../lib/speakers'
import { Automations } from './Automations'
import { SHOW_RESULT_EVENT, useScheduleNotices } from '../lib/schedules'
import { Creative, ToTimeline } from './Creative'
import { agent, OBSERVED_CHARS, PLAN_CHARS, type Plan } from '../lib/agent'
import { runStep, withPassages, type StepRequest } from '../lib/step'
import { toolBlocked } from '../lib/policy'
import { formatJson } from '../lib/jsonFormat'
import { WorkResults, type Card } from './WorkResults'
import { CompareTexts } from './CompareTexts'
import { LearnArea } from './LearnArea'
import { CodeArea } from './CodeArea'
import { FolderAgent, useAgentNotices, wantAgent } from './FolderAgent'
import { OPEN_AGENT_EVENT } from '../api/agent'
import { FileField } from './FileField'
import { DiffView } from './DiffView'
import { ModelsButton } from './ModelsButton'
import { undoHint, useToast, useToastHost } from './ui'
import { useModelList, openModelsPage } from '../state/models'
import { converse } from '../lib/conversation'
import { canDictate } from '../lib/dictation'
import { useLocalVoice } from './Speech'
import { DictateChip } from './Dictation'
import { LayerEditor } from './LayerEditor'
import { keepPage } from '../lib/history'
import { pressed } from '../lib/shortcuts'
import { useShortcutText } from './ShortcutKeys'
import { useEffect, useRef, useState } from 'react'
import { createPortal, flushSync } from 'react-dom'
import { PanelsTopLeft, X } from 'lucide-react'
import { chooseChat, clearTimings, estimate, recordTiming, timings, type Choice } from '../lib/modelChoice'
import type { Model } from '../api/models'
import { api, request } from '../api/client'
import { formatNumber, getLang, useT } from '../i18n'
import { downloadText } from '../lib/chatExport'
import { DIKTAT_RATE, encodeWav, toMono16k } from '../lib/dictation'
import { speechParts } from '../lib/timeline'
import { canRender, featureReason } from '../lib/platform'
import { errorText, useStudio } from '../state/studio'
import './workspace.css'

type Workflow = { name: string; steps: string }
const storageKey = 'studio.workflows'
const SYSTEM_VOICE = 'system'

function savedWorkflows(): Workflow[] {
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey) || '[]')
    return saved.filter((v: Workflow) => typeof v.name === 'string' && typeof v.steps === 'string')
  } catch { return [] }
}

function savedFacts(): Record<string, string> {
  try {
    const data = JSON.parse(localStorage.getItem('studio.facts.v1') || '{}')
    return Object.fromEntries(Object.entries(data).filter(([k, v]) => k.length <= 80 && typeof v === 'string' && v.length <= 2000)
      .slice(0, 40)) as Record<string, string>
  } catch { return {} }
}

export function Workspace() {
  const t = useT()
  const keyText = useShortcutText()
  const toast = useToast()
  const { status } = useStudio()
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const promptRef = useRef<HTMLTextAreaElement>(null)
  const dialog = useRef<HTMLDialogElement>(null)
  const tabs = ['overview','workflowTab','soundTab','visualTab','timeline','textTab','learnTab'] as const
  type Tab = typeof tabs[number]
  const [tab,setTab] = useState<Tab>('overview')
  type Dock='leftDock'|'rightDock'|'stackDock'
  const [dock,arrange]=useState<Dock>('leftDock')
  const [cutWindow,separateCut]=useState(false)
  const [wide,expand]=useState(false)
  const [help,searchGuide]=useState('')
  const [topic,label]=useDraft('work.topic')
  const [note,write]=useDraft('work.fact')
  const [facts,updateFacts]=useState(savedFacts)
  const [shared,include]=useState<string[]>([])
  function remember(data:Record<string,string>){
    try{
      localStorage.setItem('studio.facts.v1',JSON.stringify(data))
      include([]);updateFacts(data);label('');write('')
    }catch(e){setError(errorText(e))}
  }
  type Layout={dock?:Dock;wide?:boolean;name:string;tab:Tab;split:number;expert:boolean}
  const [layoutName,nameLayout]=useDraft('work.layout')
  const [layouts,setLayouts]=useState(savedLayouts)
  function savedLayouts():Layout[]{
    try{
      const data=JSON.parse(localStorage.getItem('studio.layouts') || '[]')
      return data.filter((v:Layout)=>v && typeof v.name==='string' && tabs.includes(v.tab) &&
        Number.isInteger(v.split) && v.split>=36 && v.split<=64 && typeof v.expert==='boolean').slice(0,20)
    }catch{return []}
  }
  const [files,setFiles]=useState<{name:string;before:string;after:string;cut?:StepRequest;edited?:boolean}[]>([])
  useUnsaved(files.some(f=>f.edited))
  const [instruction,editInstruction]=useDraft('work.batch')
  const [format,setFormat]=useState('txt')
  const [split,setSplit] = useState(() => Math.min(64,Math.max(36,Number(localStorage.getItem('studio.split')) || 50)))
  /** The width of the first column in percent; every way of changing it ends here. */
  function resize(percent:number){
    const next=Math.min(64,Math.max(36,Math.round(percent)))
    setSplit(next)
    try{localStorage.setItem('studio.split',String(next))}catch{/* only this window remembers it then */}
  }
  const [memory,setMemory] = useState(() => draftOf('work.notes') || localStorage.getItem('studio.agentNotes') || '')
  const [share,setShare] = useState(false)
  const [open, setOpen] = useState(false)
  // Tools with unsaved work are built at the first opening and stay: closing the window loses nothing
  const [opened, setOpened] = useState(false)
  const toolsReady = open || opened
  useToastHost(dialog, open)
  const { list, reload } = useModelList(open)
  const [choice, setChoice] = useState<Choice>('manual')
  const [selection, setSelection] = useState<string[]>([])
  const installed = list?.models.filter(m => m.roles.includes('chat') && m.verified && m.supported &&
    !m.retired && m.state === 'installed' && m.requires.every(r => r.installed)) ?? []
  const [source, setSource] = useDraft('work.input')
  const [customSteps, keepSteps] = useDraft('work.steps')
  // the example stands there until the first change, not again in a field somebody has just emptied
  const [ownSteps, own] = useState(false)
  const steps = customSteps || (ownSteps ? '' : t('models.workspace.example'))
  const setSteps = (next: string) => { own(true); keepSteps(next) }
  const [expert, setExpert] = useState(() => localStorage.getItem('studio.expert') === 'true')
  const [profile, setProfile] = useState('normal')
  const [foldersForSearch, setFoldersForSearch] = useState<string[]>()
  const [knowledge, setKnowledge] = useState(false)
  const [nodes,setNodes]=useState(openGraph)
  useEffect(() => keepGraph(nodes), [nodes])
  const [name, setName] = useDraft('work.name')
  const [saved, setSaved] = useState(savedWorkflows)
  const systemVoice = useLocalVoice()
  const [pinned,selectPinned] = useState('')
  const [pickedVoice, pickVoice] = useState('')
  const [stemsId,chooseStems] = useState('')
  const [mixed, setMixed] = useState<File>()
  const [musicUrl, setMusicUrl] = useState('')
  useEffect(() => () => { if (musicUrl) URL.revokeObjectURL(musicUrl) }, [musicUrl])
  const [audioClip,setAudioClip]=useState<Blob>()
  const [audioUrl, setAudioUrl] = useState('')
  const [speed, setSpeed] = useState(1)
  const [count, setCount] = useState(0)
  const [asr, setASR] = useState('')
  const available = list?.models.filter(m => m.verified && m.supported && !m.retired && m.compatibility?.level !== 'incompatible' && (!m.license.requires_acceptance || m.license.accepted) && m.state === 'installed') ?? []
  const stemModels = available.filter(m=>m.role==='music')
  const stemModel = stemModels.find(m=>m.id===stemsId) || stemModels[0]
  const voices = available.filter(m => m.role === 'tts')
  const neural = available.some(m => m.role === 'diarization')
  const recognizers = available.filter(m => m.role === 'asr')
  const cpu = recognizers.find(m => m.id === asr)?.id ?? (status?.diktat?.available ? '' : recognizers[0]?.id || '')
  const canTranscribe = !!status?.diktat?.available || !!cpu
  // A Piper voice can also write a file, so it comes first when it speaks the language of the interface
  const language = new Intl.DisplayNames([getLang()], { type: 'language' }).of(getLang())!
  const native = voices.find(v => v.name.includes(language))
  const piper = pickedVoice === SYSTEM_VOICE && systemVoice ? undefined
    : (voices.find(m => m.id === pickedVoice) ?? native ?? (systemVoice ? undefined : voices[0]))?.id
  const voice = piper || systemVoice
  useEffect(() => () => { if (audioUrl) URL.revokeObjectURL(audioUrl) }, [audioUrl])
  const audioPanel = useRef<HTMLDetailsElement>(null)
  useEffect(() => {
    function launch(event: Event) {
      const model = (event as CustomEvent<Model>).detail
      if (dialog.current?.open) return
      setOpen(true)
      dialog.current?.showModal()
      if (!model) return // from the command palette: just the workspace
      selectPinned(model.id)
      // at once: a summary in a hidden area cannot take the focus below
      flushSync(() => setTab(model.render_target ? 'visualTab' : 'soundTab'))
      if ((model.backend==='mlx' && model.role==='image') || (model.backend==='sdcpp' && model.role==='upscale') || ['realesrgan','wav2lip-96'].includes(model.id)||model.role==='control' || model.role==='singing' || ['minimax-h3-ref2va','seedvr2-3b'].includes(model.compatibility?.architecture||model.id)) return
      if (model.render_target) {
        window.dispatchEvent(new CustomEvent('studio:render', {detail: model.render_target}))
      } else if (audioPanel.current) {
        if (model.role === 'music') chooseStems(model.id)
        if (model.role === 'tts') pickVoice(model.id)
        if (model.role === 'asr') setASR(model.id)
        if (model.role === 'diarization') setSpeakers(true)
        audioPanel.current.open = true
        audioPanel.current.querySelector('summary')?.focus()
      }
    }
    const cut=()=>{setTab('timeline');dialog.current?.scrollTo(0,0)}
    window.addEventListener('studio:clip',cut)
    window.addEventListener('studio:workspace', launch)
    return () => {window.removeEventListener('studio:workspace', launch);window.removeEventListener('studio:clip',cut)}
  }, [])
  useEffect(() => {
    // a notice about the result of a schedule was clicked: the list in this area shows it (Automations.tsx)
    const result = () => { window.dispatchEvent(new CustomEvent('studio:workspace')); setTab('workflowTab') }
    window.addEventListener(SHOW_RESULT_EVENT, result)
    return () => window.removeEventListener(SHOW_RESULT_EVENT, result)
  }, [])
  useScheduleNotices()
  useEffect(() => {
    // before the panel's own listener: it reads there what is wanted (FolderAgent.tsx)
    const folder = (event: Event) => { wantAgent((event as CustomEvent<string | undefined>).detail); window.dispatchEvent(new CustomEvent('studio:workspace')); setTab('textTab') }
    window.addEventListener(OPEN_AGENT_EVENT, folder, true)
    return () => window.removeEventListener(OPEN_AGENT_EVENT, folder, true)
  }, [])
  useAgentNotices()
  const [goal, setGoal] = useDraft('work.goal')
  const [proposal, setProposal] = useState<Plan>()
  const [produced,deliver] = useState<Blob>()
  const [mediaUrl,display] = useState('')
  useEffect(()=>{
    if(!produced)return
    const url=URL.createObjectURL(produced)
    display(url)
    return ()=>URL.revokeObjectURL(url)
  },[produced])
  const [talking, setTalking] = useState(false)
  const [results, setResults] = useState<Card[]>([])
  const [controller, setController] = useState<AbortController>()
  const [speakers, setSpeakers] = useState(false)
  const [progress, setProgress] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  /** The last task ended well; 'result': it left something below the areas. */
  const [done, finish] = useState<'' | 'done' | 'result'>('')
  const opener = useRef<HTMLElement | null>(null)
  const stop = useRef<HTMLButtonElement>(null)
  const instructions = steps.split('\n').map(s => s.trim()).filter(Boolean)
  const busy = !!controller
  const message = progress || [done === 'result' || done && !notice ? t('work.done') : '', notice].filter(Boolean).join(' ')
  const running = { busy, text: message, error, stop: () => controller?.abort() }
  const canSwitch = !!list?.active.chat && installed.length > 1
  const measurements = open ? timings() : []
  const economical = status?.betrieb?.power.source==='akku' || ['kritisch','erhoeht'].includes(status?.betrieb?.memory.pressure ?? '')
  const picked = canSwitch ? chooseChat(installed, choice==='auto' && economical?'speed':choice, knowledge || instructions.length > 1 || source.length > 2000, measurements) : undefined

  // Everything is disabled during a longer task: the focus goes to Stop and afterwards back
  useEffect(() => {
    if (!busy) return
    const box = dialog.current
    const timer = window.setTimeout(() => stop.current?.focus({ preventScroll: true }), 300)
    return () => {
      window.clearTimeout(timer)
      requestAnimationFrame(() => {
        const at = document.activeElement
        const lost = !at || at === document.body || at === box || at.matches(':disabled')
        if (lost && box?.open && opener.current?.isConnected) opener.current.focus({ preventScroll: true })
      })
    }
  }, [busy])

  const off = (tool: Parameters<typeof toolBlocked>[1]) => {
    const key = toolBlocked(status, tool)
    return key && t(key)
  }
  const noSteps = off('workflows'), noVision = off('vision'), noAudio = off('audio')
  /** No chat model yet: the Models page can change that (`canInstall`), unless the IT policy approves none. */
  const chat = status?.features?.chat
  const noChat = noSteps || (chat?.reason !== 'model_missing' && chat?.reason !== 'not_approved') ? null : chat.detail || featureReason(status?.features, 'chat')
  const canInstall = !noSteps && chat?.reason === 'model_missing'

  useEffect(() => {
    if (!talking || !controller) return
    const hide = () => { if (document.hidden) { setNotice(t('work.talk.hidden')); controller.abort() } }
    document.addEventListener('visibilitychange', hide)
    return () => { document.removeEventListener('visibilitychange', hide); controller.abort() }
  }, [talking, controller, t])

  async function conversation(signal: AbortSignal) {
    if (!voice) return
    setTalking(true)
    setResults([])
    try {
      const ending = await converse(signal, voice, t('models.workspace.voiceInstruction'), (phase, text) => {
        setProgress(phase === 'again' ? t('work.talk.again') : t(`models.workspace.${phase}`))
        if (text) setResults(old => [...old, { text, model: '', label: phase === 'think' ? t('models.workspace.me') : 'Studio' }])
      }, cpu, speed)
      if (ending) setNotice(t(`work.talk.${ending}`))
    } finally { setTalking(false) }
  }

  const [agentRounds, setAgentRounds] = useState(3)
  async function plan(signal: AbortSignal, model?: Model) {
    setResults([])
    setProposal(undefined)
    include([])
    setShare(false)
    let n = 0, label = ''
    if (source.length > PLAN_CHARS) setNotice(t('work.agent.source', { chars: formatNumber(PLAN_CHARS) }))
    const result = await agent(goal, source, signal, (item, done) => {
      if (!done) {
        label = t('models.workspace.step') + ' ' + (++n) + ' · ' + t(`models.workspace.tool_${item.action}`)
        return setProgress(label)
      }
      const shortened = done.text.length > OBSERVED_CHARS
      setResults(old => [...old, { model: '', label, text: done.text, task: item.value,
        note: shortened ? t('work.agent.shortened', { chars: formatNumber(OBSERVED_CHARS) }) : undefined,
        truncated: !!done.cut, step: done.cut?.step }])
    }, t('models.workspace.agentError'), { knowledge, folders: foldersForSearch, model: model?.id, rounds: agentRounds,
      memory: [share ? memory : '',...shared.map(key=>key+' — '+facts[key])].filter(Boolean).join('\n').slice(0,8000),
      checked: (round, verdict, answer) => {
        if (!verdict) setProgress(t('agent.text.checking', { n: round, total: agentRounds }))
        // an answer that was not enough stays to be read, with the reason
        else setResults(old => [...old, { model: '', label: t('agent.text.round', { n: round }),
          text: answer!.text, note: t('agent.text.again', { reason: verdict.reason }) }])
      } })
    signal.throwIfAborted()
    const note = result.check && (result.check.reached === null ? t('agent.text.unsure')
      : t(result.check.reached ? 'agent.text.reached' : 'agent.text.missing', { reason: result.check.reason })).trim()
    if (['draft','export','video','speech'].includes(result.action)) { setProposal(result); if (note) setNotice(note) }
    else setResults(old => [...old, { text: result.value, model: '', label: t('models.workspace.agent'), note, truncated: !!result.cut, step: result.cut?.step }])
  }

  async function perform(task: (signal: AbortSignal) => Promise<void>, result = false) {
    const current = new AbortController()
    opener.current = document.activeElement as HTMLElement | null
    setController(current)
    setError('')
    setNotice('')
    finish('')
    // Speech, vocals and songs take minutes and have no steps of their own to show
    setProgress(t('creative.tool.running'))
    try {
      await task(current.signal)
      if (!current.signal.aborted) finish(result ? 'result' : 'done')
    } catch (e) {
      if (!current.signal.aborted) setError(errorText(e))
    } finally {
      setController(undefined)
      setProgress('')
    }
  }

  /** The input, with matching passages from the shared folders when the person allowed it. */
  async function material() {
    if (!knowledge) return source
    const { treffer } = await api.probeKnowledge(source.slice(0, 1000), foldersForSearch)
    const { text, used } = withPassages(source, treffer)
    setNotice(used.length ? t('work.sources.used', { count: used.length, files: [...new Set(used)].join(', ') }) : t(treffer.length ? 'work.sources.noRoom' : 'work.sources.none'))
    return text
  }

  async function run(signal: AbortSignal, planning = false) {
    setResults([])
    setProposal(undefined)
    const chosen = picked ? [picked] : planning || choice !== 'manual' ? [] : installed.filter(model => selection.includes(model.id))
    if (planning) return plan(signal, chosen[0])
    const text = await material()
    if (chosen.length < 2) return runSteps(signal, text, instructions, chosen[0])
    for (const model of chosen) {
      const group = model.name + ' · ' + model.variant
      try { await runSteps(signal, text, instructions, model, group) }
      catch (e) {
        signal.throwIfAborted()
        // one model that cannot run must not cost the results of the others
        setResults(old => [...old, { model: model.id, label: group, group, text: '', error: errorText(e) }])
      }
    }
  }

  /** Each step works on the result of the one before. A cut-off answer stops here; its card keeps the rest.
   *  `cut`: the card to go on with. Its whole run keeps the style it began with. */
  async function runSteps(signal: AbortSignal, input: string, todo: string[], model?: { id: string; name?: string; variant?: string }, group?: string, cut?: Card) {
    let text = input
    for (const [index, instruction] of todo.entries()) {
      signal.throwIfAborted()
      setProgress([group, t('work.running', { n: index + 1, total: todo.length }), instruction].filter(Boolean).join(' · '))
      const start = performance.now()
      const step = { instruction, text, profile: cut?.step?.profile ?? profile, ...(model && { model: model.id }) }
      const result = await runStep(step, signal, index ? '' : cut?.text)
      if (result.skipped) {
        setResults(old => [...old, { ...result, label: result.model, group, text: instruction }])
        continue
      }
      recordTiming(result.model, result.stats?.tokens_per_second, result.stats?.first_token_seconds)
      const label = (group || result.model) + ' · ' + formatNumber((performance.now() - start) / 1000, { maximumFractionDigits: 1 }) + ' s'
      const card: Card = { ...result, label, group, ...(result.truncated && { step, rest: todo.slice(index) }) }
      setResults(old => cut && !index ? old.map(item => item === cut ? card : item) : [...old, card])
      if (result.truncated) return
      text = result.text
    }
  }
  const resume = (card: Card) => void perform(signal => runSteps(signal, card.step!.text, card.rest ?? [card.step!.instruction],
    card.step!.model ? { id: card.step!.model } : undefined, card.group, card), true)

  async function attach(file: File, kind: string, signal: AbortSignal) {
    if (kind === 'audio') {
      if (file.size > 100_000_000) throw Error(t('models.workspace.audioLimit'))
      const context = new AudioContext()
      try {
        const decoded = await decodeAudio(context, file)
        if (decoded.duration > 1800) throw Error(t('models.workspace.audioLimit'))
        const samples = await toMono16k(decoded, 1800)
        const turns = speakers ? neural ? await detectTurns(samples, count, signal) : estimateTurns(samples) : [{ start: 0, end: samples.length, speaker: 0 }]
        if (!turns.length) throw Error(t('models.workspace.audioNone'))
        let heard = false
        for (const turn of turns) {
          // Whisper gets at most 90 seconds at once. The cut is where it is quietest, not inside a word.
          for (const { from, to } of speechParts(samples.subarray(turn.start, turn.end), DIKTAT_RATE, 90)) {
            signal.throwIfAborted()
            const at = turn.start + from
            setProgress(t('models.workspace.audio') + ' · ' + formatNumber(Math.round(at / samples.length * 100)) + ' %')
            const audio = samples.subarray(at, turn.start + to)
            const padded = audio.length < 4800 ? new Float32Array(4800) : audio
            if (padded !== audio) padded.set(audio)
            const transcript = await transcribe(encodeWav(padded), cpu, signal)
            const label = speakers ? `[${Math.floor(at / DIKTAT_RATE)} s · ${t('models.workspace.speaker')} ${turn.speaker || '?'}] ` : ''
            if (!transcript.text) continue
            heard = true
            setSource(value => value + '\n' + label + transcript.text)
          }
        }
        if (!heard) throw Error(t('models.workspace.audioNone'))
      } finally { await context.close() }
      return
    }
    const limit = kind === 'ocr' ? 20 : .4
    if (file.size > limit * 1e6) throw Error(t('work.texts.fileTooLarge', { mb: formatNumber(limit) }))
    const text = kind === 'ocr' ? await recognize(file, signal) : await file.text()
    if (!signal.aborted) setSource(value => [value, tab === 'visualTab' || tab === 'soundTab' ? '' : file.name, text].filter(Boolean).join('\n\n'))
  }

  async function recognize(file: File, signal?: AbortSignal): Promise<string> {
    return (await (await request('/api/workspace/vision/ocr', {
      method: 'POST', signal, body: file, headers: { 'Content-Type': 'application/octet-stream' },
    })).json()).text
  }
  /** A document for the comparison: text as it is, Word, Excel and PowerPoint through the server's reader,
   *  images and PDFs through text recognition. */
  async function readText(file: File) {
    setError('')
    if (/\.(docx|xlsx|pptx)$/i.test(file.name)) {
      const { text, truncated } = await api.documentText(file)
      if (truncated) throw Error(t('work.texts.tooLarge'))
      return text
    }
    const picture = file.type.startsWith('image/') || file.type === 'application/pdf'
    if (picture && noVision) throw Error(noVision)
    const wrongKind = () => Error(t('work.texts.kinds'))
    if (file.size > (picture ? 20 * 1024 ** 2 : 8_000_000)) throw Error(t('work.texts.fileTooLarge', { mb: picture ? 20 : 8 }))
    if (picture) return recognize(file)
    const text = await file.text()
    if (text.includes('\0')) throw wrongKind()
    return text
  }

  function picker(kind: string, label: string, accept: string, blocked: string | null = null) {
    return <FileField label={label} title={blocked ?? undefined} accept={accept} multiple={kind === 'text'} disabled={busy || !!blocked}
      onFiles={files => take(files, () => kind)} />
  }

  /** Reads the files one after another. One that cannot be read does not cost the others: it is named with the reason. */
  function take(files: File[], kindOf: (file: File) => string, refuse: (file: File) => string | null | undefined | false = () => null) {
    const refused: string[] = []
    const name = (file: File, reason: string) => refused.push(files.length > 1 ? file.name + ': ' + reason : reason)
    const good = files.filter(file => {
      const reason = refuse(file)
      if (reason) name(file, reason)
      return !reason
    })
    if (!good.length) return setError(refused.join(' '))
    void perform(async signal => {
      for (const file of good) {
        signal.throwIfAborted()
        try { await attach(file, kindOf(file), signal) }
        catch (e) {
          signal.throwIfAborted()
          name(file, errorText(e))
        }
      }
      if (refused.length) throw Error(refused.join(' '))
    })
  }

  /** Files dropped on one of the text fields. The description of a picture takes only text. */
  function dropped(e: React.DragEvent, onlyText = false) {
    const files=[...e.dataTransfer.files]
    if(!files.length)return
    e.preventDefault()
    if(busy)return
    const kindOf=(file:File)=>file.type.startsWith('audio/')?'audio':file.type.startsWith('image/')||file.type==='application/pdf'?'ocr':'text'
    take(files,kindOf,file=>{
      const kind=kindOf(file), readable=/\.(md|txt|css|html|py|js|ts|json|csv)$/i.test(file.name)
      return onlyText?(kind!=='text'||!readable)&&t('creative.drop.prompt'):
        kind==='ocr'?noVision:
        kind==='audio'?noAudio||!canTranscribe&&t('creative.drop.noSpeechModel'):
        !readable&&t('creative.drop.type')
    })
  }
  const holdsFiles=(e:React.DragEvent)=>{if(e.dataTransfer.types.includes('Files'))e.preventDefault()}

  /** Another area: a message about the last one makes no sense there. */
  function show(key:Tab){
    if(key!==tab&&!busy){setError('');setNotice('');finish('')}
    setTab(key)
  }
  /** Opens an area. What was focused can be hidden now, so the focus goes to the tab of the area. */
  function visit(key:Tab){
    show(key)
    requestAnimationFrame(()=>{
      dialog.current?.scrollTo(0,0)
      dialog.current?.querySelector<HTMLButtonElement>('.studio-tabs [aria-pressed=true]')?.focus({preventScroll:true})
    })
  }

  /** Removed and overwritten entries can come back. Undo puts this one entry back into what is stored
   *  now, not the old list: something else may have been saved in the meantime. */
  function undoable(text:string,undo:()=>void){
    toast(text,'neutral',{label:t('common.action.undo'),undo:true,onClick:undo})
  }
  /** The removed entry took its button along: the focus goes on nearby, never to the page. Not into a
   *  text field: there Command+Z belongs to the text and would not bring the entry back. */
  function focusNear(place:string){
    dialog.current?.querySelector<HTMLElement>(`[data-near=${place}]`)?.focus()
  }
  const gone=(name:string)=>t('look.removed.gone',{name,hint:undoHint()})
  const replaced=(name:string)=>t('look.removed.replaced',{name,hint:undoHint()})
  function keepLayout(){
    const name=layoutName.trim(),old=layouts.find(v=>v.name===name)
    const put=(v:Layout)=>storeLayout([v,...savedLayouts().filter(item=>item.name!==name)])
    put({name,tab,split,expert,dock,wide})
    if(old)undoable(replaced(name),()=>put(old))
  }
  function dropLayout(old:Layout){
    storeLayout(layouts.filter(item=>item!==old));focusNear('layout')
    undoable(gone(old.name),()=>storeLayout([old,...savedLayouts().filter(item=>item.name!==old.name)]))
  }
  function keepWorkflow(){
    const entry={name:name.trim(),steps},old=saved.find(item=>item.name===entry.name)
    const put=(w:Workflow)=>save([w,...savedWorkflows().filter(item=>item.name!==w.name)])
    put(entry)
    if(old&&old.steps!==steps)undoable(replaced(entry.name),()=>put(old))
  }
  function dropWorkflow(){
    const old=saved.find(item=>item.name===name)
    if(!old)return
    save(saved.filter(item=>item!==old));focusNear('workflow')
    undoable(gone(old.name),()=>save([old,...savedWorkflows().filter(item=>item.name!==old.name)]))
  }
  function dropFact(key:string){
    const text=facts[key]
    remember(Object.fromEntries(Object.entries(facts).filter(([k])=>k!==key)));focusNear('fact')
    undoable(gone(key),()=>remember({...savedFacts(),[key]:text}))
  }
  function dropNotes(){
    const old=localStorage.getItem('studio.agentNotes'),text=memory,unsaved=draftOf('work.notes')
    localStorage.removeItem('studio.agentNotes');setDraft('work.notes','');setMemory('');setShare(false)
    if(text)undoable(t('look.removed.notes',{hint:undoHint()}),()=>{
      if(old!==null)localStorage.setItem('studio.agentNotes',old)
      setDraft('work.notes',unsaved);setMemory(text)
    })
  }
  function storeLayout(next:Layout[]){
    try {localStorage.setItem('studio.layouts',JSON.stringify(next));setLayouts(next)}
    catch(e){setError(errorText(e))}
  }
  async function transform(inputs:File[],signal:AbortSignal){
    if(inputs.length>10 || inputs.reduce((sum,f)=>sum+f.size,0)>500000)throw Error(t('models.workspace.batchHelp'))
    setFiles([])
    for(const file of inputs){
      signal.throwIfAborted()
      const before=await file.text()
      if(before.includes('\0') || before.length>100000)throw Error(t('models.workspace.batchHelp'))
      setProgress(file.name)
      const step={text:before,instruction,profile}
      const answer=await runStep(step,signal)
      setFiles(old=>[...old,{name:file.name,before,after:answer.text,cut:answer.truncated?step:undefined}])
    }
  }

  function save(items: Workflow[]) {
    try {
      localStorage.setItem(storageKey, JSON.stringify(items))
      setSaved(items)
    } catch (e) { setError(errorText(e)) }
  }

  return <>
    <button className="sys sys--button sys--nav" data-tour="workspace" onClick={() => { setOpen(true); dialog.current?.showModal() }}>
      <PanelsTopLeft size={16} aria-hidden /><span>{t('models.workspace.title')}</span>
    </button>
    {/* Outside the sidebar: a modal inside its hidden (collapsed) slot would be invisible and still block the page */}
    {createPortal(<dialog ref={dialog} className={wide?'workspace workspace-wide':'workspace'} aria-label={t('models.workspace.title')}
      onClose={event => {
        // React also hands over 'close' and 'cancel' of dialogs and file pickers inside this one
        if (event.target !== event.currentTarget) return
        controller?.abort()
        dialog.current?.querySelectorAll<HTMLMediaElement>('audio, video').forEach(media => media.pause())
        setOpen(false);setOpened(true);setShare(false);selectPinned('');include([])
      }}
      onCancel={event => {
        if (event.target !== event.currentTarget || !busy) return
        event.preventDefault()
        // A film can have taken hours; the Stop button does it without a question
        if (window.confirm(t('creative.stopAsk'))) controller?.abort()
      }} onKeyDown={event => {
        keepPage(event)
        // the app's shortcuts rest behind this window; only Undo of a notice also works in here
        if (!((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'z')) event.stopPropagation()
        if(pressed(event,'workspace.guide')){
          event.preventDefault()
          const help=dialog.current?.querySelector<HTMLDetailsElement>('.workspace-manual')
          if(help){help.open=true;help.querySelector('input')?.focus()}
        }
        // Option+digit types characters in a field: [ on a German keyboard, quotation marks
        const typing = (event.target as HTMLElement).closest('input, textarea, select, [contenteditable]')
        if (!busy && !typing && event.altKey && /^Digit[1-7]$/.test(event.code)) {
          event.preventDefault(); visit(tabs[Number(event.code.at(-1))-1])
        }
      }}>
      <header><h2>{t('models.workspace.title')}</h2>
        <button className="btn btn--ghost" disabled={busy} onClick={() => dialog.current?.close()}
          aria-label={t('models.workspace.close')}><X size={18} /></button>
      </header>
      <div className="workspace-bar">
      <nav className="library-tools studio-tabs" aria-label={t('models.workspace.title')}>
        <AreaTabs tabs={tabs} value={tab} name={key => t(`models.workspace.${key}`)} disabled={busy} onChoose={show}/>
        {busy && <button ref={stop} className="btn btn--secondary" onClick={()=>controller?.abort()}>{t('models.workspace.cancel')}</button>}
      </nav>
      <p role="status" className={progress ? 'workspace-progress' : undefined}>{message}</p>
      {done === 'result' && !busy && <button className="btn btn--secondary btn--sm" onClick={() => {
        const place = [...dialog.current!.querySelectorAll<HTMLElement>('.action-preview, .work-results')].at(-1)
        place?.scrollIntoView({ block: 'start' })
        place?.focus({ preventScroll: true })
      }}>{t('work.toResult')}</button>}
      {error && <p role="alert">{error}{canInstall && <> <ModelsButton/></>}</p>}
      </div>
      <div className="workspace-help">
      <details className="workspace-manual">
        <summary>{[t('models.workspace.manualTitle'), keyText('workspace.guide')].filter(Boolean).join(' · ')}</summary>
        <input type="search" aria-label={t('models.workspace.guideSearch')} value={help} onChange={e=>searchGuide(e.target.value)} placeholder={t('models.workspace.guideSearch')}/>
        {[tab,...tabs.filter(k=>k!==tab)].map(key=>{
          const sections={
            overview:['helpSteps','helpHub','layoutHelp'],workflowTab:['flowHelp','teamHint','agentHint','automationHint'],
            soundTab:['arrangeHint','songHelp','tickHelp','hybrid','lyricHelp'],visualTab:['helpLayers','paintHint','guidedHint','mlxFilm','wanClips','lipHelp','srHelp','temporalHint','restoreHint'],
            timeline:['timelineHelp','keyHelp'],textTab:['compareHint','codeHint'],learnTab:['learnHelp']
          } as const
          const text=[...(key==='textTab'?[t('agent.folder.help')]:[]),...sections[key].map(id=>t(`models.workspace.${id}`))]
          if(![t(`models.workspace.${key}`),...text].join(' ').toLowerCase().includes(help.trim().toLowerCase()))return null
          return <details key={key} open={!!help||tab===key}>
            <summary>{t(`models.workspace.${key}`)}</summary>
            {text.map(line=><p key={line}>{line}</p>)}
            <button disabled={busy} className="btn btn--secondary btn--sm" onClick={e=>{
              visit(key)
              e.currentTarget.closest<HTMLDetailsElement>('.workspace-manual')!.open=false
            }}>{t('models.workspace.showArea')}</button>
          </details>
        })}
      </details>
      <details className="studio-layouts">
        <summary data-near="layout">{t('models.workspace.layouts')}</summary>
        <p>{t('models.workspace.layoutHelp')}</p>
        <fieldset disabled={busy} className="library-tools">
          <button className="btn btn--ghost btn--sm" onClick={()=>window.dispatchEvent(new Event('studio:dockAll'))}>{t('models.workspace.toolReset')}</button>
          <label>{t('models.workspace.dock')}
            <select value={dock} onChange={e=>arrange(e.target.value as Dock)}>
              {(['leftDock','rightDock','stackDock'] as const).map(k=><option key={k} value={k}>{t(`models.workspace.${k}`)}</option>)}
            </select>
          </label>
          <label><input type="checkbox" checked={wide} onChange={e=>expand(e.target.checked)}/> {t('models.workspace.wideDock')}</label>
          <input aria-label={t('models.workspace.layoutName')} maxLength={50} placeholder={t('models.workspace.layoutName')} value={layoutName} onChange={e=>nameLayout(e.target.value)}/>
          <button className="btn btn--secondary btn--sm" disabled={!layoutName.trim() || layouts.length>=20 && !layouts.some(v=>v.name===layoutName.trim())}
            onClick={keepLayout}>{t('models.workspace.saveLayout')}</button>
          {layouts.map(v=><div key={v.name}>
            <button className="btn btn--secondary btn--sm" onClick={()=>{show(v.tab);setSplit(v.split);setExpert(v.expert);arrange(v.dock||"leftDock");expand(!!v.wide)
              if(!v.expert){setKnowledge(false);setProfile('normal')}
              nameLayout(v.name)}}>{v.name}</button>
            <button className="btn btn--ghost btn--sm" aria-label={t('models.library.remove')+' '+v.name}
              onClick={()=>dropLayout(v)}><X size={14} aria-hidden /></button>
          </div>)}
        </fieldset>
      </details>
      </div>
      <div hidden={tab!=='timeline'}>
        <ToolWindow title={t('models.workspace.cutTools')} open={open} id="cut" reveal={()=>visit('timeline')} run={running} onDetached={separateCut}>
          <Crash tool={t('models.workspace.timeline')}><Timeline busy={busy} perform={perform} progress={setProgress} cpu={cpu} active={open && (cutWindow||tab==='timeline')}
            noCaptions={noAudio ?? (canTranscribe ? null : t('work.talk.noCaptions'))} canInstall={!noAudio} /></Crash>
        </ToolWindow>
      </div>
      <div hidden={tab!=='textTab'}>
        {toolsReady && <>
          <Crash tool={t('agent.folder.title')}><FolderAgent enterprise={status?.protection?.mode==='enterprise'} blocked={noSteps ?? noChat} canInstall={canInstall}/></Crash>
          <Crash tool={t('work.texts.title')}><CompareTexts source={source} busy={busy} blocked={noSteps} read={readText} fail={e=>setError(errorText(e))}
            explain={text=>void perform(signal=>{setResults([]);return runSteps(signal,text,[t('work.texts.explainPrompt')],picked)},true)}/></Crash>
          <Crash tool={t('work.code.title')}><CodeArea busy={busy} blocked={noSteps} model={picked?.id} perform={perform} progress={setProgress}/></Crash>
        </>}
      </div>
      <div hidden={tab!=='learnTab'}>
        {toolsReady && <Crash tool={t('models.workspace.learnTab')}><LearnArea busy={busy} blocked={noSteps} model={picked?.id} read={readText}
          fail={e=>setError(errorText(e))} perform={perform} progress={setProgress}
          toSound={text=>{setSource(text);visit('soundTab')}}/></Crash>}
      </div>
      {tab==='overview' && <section className="workspace-areas" aria-labelledby="workspace-areas">
        <h3 id="workspace-areas">{t('work.area.more')}</h3>
        <ul>
          {tabs.filter((key):key is Area=>key!=='overview').map(key=><li key={key}>
            <button type="button" disabled={busy} onClick={()=>visit(key)}>
              <AreaArt area={key}/>
              <strong>{t(`models.workspace.${key}`)}</strong>
              <span>{t(key==='visualTab'&&!canRender(status)?'work.area.visualHere':`work.area.${key}`)}</span>
            </button>
          </li>)}
        </ul>
        <h3>{t('work.area.steps')}</h3>
      </section>}
      <div className="workspace-grid workspace-main" data-tab={tab} data-dock={dock} style={{'--split':split+'%'} as React.CSSProperties}>

        <section>
          <div hidden={tab==='visualTab'}>
          <div className="library-tools">
            {open && !busy && !noAudio && <DictateChip inputRef={inputRef} onInsert={setSource} sprache="auto" />}
            {picker('text', t('models.workspace.file'), '.txt,.csv,.md,.json,.ts,.js,.py,.html,.css')}
            {tab!=='soundTab' && picker('ocr', t('models.workspace.ocr'), 'image/*,.pdf', noVision)}
            {canTranscribe && picker('audio', t('models.workspace.audio'), 'audio/*', noAudio)}
          </div>
          {canTranscribe && <label><input type="checkbox" checked={speakers} disabled={busy}
            onChange={e => setSpeakers(e.target.checked)} /> {neural ? t('models.workspace.neural') : t('models.workspace.voices')}</label>}
          {speakers && (neural ? <label>{t('models.workspace.speakerCount')} <select disabled={busy} value={count} onChange={e => setCount(Number(e.target.value))}>
            <option value="0">{t('models.workspace.automatic')}</option>
            {Array.from({ length: 12 }, (_, i) => <option key={i}>{i+1}</option>)}
          </select></label> : <p>{t('models.workspace.voicesHint')}</p>)}
          <label>{t(tab==='soundTab'?'work.input.sound':'models.workspace.source')}
            <textarea ref={inputRef} placeholder={t(tab==='soundTab'?'work.input.soundDrop':'models.workspace.inputDrop')}
              onDragOver={holdsFiles} onDrop={dropped} rows={tab==='soundTab'?4:14} spellCheck={false} value={source} disabled={busy} onChange={e => setSource(e.target.value)} />
          </label>
          {expert && <div className="library-tools">
            <span>{t('work.size.lines', { count: source.split('\n').length })} · {t('work.size.chars', { count: source.length })}</span>
            <button className="btn btn--secondary btn--sm" hidden={tab==='soundTab'} disabled={busy || !source} onClick={() => {
              setNotice(''); setError('')
              try {
                const { text, repeated } = formatJson(source)
                setSource(text)
                if (repeated.length) setNotice(t('work.error.repeated', { keys: repeated.join(', ') }))
              } catch { setError(t('work.error.json')) }
            }}>{t('models.workspace.json')}</button>
          </div>}
          <button className="btn btn--secondary btn--sm" disabled={!source} onClick={() => downloadText('Cloudfree.txt', source, 'text/plain')}>
            {t('models.workspace.export')}
          </button>
          </div>
          <div hidden={tab!=='soundTab'}>
          <details ref={audioPanel} open={tab==='soundTab'}>
            <summary>{t('models.workspace.synthesis')}</summary>
            {noAudio && <p>{noAudio}</p>}
            {!noAudio && !(voices.length && recognizers.length && neural) && <>
              <p>{t('models.workspace.audioHelp')}</p>
              <button type="button" className="btn btn--secondary btn--sm" disabled={busy} onClick={()=>{dialog.current?.close();openModelsPage()}}>{t('work.models')}</button></>}
            <fieldset disabled={busy || !!noAudio} className="layer-tools">
              {stemModel && <>
                <select aria-label={t('models.workspace.music')} value={stemModel.id} onChange={e=>chooseStems(e.target.value)}>
                  {stemModels.map(m=><option key={m.id} value={m.id}>{m.name} {m.variant}</option>)}
                </select>
                <FileField label={t('models.workspace.music')} accept="audio/*" files={mixed ? [mixed] : []} onFiles={([file]) => void perform(async signal => {
                  setMixed(file)
                  setMusicUrl('')
                  const result = await separateMusic(file, signal, stemModel.id)
                  if (!signal.aborted) setMusicUrl(URL.createObjectURL(result))
                })} />
                {musicUrl && <a className="btn btn--secondary" href={musicUrl} download="Studio-Stems.zip">
                  {t('models.workspace.stems')}</a>}
              </>}
              {!!recognizers.length && <label>{t('models.workspace.audioModel')} <select value={cpu}
                onChange={e => setASR(e.target.value)}>
                {status?.diktat?.available && <option value="">Whisper MLX</option>}
                {recognizers.map(m => <option key={m.id} value={m.id}>{m.name} {m.variant}</option>)}
              </select></label>}
              {!!voices.length && <label>{t('models.workspace.voiceSelect')} <select value={piper || SYSTEM_VOICE} onChange={e => pickVoice(e.target.value)}>
                {systemVoice && <option value={SYSTEM_VOICE}>{t('models.workspace.systemVoice')}</option>}
                {voices.map(v => <option value={v.id} key={v.id}>{v.name}</option>)}
              </select></label>}
              {!piper && systemVoice && <p>{t('work.talk.systemOnly')}</p>}
              {piper && <>
                <label>{t('models.workspace.audioSpeed')} · {formatNumber(speed)}× <input type="range" min=".6" max="1.6" step=".05" value={speed}
                  onChange={e => setSpeed(Number(e.target.value))} /></label>
                <button className="btn btn--secondary" disabled={!source.trim() || source.length > 4000} onClick={() => void perform(async signal => {
                  const blob = await speechBlob(source, piper, speed, signal)
                  if (!signal.aborted) {setAudioClip(blob);setAudioUrl(URL.createObjectURL(blob))}
                })}>{t('models.workspace.audioPlay')}</button>
              </>}
            </fieldset>
            {audioUrl && open && <><audio controls src={audioUrl} style={{ maxWidth: '100%' }} />
              {audioClip && <ToTimeline blob={audioClip} disabled={busy}/>}
              <a className="btn btn--secondary" href={audioUrl} download="Studio.wav">{t('models.workspace.audioDownload')}</a></>}
          </details>
          {voice && canDictate() && canTranscribe && !noAudio && !noSteps && <>
            <p>{t('models.workspace.handsHint')}</p>
            <button type="button" className="btn btn--secondary" disabled={busy}
              onClick={() => void perform(conversation)}>{t('models.workspace.handsFree')}</button>
            {talking && <button className="btn btn--primary" onClick={() => controller?.abort()}>{t('models.workspace.cancel')}</button>}
          </>}
          <ToolWindow title={t('models.workspace.songTools')} open={open} id="music" reveal={()=>visit('soundTab')} run={running}>
          {toolsReady && available.some(m=>m.backend==='acestep') && <Crash tool={t('models.workspace.songTitle')}><SongStudio model={available.find(m=>m.backend==='acestep')} selected={pinned} busy={busy} perform={perform}/></Crash>}
          {toolsReady && <Crash tool={t('models.workspace.composer')}><Composer singers={[...available.filter(m=>m.backend==='diffsinger'),...voices]} selected={pinned} source={source} busy={busy} perform={perform} noModel={noSteps ?? noChat} canInstall={canInstall} /></Crash>}
          </ToolWindow>
          </div>
          <div hidden={tab!=='visualTab'}>
          <div className="library-tools"><Crash tool={t('creative.layers.title')}><LayerEditor draft="workspace" /></Crash></div>
          <ToolWindow title={t('models.workspace.renderTools')} open={open} id="visual" reveal={()=>visit('visualTab')} run={running}>
            {/* the same text as in the other areas: here it is the prompt, so it moves along with its tools */}
            <label>{t('work.input.prompt')}
              <textarea ref={promptRef} rows={4} placeholder={t('work.input.promptExample')} value={source} disabled={busy}
                onDragOver={holdsFiles} onDrop={e=>dropped(e,true)} onChange={e=>setSource(e.target.value)}/>
            </label>
            {open && !busy && !noAudio && <div className="library-tools"><DictateChip inputRef={promptRef} onInsert={setSource} sprache="auto" /></div>}
            {toolsReady && <Crash tool={t('creative.films.title')}><LostFilms busy={busy}/></Crash>}
            {toolsReady && (canRender(status) || available.some(m=>m.id==='wav2lip-96')) && <Crash tool={t('models.workspace.guided')}><Guided source={source} selected={pinned} models={available} busy={busy} perform={perform} progress={setProgress}/></Crash>}
            <Crash tool={t('models.workspace.creative')}><Creative source={source} busy={busy} perform={perform} progress={setProgress} expanded={tab==='visualTab'} /></Crash>
          </ToolWindow>
          </div>
        </section>
        <section>
          <div className="library-tools">
            <select disabled={busy} value="" aria-label={t('models.workspace.saved')} onChange={event => {
              const item = saved[Number(event.target.value)]
              if (item) { setSteps(item.steps); setName(item.name) }
            }}>
              <option value="" disabled>{t('models.workspace.saved')}</option>
              {saved.map((item, i) => <option key={item.name} value={i}>{item.name}</option>)}
            </select>
          </div>
          <details>
            <summary>{t('models.workspace.order')} · {instructions.length}</summary>
            <p>{t('models.workspace.condition')}</p>
            {instructions.slice(0,12).map((text,index) => {
              const shift = (to: number) => {
                const copy = [...instructions]
                copy.splice(index,1)
                copy.splice(to,0,text)
                setSteps(copy.join('\n'))
              }
              return <div key={index} className="workflow-row">
                <span>{index+1}. {text}</span>
                <div className="library-tools">
                  <button className="btn btn--secondary btn--sm" disabled={busy || !index}
                    aria-label={t('models.workspace.higher') + ' ' + (index+1)} onClick={() => shift(index-1)}>↑</button>
                  <button className="btn btn--secondary btn--sm" disabled={busy || index === instructions.length-1}
                    aria-label={t('models.workspace.lower') + ' ' + (index+1)} onClick={() => shift(index+1)}>↓</button>
                  <button className="btn btn--secondary btn--sm" disabled={busy || instructions.length >= 12}
                    onClick={() => { const copy = [...instructions]; copy.splice(index,0,text); setSteps(copy.join('\n')) }}>
                    {t('models.workspace.duplicate')}</button>
                  <button className="btn btn--ghost btn--sm" disabled={busy}
                    onClick={() => setSteps(instructions.filter((_,i) => i !== index).join('\n'))}>{t('models.library.remove')}</button>
                </div>
              </div>
            })}
          </details>
          <label>{t('models.workspace.steps')}
            <textarea rows={tab==='overview'?4:6} disabled={busy} value={steps} onChange={e => setSteps(e.target.value)} />
          </label>
          <div className="library-tools">
            <input type="search" value={name} disabled={busy} placeholder={t('models.workspace.name')}
              aria-label={t('models.workspace.name')} onChange={e => setName(e.target.value)} />
            <button data-near="workflow" className="btn btn--secondary btn--sm" disabled={busy || !name.trim() || !steps.trim()}
              onClick={keepWorkflow}>
              {t('models.workspace.save')}
            </button>
            {saved.some(item => item.name === name) && <button className="btn btn--ghost btn--sm"
              onClick={dropWorkflow}>{t('models.library.remove')}</button>}
          </div>
          <div className="library-tools">
            <label><input type="checkbox" disabled={busy} checked={expert} onChange={event => {
              setExpert(event.target.checked)
              if (!event.target.checked) { setProfile('normal'); setKnowledge(false) }
              localStorage.setItem('studio.expert', String(event.target.checked))
            }} /> {t('models.workspace.expert')}</label>
            {expert && <>
              <label>{t('models.workspace.profile')} <select value={profile} disabled={busy} onChange={event => setProfile(event.target.value)}>
                {(['normal','praezise','kreativ'] as const).map(key => <option value={key} key={key}>{t(`models.workspace.${key}`)}</option>)}
              </select></label>
              <label><input type="checkbox" disabled={busy} checked={knowledge} onChange={e => setKnowledge(e.target.checked)} /> {t('models.workspace.allowKnowledge')}</label>
            </>}
          </div>
          {knowledge && <Collections value={foldersForSearch} change={setFoldersForSearch} disabled={busy} />}
          <div hidden={tab==='overview'}>
          <ToolWindow title={t('models.workspace.graphTools')} open={open} id="flow" reveal={()=>visit('workflowTab')} run={running}>
          <Crash tool={t('models.workspace.graph')}><FlowEditor models={installed} propose={plan=>{setProposal(plan);requestAnimationFrame(()=>dialog.current?.querySelector<HTMLElement>('.action-preview')?.focus())}} nodes={nodes} set={setNodes} busy={busy} source={source} steps={instructions} onOutput={setSource} profile={profile} perform={perform} material={material} progress={setProgress} blocked={noSteps}/></Crash>
          </ToolWindow>
          {open && <Crash tool={t('models.workspace.schedules')}><Automations nodes={nodes} busy={busy} blocked={off('schedules')} locks={status?.protection?.mode==='enterprise'} spec={{name, text: source, steps: instructions, profile, knowledge, folders: knowledge ? foldersForSearch : undefined}} /></Crash>}
          </div>
          {canSwitch && <section>
            <label>{t(tab==='overview'?'models.workspace.chooseStepModel':'models.workspace.chooseModel')} <select value={choice} disabled={busy} onChange={e => setChoice(e.target.value as Choice)}>
              <option value="manual">{t('models.workspace.manualModel')}</option>
              <option value="auto">{t('models.workspace.automatic')}</option>
              <option value="speed">{t('models.workspace.speedPreset')}</option>
              <option value="quality">{t('models.workspace.qualityPreset')}</option>
            </select></label>
            {choice !== 'manual' && <><p>{t('models.workspace.routingHint')}</p>
              <strong>{picked ? picked.name + ' · ' + picked.variant : t('models.workspace.currentModel')}</strong></>}
          </section>}
          {!!measurements.length && <details hidden={tab==='overview'}>
            <summary>{t('models.workspace.measured')}</summary>
            <p>{t('models.workspace.metricHint')}</p>
            {installed.map(m => {
              const cost = estimate(m.id, measurements)
              return cost && <p key={m.id}>{m.name} {m.variant} · {formatNumber(cost)} s</p>
            })}
            <button disabled={busy} className="btn btn--secondary btn--sm" onClick={() => {
              clearTimings(); void reload()
            }}>{t('models.workspace.resetMetrics')}</button>
          </details>}
          {canSwitch && choice === 'manual' && <details>
            <summary>{t('models.library.compare')} · {selection.length}</summary>
            <p>{t('models.workspace.switch')}</p>
            <fieldset disabled={busy} className="layer-tools">
              {installed.map(model => <label key={model.id}>
                <input type="checkbox" checked={selection.includes(model.id)} onChange={event => {
                  setSelection(event.target.checked ? [...selection, model.id] : selection.filter(id => id !== model.id))
                }} /> {model.name} · {model.variant}
              </label>)}
              <button className="btn btn--secondary btn--sm" onClick={() => {
                const best = installed.find(model => model.recommended) ?? installed.find(model => model.fit?.fit === 'good')
                setSelection(best ? [best.id] : [])
              }}>{t('models.badge.recommended')}</button>
            </fieldset>
          </details>}
          <details hidden={tab==='overview'}>
            <summary>{t('models.workspace.agent')}</summary>
            <p>{noSteps || t('models.workspace.agentHint')}</p>
            <details>
              <summary>{t('models.workspace.batch')}</summary>
              <p>{t('models.workspace.batchHelp')}</p>
              <label>{t('models.workspace.infer')}
                <textarea disabled={busy} maxLength={4000} value={instruction} onChange={e=>editInstruction(e.target.value)}/>
              </label>
              <FileField label={t('models.workspace.batch')} accept=".txt,.json,.css,.md,.csv,.ts,.js,.py" multiple files={[]}
                disabled={busy || !!noSteps || !instruction.trim()} onFiles={chosen=>void perform(signal=>transform(chosen,signal))}/>
              {files.length>0 && <label>{t('models.workspace.fileFormat')} <select value={format} onChange={e=>setFormat(e.target.value)}>
                {['txt','md','json','csv'].map(ext=><option key={ext}>{ext}</option>)}
              </select></label>}
              {files.map((f,i)=><details key={i}>
                <summary>{f.name}</summary>
                <DiffView before={f.before} after={f.after} label={f.name}/>
                {f.cut && <><p className="result-cut">{t('work.cut.note')}</p>
                  <button className="btn btn--primary btn--sm" disabled={busy} onClick={()=>void perform(async signal=>{
                    const answer=await runStep(f.cut!,signal,f.after)
                    setFiles(old=>old.map(row=>row===f?{...row,after:answer.text,cut:answer.truncated?f.cut:undefined}:row))
                  })}>{t('work.cut.go')}</button></>}
                <textarea value={f.after} aria-label={t('models.workspace.preview')} onChange={e=>setFiles(files.map(row=>row===f?{...row,after:e.target.value,cut:undefined,edited:true}:row))}/>
                <button className="btn btn--secondary" disabled={busy} onClick={()=>{
                  if(format==='json'){try{JSON.parse(f.after)}catch{setError(t('work.error.json'));return}}
                  downloadText(f.name+'.studio.'+format,f.after,'text/plain')
                  setFiles(old=>old.map(row=>row===f?{...row,edited:false}:row))
                }}>{t('models.workspace.saveCopy')} · {format}</button>
              </details>)}
              {files.length>0 && <button className="btn btn--ghost" disabled={busy} onClick={()=>setFiles([])}>{t('models.workspace.dismiss')}</button>}
            </details>
            <details>
              <summary>{t('models.workspace.agentNotes')}</summary>
              <textarea aria-label={t('models.workspace.agentNotes')} value={memory} maxLength={4000} disabled={busy}
                onChange={e=>{setShare(false);setMemory(e.target.value);setDraft('work.notes',e.target.value)}}/>
              <div className="library-tools">
                <button className="btn btn--secondary" disabled={busy} onClick={()=>{localStorage.setItem('studio.agentNotes',memory);setDraft('work.notes','')}}>{t('models.workspace.saveNotes')}</button>
                <button className="btn btn--ghost" disabled={busy} onClick={dropNotes}>{t('models.library.remove')}</button>
              </div>
            </details>
            <details>
              <summary data-near="fact">{t('models.workspace.facts')} · {shared.length} / {Object.keys(facts).length}</summary>
              <fieldset disabled={busy}>
                <input aria-label={t('models.workspace.topic')} placeholder={t('models.workspace.topic')} maxLength={80} value={topic} onChange={e=>label(e.target.value)}/>
                <textarea aria-label={t('models.workspace.currentNotes')} placeholder={t('models.workspace.currentNotes')} maxLength={2000} value={note} onChange={e=>write(e.target.value)}/>
                <button className="btn btn--secondary btn--sm" disabled={!topic.trim()||!note.trim()||Object.keys(facts).length>=40||Object.hasOwn(facts,topic.trim())}
                  onClick={()=>remember({...facts,[topic.trim()]:note})}>{t('models.workspace.rememberFact')}</button>
                {Object.entries(facts).map(([key,text])=><article key={key}>
                  <strong>{key}</strong><pre>{text}</pre>
                  <label><input type="checkbox" checked={shared.includes(key)} disabled={!shared.includes(key)&&shared.length>=2}
                    onChange={e=>include(e.target.checked?[...shared,key]:shared.filter(k=>k!==key))}/>{t('models.workspace.shareTopic')}</label>
                  <button className="btn btn--ghost btn--sm" onClick={()=>dropFact(key)}>{t('models.library.remove')}</button>
                </article>)}
              </fieldset>
            </details>
            <label><input disabled={busy || !memory} type="checkbox" checked={share} onChange={e=>setShare(e.target.checked)}/> {t('models.workspace.shareNotes')}</label>
            <textarea rows={3} disabled={busy} maxLength={4000} value={goal}
              aria-label={t('models.workspace.goal')} placeholder={t('models.workspace.goal')}
              onChange={event => { setGoal(event.target.value); setProposal(undefined) }} />
            <div className="library-tools agent-option">
              <label>{t('agent.folder.rounds')} <select value={agentRounds} disabled={busy} aria-describedby="agent-rounds" onChange={e=>setAgentRounds(Number(e.target.value))}>
                {[1,2,3,4,5].map(n=><option key={n} value={n}>{n}</option>)}</select></label>
              <p id="agent-rounds">{t('agent.folder.roundsHint')}</p>
            </div>
            <button className="btn btn--secondary" disabled={busy || !!noSteps || !goal.trim() || source.length > 100000}
              onClick={() => void perform(signal => run(signal, true), true)}>{t('models.workspace.runAgent')}</button>
          </details>
          <p>{noSteps || t('models.workspace.limit')}</p>
          <div className="library-tools workspace-run">
            {controller ? <button className="btn btn--secondary" onClick={() => controller.abort()}>{t('models.workspace.cancel')}</button> :
              <button className="btn btn--primary" disabled={!!noSteps || !source.trim() || source.length > 100000 || !instructions.length ||
                instructions.length > 12 || instructions.some(s => s.length > 4000)} onClick={() => void perform(run, true)}>
                {t('models.workspace.go')}
              </button>}
          </div>
        </section>
        {(tab==='overview'||tab==='workflowTab') && dock!=='stackDock' && <div className="workspace-divider" role="separator" tabIndex={0}
          aria-orientation="vertical" aria-label={t('models.workspace.split')} title={t('models.workspace.splitHint')}
          aria-valuemin={36} aria-valuemax={64} aria-valuenow={split} aria-valuetext={`${split} %`}
          onPointerDown={e=>{if(e.button===0){e.preventDefault();e.currentTarget.focus({preventScroll:true});e.currentTarget.setPointerCapture(e.pointerId)}}}
          onPointerMove={e=>{
            if(!e.currentTarget.hasPointerCapture(e.pointerId))return
            const box=e.currentTarget.parentElement!.getBoundingClientRect()
            const at=(e.clientX-box.left)/box.width*100
            resize(dock==='rightDock'?100-at:at)
          }}
          onDoubleClick={()=>resize(50)}
          onKeyDown={e=>{
            const step={ArrowLeft:-2,ArrowRight:2}[e.key], grow=dock==='rightDock'?-1:1
            const next=step?split+step*grow:e.key==='Home'?36:e.key==='End'?64:undefined
            if(next===undefined)return
            e.preventDefault();resize(next)
          }}/>}
      </div>
      {proposal && <section className="action-preview" tabIndex={-1}>
        <p>{t('models.workspace.flowReview')}</p>
        <pre>{proposal.value}</pre>
        {(proposal.action==='video' && canRender(status) || proposal.action==='speech' && !!voices.length) &&
          <ApprovedOutput key={proposal.action+proposal.value} video={proposal.action==='video'} text={proposal.value}
            voices={voices} perform={perform} progress={setProgress} deliver={blob=>{deliver(blob);setProposal(undefined)}} busy={busy}/>}
        <button className="btn btn--primary" disabled={busy || proposal.action === 'draft' && !!off('image')} onClick={() => void perform(async () => {
          if (proposal.action === 'video' || proposal.action === 'speech') {
            setSource(proposal.value)
            setTab(proposal.action === 'video' ? 'visualTab' : 'soundTab')
            dialog.current?.scrollTo(0,0)
          }
          if (proposal.action === 'export') downloadText('Studio.txt', proposal.value, 'text/plain')
          if (proposal.action === 'draft') {
            const job = await api.createJob({ prompt: proposal.value, preset: 'entwurf', width: 1216, height: 896 })
            setResults(old => [...old, { model: '', label: job.sheet, text: job.prompt }])
          }
          // only now: after an error the proposal is still there
          setProposal(undefined)
        })}>{proposal.action === 'video' ? t('models.workspace.toVideo') : proposal.action === 'speech' ? t('models.workspace.toSpeech') : proposal.action === 'draft' ? t('models.workspace.approveImage') : t('models.workspace.approveExport')}</button>
        {proposal.action === 'draft' && off('image') && <p>{off('image')}</p>}
        <button className="btn btn--ghost" onClick={() => setProposal(undefined)}>{t('models.workspace.dismiss')}</button>
      </section>}
      {produced && mediaUrl && open && <section className="generated-output">
        {produced.type.startsWith('video/')?<video controls src={mediaUrl} className="timeline-view"/>:<audio controls src={mediaUrl}/>}
        <div className="library-tools">
          <ToTimeline blob={produced} disabled={busy}/>
          <a className="btn btn--secondary" href={mediaUrl} download={produced.type.startsWith('video/')?'Studio.mp4':'Studio.wav'}>{t('models.workspace.download')}</a>
          <button className="btn btn--ghost" onClick={()=>{deliver(undefined);display('')}}>{t('models.workspace.dismiss')}</button>
        </div>
      </section>}
      <Crash tool={t('models.workspace.output')}><WorkResults cards={results} busy={busy} use={setSource} resume={resume}/></Crash>
    </dialog>, document.body)}
  </>
}
