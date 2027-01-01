import { ApprovedOutput } from './ApprovedOutput'
import { AreaTabs } from './AreaTabs'
import { LostFilms } from './LostFilms'
import { ToolChoice } from './ToolChoice'
import { Go, ToolHead } from './ToolPane'
import { ToolWindow, type Where } from './ToolWindow'
import { SongStudio } from './SongStudio'
import { Guided } from './Guided'
import { keepGraph, openGraph } from '../lib/flow'
import { setDraft, useDraft } from '../lib/drafts'
import { Crash } from './Crash'
import { FlowEditor } from './FlowEditor'
import { FlowWords } from './FlowNodes'
import { Timeline } from './Timeline'
import { Composer } from './Composer'
import { NewSchedule, ScheduleCards, useSchedules } from './Automations'
import type { ScheduleTools } from './ScheduleEdit'
import { newSchedule, ScheduleSource } from './ScheduleForm'
import { SHOW_RESULT_EVENT, useScheduleNotices } from '../lib/schedules'
import { CompareSettings, RenderModels, ToTimeline } from './Creative'
import { OPEN_IMAGE_EVENT, openImage } from './BigIdeas'
import { agent, OBSERVED_CHARS, PLAN_CHARS, type Plan } from '../lib/agent'
import { runStep, withPassages } from '../lib/step'
import { toolBlocked } from '../lib/policy'
import { formatJson } from '../lib/jsonFormat'
import { WorkResults, type Card } from './WorkResults'
import { keepResults, KEPT_TOOLS, lastResults, type Made } from '../lib/results'
import { useUndoable } from '../lib/undoable'
import { CompareTexts } from './CompareTexts'
import { LearnArea } from './LearnArea'
import { CodeArea } from './CodeArea'
import { FolderAgent, useAgentNotices, wantAgent } from './FolderAgent'
import { OPEN_AGENT_EVENT } from '../api/agent'
import { OPEN_AREA_EVENT, type WorkArea } from '../state/area'
import { ModelsButton } from './ModelsButton'
import { BatchFiles } from './BatchFiles'
import { ColumnDivider } from './ColumnDivider'
import { GoalAgent, type GoalRun } from './GoalAgent'
import { StepsEditor } from './StepsEditor'
import { StepSettings, type StepOptions } from './StepSettings'
import { MAX_STEPS, readStep } from './StepList'
import { ReadAloud, SplitMusic, SYSTEM_VOICE, Talk, Transcribe, type Recognition, type Voices } from './SoundTools'
import { WorkspaceGuide } from './WorkspaceGuide'
import { WorkspaceOverview } from './WorkspaceOverview'
import { DOCKS, WorkspaceView, type Dock } from './WorkspaceView'
import { WorkText, type Put } from './WorkText'
import { IconButton, Segmented, useToastHost } from './ui'
import { useModelList } from '../state/models'
import { converse } from '../lib/conversation'
import { useLocalVoice } from './Speech'
import { LayerEditor } from './LayerEditor'
import { keepPage } from '../lib/history'
import { pressed } from '../lib/shortcuts'
import { useNameWithKeys } from './ShortcutKeys'
import { useEffect, useEffectEvent, useRef, useState } from 'react'
import { createPortal, flushSync } from 'react-dom'
import { CircleHelp, PanelsTopLeft, X } from 'lucide-react'
import { chooseChat, recordTiming, timings } from '../lib/modelChoice'
import type { Model } from '../api/models'
import { api } from '../api/client'
import { formatNumber, getLang, useT } from '../i18n'
import { downloadText } from '../lib/chatExport'
import { canRender, featureReason } from '../lib/platform'
import { fileKind, inPlace, textOf, writeDown } from '../lib/readFiles'
import type { Encoding } from '../lib/textFile'
import { openVideo } from '../state/videos'
import { useWorkspaceAddress } from '../lib/workspaceAddress'
import { areaOf, FIRST, openTool, TABS, toolFor, WORKSPACE_TOOL_EVENT, type Area, type Tab, type Tool } from '../lib/workspaceTools'
import { errorText, useStudio } from '../state/studio'
import './workspace.css'

/** What takes less than this (ms) is seen without a message about it. */
const AT_ONCE = 700

/** How the window is arranged, for the next time. */
function remember(what: 'split' | 'expert' | 'dock' | 'wide', value: string | number | boolean) {
  try { localStorage.setItem(`studio.${what}`, String(value)) } catch { /* only this window remembers it then */ }
}

export function Workspace() {
  const t = useT()
  const withKeys = useNameWithKeys()
  const { status } = useStudio()
  const dialog = useRef<HTMLDialogElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)

  /* Where the person is */
  const [tab, setTab] = useState<Tab>('overview')
  const [chosen, choose] = useState<Record<Area, Tool>>(FIRST)
  const [dock, setDock] = useState<Dock>(() => DOCKS.find(d => d === localStorage.getItem('studio.dock')) ?? 'leftDock')
  const [wide, setWide] = useState(() => localStorage.getItem('studio.wide') === 'true')
  const [guide, setGuide] = useState(false)
  const [expert, setExpert] = useState(() => localStorage.getItem('studio.expert') === 'true')
  const [split, setSplit] = useState(() => Math.min(64, Math.max(36, Number(localStorage.getItem('studio.split')) || 50)))
  /** Where the tools stand that can leave their place. */
  const [places, setPlaces] = useState<Partial<Record<Tool, Where>>>({})
  const inWindow = (id?: Tool) => !!id && places[id] === 'window'
  const apart = Object.values(places).includes('window')
  /** The width of the first column in percent; every way of changing it ends here. */
  function resize(percent: number) {
    const next = Math.min(64, Math.max(36, Math.round(percent)))
    setSplit(next)
    remember('split', next)
  }
  function unfold(open: boolean) {
    setExpert(open)
    remember('expert', open)
  }
  const [open, setOpen] = useState(false)
  // Tools with unsaved work are built at the first opening and stay: closing the window loses nothing
  const [opened, setOpened] = useState(false)
  const toolsReady = open || opened
  useToastHost(dialog, open)

  const off = (name: Parameters<typeof toolBlocked>[1]) => {
    const key = toolBlocked(status, name)
    return key && t(key)
  }

  /* What the tools work with */
  const { list, reload } = useModelList(open || apart)
  const installed = list?.models.filter(m => m.roles.includes('chat') && m.verified && m.supported &&
    !m.retired && m.state === 'installed' && m.requires.every(r => r.installed)) ?? []
  const available = list?.models.filter(m => m.verified && m.supported && !m.retired && m.compatibility?.level !== 'incompatible' && (!m.license.requires_acceptance || m.license.accepted) && m.state === 'installed') ?? []
  /** The name of a model as the chat shows it. */
  const nameOf = (id: string) => list?.models.find(m => m.id === id)?.name ?? id
  const songModel = available.find(m => m.backend === 'acestep')
  /** Tools this computer cannot run at all are not offered. Songs need a model that Studio does not offer for download at present. */
  const offered = (id: Tool) => id === 'song' ? !!songModel : id === 'convert' ? canRender(status) || available.some(m => ['wav2lip-96', 'realesrgan'].includes(m.id))
    : id === 'render' || id === 'clip' || id === 'compare' ? canRender(status) : true
  // a layout from another time can name a tool that is not here now
  const tool = tab === 'overview' ? undefined : offered(chosen[tab]) ? chosen[tab] : FIRST[tab]
  const [source, setSource] = useDraft('work.input')
  const undoable = useUndoable()
  /** A result takes the place of the input. What stood there can come back, in front of what was written since. */
  function takeAsInput(text: string) {
    const before = source
    setSource(text)
    if (before.trim() && before !== text) undoable('replaced', t('work.input.text'), () => setSource(now => now === text || !now ? before : `${before}\n\n${now}`))
  }
  const [customSteps, keepSteps] = useDraft('work.steps')
  // the example stands there until the first change, not again in a field somebody has just emptied
  const [ownSteps, own] = useState(false)
  const example = !customSteps && !ownSteps
  const steps = customSteps || (ownSteps ? '' : t('models.workspace.example'))
  const setSteps = (next: string) => { own(true); keepSteps(next) }
  const instructions = steps.split('\n').map(s => s.trim()).filter(Boolean)
  const [options, setOptions] = useState<StepOptions>({ profile: 'normal', knowledge: false, choice: 'manual', selection: [], rounds: 3 })
  const { profile, knowledge, folders, choice, selection } = options
  const [nodes, setNodes] = useState(openGraph)
  useEffect(() => keepGraph(nodes), [nodes])
  const [plan, setPlan] = useState(newSchedule)
  const [planGraph, setPlanGraph] = useState(false)
  const noSchedules = off('schedules')
  const schedules = useSchedules(open && tool === 'schedule' && !noSchedules)

  /* Voices and speech recognition */
  const systemVoice = useLocalVoice()
  const [pinned, selectPinned] = useState('')
  const [pickedVoice, pickVoice] = useState('')
  const [stemsId, chooseStems] = useState('')
  const [speed, setSpeed] = useState(1)
  const [count, setCount] = useState(0)
  const [asr, setASR] = useState('')
  const [speakers, setSpeakers] = useState(false)
  const stemModels = available.filter(m => m.role === 'music')
  const stemModel = stemModels.find(m => m.id === stemsId) || stemModels[0]
  const speech = available.filter(m => m.role === 'tts')
  const neural = available.some(m => m.role === 'diarization')
  const recognizers = available.filter(m => m.role === 'asr')
  const cpu = recognizers.find(m => m.id === asr)?.id ?? (status?.diktat?.available ? '' : recognizers[0]?.id || '')
  const canTranscribe = !!status?.diktat?.available || !!cpu
  // A Piper voice can also write a file, so it comes first when it speaks the language of the interface
  const language = new Intl.DisplayNames([getLang()], { type: 'language' }).of(getLang())!
  const native = speech.find(v => v.name.includes(language))
  const piper = pickedVoice === SYSTEM_VOICE && systemVoice ? undefined
    : (speech.find(m => m.id === pickedVoice) ?? native ?? (systemVoice ? undefined : speech[0]))?.id
  const voice = piper || systemVoice
  const voices: Voices = { models: speech, chosen: piper, system: systemVoice, pick: pickVoice, speed, setSpeed }
  const recognition: Recognition = { models: recognizers, chosen: cpu, own: status?.diktat?.available ? status.diktat.model : '', pick: setASR, ready: canTranscribe, speakers, setSpeakers, detects: neural, count, setCount }

  /** Opens an area, or one tool in it. */
  function show(next: Tab, wanted?: Tool) {
    // a message about the last tool makes no sense at another one
    if (!busy && (next !== tab || wanted && wanted !== tool)) { setError(''); setNotice(''); setGuessed([]); finish('') }
    if (wanted && next !== 'overview') choose(old => ({ ...old, [next]: wanted }))
    setTab(next)
  }
  /** The same from a place that is gone afterwards: the focus goes on to what is open now. */
  function visit(next: Tab, wanted?: Tool) {
    show(next, wanted)
    requestAnimationFrame(() => {
      dialog.current?.scrollTo(0, 0)
      const now = dialog.current?.querySelector<HTMLButtonElement>('.work-area:not([hidden]) .tool-choice [aria-pressed=true]') ??
        dialog.current?.querySelector<HTMLButtonElement>('.studio-tabs [aria-pressed=true]')
      now?.focus({ preventScroll: true })
    })
  }
  const go = (wanted: Tool) => {
    if (wanted === 'clip') { dialog.current?.close(); openTool('clip') }
    else visit(areaOf(wanted), wanted)
  }
  /** Opens the workspace, or stays in it: from the address, and for a tool that comes back from its own window. */
  function reveal(wanted?: Tool) {
    setOpen(true)
    if (!dialog.current!.open) dialog.current!.showModal()
    visit(wanted ? areaOf(wanted) : 'overview', wanted)
    const at = lookedAt.current
    lookedAt.current = null
    if (at) requestAnimationFrame(() => at.focus())
  }
  /** A picture in the viewer. Closing it opens the workspace again, at the same place. */
  const lookedAt = useRef<HTMLElement>(null)
  function look(id: string, from: HTMLElement) {
    lookedAt.current = dialog.current!.open ? from : null
    openImage(id)
    window.focus() // the tool can stand in a window of its own
  }

  /* Ways in from outside. `launch` stays the one that opens the window. */
  const arrive = useEffectEvent((next: Tab, wanted?: Tool) => show(next, wanted))
  // the viewer belongs to the page below, and so does all it leads to
  const makeWay = useEffectEvent(() => { if (!held) dialog.current?.close() })
  useEffect(() => {
    function launch(event: Event) {
      const model = (event as CustomEvent<Model>).detail
      if (dialog.current?.open) return
      setOpen(true)
      dialog.current?.showModal()
      if (!model) return // from the command palette: just the workspace
      selectPinned(model.id)
      const wanted = toolFor(model), area = areaOf(wanted)
      // at once: what is still hidden cannot take the focus below
      flushSync(() => { setTab(area); choose(old => ({ ...old, [area]: wanted })) })
      if (wanted === 'render') window.dispatchEvent(new CustomEvent('studio:render', { detail: model.render_target }))
      if (model.role === 'music') chooseStems(model.id)
      if (model.role === 'tts') pickVoice(model.id)
      if (model.role === 'asr') setASR(model.id)
      if (model.role === 'diarization') setSpeakers(true)
      dialog.current?.querySelector<HTMLElement>('.work-area:not([hidden]) .tool-choice [aria-pressed=true]')?.focus()
    }
    const enter = (area: Tab, wanted?: Tool) => {
      window.dispatchEvent(new CustomEvent('studio:workspace'))
      flushSync(() => arrive(area, wanted))
      const at = dialog.current?.querySelector<HTMLElement>('.work-area:not([hidden]) .tool-choice [aria-pressed=true]') ?? dialog.current?.querySelector<HTMLElement>('.studio-tabs [aria-pressed=true]')
      at?.focus({ preventScroll: true })
    }
    const cut = () => { arrive('timeline'); dialog.current?.scrollTo(0, 0) }
    // a notice about the result of a schedule was clicked: the list there shows it (Automations.tsx)
    const result = () => enter('workflowTab', 'schedule')
    // one area or one tool, asked for from outside: the start page of the chat, the command palette
    const area = (event: Event) => enter((event as CustomEvent<WorkArea>).detail)
    const one = (event: Event) => { const wanted = (event as CustomEvent<Tool>).detail; enter(areaOf(wanted), wanted) }
    // before the panel's own listener: it reads there what is wanted (FolderAgent.tsx)
    const folder = (event: Event) => { wantAgent((event as CustomEvent<string | undefined>).detail); enter('textTab', 'folder') }
    const picture = () => makeWay()
    const help = () => setGuide(true)
    window.addEventListener('studio:guide', help)
    window.addEventListener(OPEN_IMAGE_EVENT, picture)
    window.addEventListener('studio:clip', cut)
    window.addEventListener('studio:workspace', launch)
    window.addEventListener(SHOW_RESULT_EVENT, result)
    window.addEventListener(OPEN_AREA_EVENT, area)
    window.addEventListener(WORKSPACE_TOOL_EVENT, one)
    window.addEventListener(OPEN_AGENT_EVENT, folder, true)
    return () => {
      window.removeEventListener(OPEN_IMAGE_EVENT, picture)
      window.removeEventListener('studio:guide', help)
      window.removeEventListener('studio:clip', cut)
      window.removeEventListener('studio:workspace', launch)
      window.removeEventListener(SHOW_RESULT_EVENT, result)
      window.removeEventListener(OPEN_AREA_EVENT, area)
      window.removeEventListener(WORKSPACE_TOOL_EVENT, one)
      window.removeEventListener(OPEN_AGENT_EVENT, folder, true)
    }
  }, [])
  useScheduleNotices()
  useAgentNotices()

  /* What runs and what came of it. Every result stands at the tool that made it. */
  const [controller, setController] = useState<AbortController>()
  const [progress, setProgress] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  /** Files that do not say how their letters are stored. */
  const [guessed, setGuessed] = useState<string[]>([])
  const stored = ({ name }: File) => (encoding: Encoding) => { if (encoding === 'windows-1252') setGuessed(old => old.includes(name) ? old : [...old, name]) }
  /** The last task ended well; 'result': it left something below the tool, 'own': in the tool itself. */
  const [done, finish] = useState<'' | 'done' | 'result' | 'own'>('')
  const [ranAt, setRanAt] = useState<Tool>()
  const [talking, setTalking] = useState(false)
  const [made, setMade] = useState(lastResults)
  const { cards: results = [], proposal } = (tool && made[tool]) ?? {}
  /** The tool that runs now: what comes of it belongs there, wherever the person looks meanwhile. */
  const maker = useRef<Tool>('steps')
  const change = (at: Tool, part: (old: Made) => Partial<Made>) => setMade(all => { const old = all[at] ?? { cards: [] }; return { ...all, [at]: { ...old, ...part(old) } } })
  const setResults = (next: Card[] | ((old: Card[]) => Card[])) => change(maker.current, old => ({ cards: typeof next === 'function' ? next(old.cards) : next }))
  const setProposal = (proposal: Plan | undefined, at = maker.current) => change(at, () => ({ proposal }))
  function clearResults(at: Tool) {
    const old = made[at]
    change(at, () => ({ cards: [], proposal: undefined }))
    undoable('gone', t('models.workspace.output'), () => change(at, now => now.cards.length ? {} : { ...old }))
  }
  const kept = useRef(made)
  useEffect(() => {
    for (const id of KEPT_TOOLS) if (made[id] !== kept.current[id]) keepResults(id, made[id])
    kept.current = made
  }, [made])
  const [produced, deliver] = useState<Blob>()
  const [madeBy, setMadeBy] = useState<Tool>()
  const [mediaUrl, display] = useState('')
  useEffect(() => {
    if (!produced) return
    const url = URL.createObjectURL(produced)
    display(url)
    return () => URL.revokeObjectURL(url)
  }, [produced])
  const opener = useRef<HTMLElement | null>(null)
  const stop = useRef<HTMLButtonElement>(null)
  const written = useRef(new Map<Put, Map<string, string[]>>()) // what each recording wrote into a text
  const busy = !!controller
  /** What runs in a window of its own goes on without the workspace. */
  const held = busy && !inWindow(ranAt)
  const message = progress || [done && (done !== 'done' || !notice) ? t('work.done') : '', notice,
    guessed.length ? t('work.texts.guessed', { names: guessed.join(', ') }) : ''].filter(Boolean).join(' ')
  const running = { busy, text: message, error, stop: () => controller?.abort() }
  const fail = (e: unknown) => setError(typeof e === 'string' ? e : errorText(e))

  /** The Back button of the browser. */
  function leave() {
    const box = dialog.current!
    // what lies on top is closed first, as Escape does it
    const above = [...document.querySelectorAll('dialog')].filter(d => d.open && box.compareDocumentPosition(d) & Node.DOCUMENT_POSITION_FOLLOWING).at(-1)
    if (above) {
      if (above.dispatchEvent(new Event('cancel', { cancelable: true }))) above.close()
      return false
    }
    if (held && !window.confirm(t('creative.stopAsk'))) return false
    box.close()
    return true
  }
  useWorkspaceAddress(open, tool, reveal, leave)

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
  useEffect(() => {
    if (!talking || !controller) return
    const hide = () => { if (document.hidden) { setNotice(t('work.talk.hidden')); controller.abort() } }
    document.addEventListener('visibilitychange', hide)
    return () => { document.removeEventListener('visibilitychange', hide); controller.abort() }
  }, [talking, controller, t])

  const canSwitch = !!list?.active.chat && installed.length > 1
  const measured = open || apart ? timings() : []
  const economical = status?.betrieb?.power.source === 'akku' || ['kritisch', 'erhoeht'].includes(status?.betrieb?.memory.pressure ?? '')
  const pick = ({ choice }: StepOptions, complex: boolean) => canSwitch ? chooseChat(installed, choice === 'auto' && economical ? 'speed' : choice, complex, measured) : undefined
  const picked = pick(options, knowledge || instructions.length > 1 || source.length > 2000 || tab === 'workflowTab' && chosen.workflowTab === 'schedule' && plan.fresh)

  const noSteps = off('workflows'), noVision = off('vision'), noAudio = off('audio')
  /** No chat model yet: the Models page can change that (`canInstall`), unless the IT policy approves none. */
  const chat = status?.features?.chat
  const noChat = noSteps || (chat?.reason !== 'model_missing' && chat?.reason !== 'not_approved') ? null : chat.detail || featureReason(status?.features, 'chat')
  const canInstall = !noSteps && chat?.reason === 'model_missing'
  /** Why a tool that needs the chat model cannot run, with the way out. */
  const needsChat = noSteps || noChat && <>{noChat} {canInstall && <ModelsButton purpose="chat" />}</>

  /** Tools that wait for a model say so in the list already. */
  const needs = (id: Tool) => !!list && ({
    steps: canInstall, goal: canInstall, batch: canInstall, graph: canInstall, learn: canInstall, folder: canInstall,
    speak: !voice, transcribe: !canTranscribe, talk: !voice || !canTranscribe || canInstall, split: !stemModel,
  } as Partial<Record<Tool, boolean>>)[id] === true

  /** `at`: a tool in its own window is not always the one that is open here. */
  async function perform(task: (signal: AbortSignal) => Promise<void>, result: boolean | 'own' | 'goes on' = false, at = tool) {
    const current = new AbortController()
    opener.current = document.activeElement as HTMLElement | null
    setController(current)
    setError('')
    setNotice('')
    setGuessed([])
    finish('')
    setRanAt(at)
    if (result === true && at) maker.current = at
    // Speech, vocals and songs take minutes and have no steps of their own to show
    setProgress(t('creative.tool.running'))
    const began = Date.now()
    try {
      await task(current.signal)
      // what was there at once, like an opened file, needs no message
      if (!current.signal.aborted) finish(result === 'goes on' ? '' : result === 'own' ? 'own' : result ? 'result' : Date.now() - began > AT_ONCE ? 'done' : '')
    } catch (e) {
      if (!current.signal.aborted) setError(errorText(e))
    } finally {
      setController(undefined)
      setProgress('')
    }
  }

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

  async function pursue(signal: AbortSignal, { goal, memory }: GoalRun, model?: Model) {
    const { rounds } = options
    setResults([])
    setProposal(undefined)
    let n = 0
    if (source.length > PLAN_CHARS) setNotice(t('work.agent.source', { chars: formatNumber(PLAN_CHARS) }))
    const result = await agent(goal, source, signal, (item, done) => {
      if (!done) {
        return setProgress(t('models.workspace.step') + ' ' + (++n) + ' · ' + t(`models.workspace.tool_${item.action}`))
      }
      const shortened = done.text.length > OBSERVED_CHARS
      const what = t(`models.workspace.tool_${item.action}`)
      setResults(old => [...old, { model: '', label: what, part: true, text: done.shown ?? done.text, lines: done.lines,
        title: item.action === 'find' ? t('work.agent.searched', { what: item.value }) : item.action === 'knowledge' ? t('work.agent.searchedFolders', { what: item.value })
          : ['math', 'lookup', 'write'].includes(item.action) ? `${what}: ${item.value}` : what,
        note: shortened ? t('work.agent.shortened', { chars: formatNumber(OBSERVED_CHARS) }) : undefined,
        truncated: !!done.cut, step: done.cut?.step }])
    }, t('models.workspace.agentError'), { knowledge, folders, model: model?.id, rounds, memory,
      checked: (round, verdict, answer) => {
        if (!verdict) setProgress(t('agent.text.checking', { n: round, total: rounds }))
        // an answer that was not enough stays to be read, with the reason
        else setResults(old => [...old, { model: '', part: true, label: '', title: t('agent.text.round', { n: round }),
          text: answer!.text, note: t('agent.text.again', { reason: verdict.reason }) }])
      } })
    signal.throwIfAborted()
    const note = result.check && (result.check.reached === null ? t('agent.text.unsure')
      : t(result.check.reached ? 'agent.text.reached' : 'agent.text.missing', { reason: result.check.reason })).trim()
    if (['draft', 'export', 'video', 'speech'].includes(result.action)) { setProposal({ action: result.action, value: result.value }); if (note) setNotice(note) }
    else setResults(old => [...old, { text: result.value, model: '', label: t('models.workspace.agent'), title: '', note, truncated: !!result.cut, step: result.cut?.step }])
  }

  /** The input, with matching passages from the shared folders when the person allowed it. */
  async function material() {
    if (!knowledge) return source
    const { treffer } = await api.probeKnowledge(source.slice(0, 1000), folders)
    const { text, used } = withPassages(source, treffer)
    setNotice(used.length ? t('work.sources.used', { count: used.length, files: [...new Set(used)].join(', ') }) : t(treffer.length ? 'work.sources.noRoom' : 'work.sources.none'))
    return text
  }

  async function run(signal: AbortSignal) {
    setResults([])
    setProposal(undefined)
    const models = picked ? [picked] : choice !== 'manual' ? [] : installed.filter(model => selection.includes(model.id))
    const text = await material()
    if (models.length < 2) return runSteps(signal, text, instructions, models[0])
    for (const model of models) {
      const group = model.name + ' · ' + model.variant
      try { await runSteps(signal, text, instructions, model, { group }) }
      catch (e) {
        signal.throwIfAborted()
        // one model that cannot run must not cost the results of the others
        setResults(old => [...old, { model: model.id, label: group, group, text: '', error: errorText(e) }])
      }
    }
  }

  /** Each step works on the result of the one before. A cut-off answer stops here; its card keeps the rest.
   *  `cut`: the card to go on with. Its whole run keeps the style it began with. */
  async function runSteps(signal: AbortSignal, input: string, todo: string[], model?: { id: string }, { group, cut, title }: { group?: string; cut?: Card; title?: string } = {}) {
    let text = input
    for (const [index, instruction] of todo.entries()) {
      signal.throwIfAborted()
      setProgress([group, t('work.running', { n: index + 1, total: todo.length }), title ?? readStep(instruction).text].filter(Boolean).join(' · '))
      const start = performance.now()
      const step = { instruction, text, profile: cut?.step?.profile ?? profile, ...(model && { model: model.id }) }
      const result = await runStep(step, signal, index ? '' : cut?.text)
      if (result.skipped) {
        // nothing was made here: a line says why, and the next step works with the same text
        const { word, not } = readStep(instruction)
        setResults(old => [...old, { ...result, label: result.model, group, text: '', task: t(not ? 'work.only.found' : 'work.only.missing', { word: word.trim() }) }])
        continue
      }
      recordTiming(result.model, result.stats?.tokens_per_second, result.stats?.first_token_seconds)
      const label = (group || nameOf(result.model)) + ' · ' + formatNumber((performance.now() - start) / 1000, { maximumFractionDigits: 1 }) + ' s'
      const card: Card = { ...result, label, task: readStep(instruction).text, title, group, ...(result.truncated && { step, rest: todo.slice(index) }) }
      setResults(old => cut && !index ? old.map(item => item === cut ? card : item) : [...old, card])
      if (result.truncated) return
      text = result.text
    }
  }
  const resume = (card: Card) => void perform(signal => runSteps(signal, card.step!.text, card.rest ?? [card.step!.instruction],
    card.step!.model ? { id: card.step!.model } : undefined, { group: card.group, cut: card, title: card.title }), true)

  /** Reads the files one after another into a text. One that cannot be read does not cost the others: it is named with the reason. */
  function take(files: File[], put: Put, { named = false } = {}) {
    const refused: string[] = []
    const name = (file: File, reason: string) => refused.push(files.length > 1 ? file.name + ': ' + reason : reason)
    const refuse = (file: File) => {
      const kind = fileKind(file)
      if (kind === 'audio') return noAudio || !canTranscribe && t('creative.drop.noSpeechModel')
      return kind === 'picture' ? noVision : kind === 'other' && t('creative.drop.type')
    }
    const good = files.filter(file => {
      const reason = refuse(file)
      if (reason) name(file, reason)
      return !reason
    })
    if (!good.length) return setError(refused.join(' '))
    const append = (...parts: string[]) => put(now => [now, ...parts].filter(Boolean).join('\n\n'))
    void perform(async signal => {
      for (const file of good) {
        signal.throwIfAborted()
        // the same recording again, after an error or with other settings: once it is complete, it takes the place of the last time
        const recordings = written.current.get(put) ?? new Map<string, string[]>()
        written.current.set(put, recordings)
        const recording = [file.name, file.size, file.lastModified].join(), earlier = recordings.get(recording) ?? []
        // whose words these are: in every recording the first person is "Speaker 1"
        let begun = named || good.length > 1 || earlier.some(words => words.startsWith(file.name + '\n\n')) ? file.name : ''
        let first = true
        const add = (text: string) => {
          append(first ? begun : '', text)
          first = false
          begun = [begun, text].filter(Boolean).join('\n\n')
          recordings.set(recording, [...earlier, begun])
        }
        try {
          if (fileKind(file) === 'audio') {
            await writeDown(file, { recognizer: cpu, speakers: speakers && { model: neural, count }, signal, progress: setProgress, add })
            put(now => inPlace(now, begun, earlier))
            recordings.set(recording, [begun])
          } else {
            setProgress(file.name)
            const text = await textOf(file, noVision, signal, undefined, stored(file))
            if (!signal.aborted) append(named ? file.name : '', text)
          }
        } catch (e) {
          signal.throwIfAborted()
          name(file, errorText(e))
        }
      }
      if (refused.length) throw Error(refused.join(' '))
    })
  }
  /** Documents for the comparison and for learning are read whole, up to 8 MB of text. */
  async function readText(file: File) {
    setError('')
    if (fileKind(file) === 'audio') throw Error(t('work.texts.kinds'))
    return textOf(file, noVision, undefined, 8_000_000, stored(file))
  }

  // also while a tool works or the window is closed: a dictation that is still running ends by itself and is written down
  const listen = !noAudio
  const why = needsChat || !source.trim() && t('work.steps.needText') || source.length > 100_000 && t('work.steps.longText') ||
    (!instructions.length || instructions.some(s => !readStep(s).text.trim())) && t('work.steps.needStep') || instructions.length > MAX_STEPS && t('work.steps.tooMany') || instructions.some(s => s.length > 4000) && t('work.steps.tooLong')
  const flows = tab === 'workflowTab', flow = chosen.workflowTab, planning = flow === 'schedule'
  const shared = { open: expert, onToggle: unfold, busy, installed, canSwitch, measured, refresh: () => void reload() }
  const settings = <StepSettings {...shared} options={options} change={part => setOptions(old => ({ ...old, ...part }))} picked={picked}
    checks={flow === 'goal'} compares={flow === 'steps'} searches={flow !== 'batch'} planned={planning} />
  const lent: ScheduleTools = { files: status?.protection?.mode !== 'enterprise', listen, nameOf, take: (files, put) => take(files, put, { named: true }),
    installed: id => !list || installed.some(m => m.id === id), pick: (options, complex) => pick(options, complex)?.id,
    settings: (options, change, { model, kept }) => <StepSettings {...shared} options={options} change={change} picked={installed.find(m => m.id === model)} kept={kept && nameOf(kept)} checks={false} compares={false} planned /> }
  const area = (id: Area) => ({ className: 'work-area', hidden: tab !== id, 'data-area': id })
  const pane = (id: Tool) => ({ className: 'tool-pane', hidden: tool !== id, 'data-pane': id })
  const tools = (id: Area) => <ToolChoice area={id} value={tab === id && tool ? tool : chosen[id]} offered={offered} needs={needs} disabled={busy} onChoose={wanted => wanted === 'clip' ? go('clip') : show(id, wanted)} />
  /** For a tool that can stand in a window of its own. */
  const frame = (id: Tool) => ({ open, run: running, reveal: () => reveal(id), onPlace: (where: Where) => setPlaces(old => (old[id] ?? 'page') === where ? old : { ...old, [id]: where }) })
  const performAt = (id: Tool) => (task: Parameters<typeof perform>[0], result?: Parameters<typeof perform>[1]) => perform(task, result, id)
  const missingForTalk = [!voice && 'Voice', !canTranscribe && 'Ears'].filter(Boolean) as ('Voice' | 'Ears')[]

  return <>
    <button className="sys sys--button sys--nav" data-tour="workspace" onClick={() => { setOpen(true); dialog.current?.showModal() }}>
      <PanelsTopLeft size={16} aria-hidden /><span>{t('models.workspace.title')}</span>
    </button>
    {/* Outside the sidebar: a modal inside its hidden (collapsed) slot would be invisible and still block the page */}
    {createPortal(<dialog ref={dialog} className={wide ? 'workspace workspace-wide' : 'workspace'} aria-label={t('models.workspace.title')}
      onClose={event => {
        // React also hands over 'close' and 'cancel' of dialogs and file pickers inside this one
        if (event.target !== event.currentTarget) return
        if (held) controller?.abort()
        dialog.current?.querySelectorAll<HTMLMediaElement>('audio, video').forEach(media => media.pause())
        setOpen(false); setOpened(true); selectPinned('')
      }}
      onCancel={event => {
        if (event.target !== event.currentTarget || !held) return
        event.preventDefault()
        // A film can have taken hours; the Stop button does it without a question
        if (window.confirm(t('creative.stopAsk'))) controller?.abort()
      }} onKeyDown={event => {
        keepPage(event)
        // the app's shortcuts rest behind this window; only Undo of a notice also works in here
        if (!((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'z')) event.stopPropagation()
        if (pressed(event, 'workspace.guide')) {
          event.preventDefault()
          flushSync(() => setGuide(true))
          dialog.current?.querySelector<HTMLElement>('.workspace-manual input')?.focus()
        }
        // Option+digit types characters in a field: [ on a German keyboard, quotation marks
        const typing = (event.target as HTMLElement).closest('input, textarea, select, [contenteditable]')
        if (!busy && !typing && event.altKey && /^Digit[1-7]$/.test(event.code)) {
          event.preventDefault()
          visit(TABS[Number(event.code.at(-1)) - 1])
        }
      }}>
      <div className="workspace-bar">
        <div className="workspace-bar__head">
          <h2>{t('models.workspace.title')}</h2>
          <nav className="library-tools studio-tabs" aria-label={t('models.workspace.title')}>
            <AreaTabs tabs={TABS} value={tab} name={key => t(`models.workspace.${key}`)} disabled={busy} onChoose={next => show(next)} />
          </nav>
          <div className="workspace-bar__side">
            <WorkspaceView busy={busy} fail={fail} view={{ tab, tool, split, dock, wide, expert }} apply={next => {
              show(next.tab, next.tool); resize(next.split); unfold(next.expert)
              setDock(next.dock); remember('dock', next.dock); setWide(next.wide); remember('wide', next.wide)
            }} />
            <IconButton label={withKeys('work.shell.help', 'workspace.guide')} aria-pressed={guide} onClick={() => setGuide(!guide)}><CircleHelp size={18} strokeWidth={1.75} aria-hidden /></IconButton>
            <IconButton label={t('models.workspace.close')} disabled={held} onClick={() => dialog.current?.close()}><X size={18} strokeWidth={1.75} aria-hidden /></IconButton>
          </div>
        </div>
        <div className="workspace-state">
          <p role="status" className={progress ? 'workspace-progress' : undefined}>{message}</p>
          {busy && <button ref={stop} type="button" className="btn btn--secondary btn--sm" onClick={() => controller?.abort()}>{t('models.workspace.cancel')}</button>}
          {(done === 'result' || done === 'own') && !busy && tool === ranAt && <button type="button" className="btn btn--secondary btn--sm" onClick={() => {
            const places = dialog.current!.querySelectorAll<HTMLElement>(done === 'own' ? '.work-area [data-result]' : '.action-preview, .work-results')
            const seen = [...places].filter(e => !e.closest('[hidden]'))
            const place = done === 'own' ? seen.at(-1) : seen[0]
            place?.scrollIntoView({ block: 'start' })
            place?.focus({ preventScroll: true })
          }}>{t('work.toResult')}</button>}
          {error && <p role="alert">{error}{canInstall && <> <ModelsButton purpose="chat" /></>}</p>}
        </div>
      </div>

      <div className="workspace-body" data-guide={guide || undefined}>
        <WorkspaceGuide open={guide} close={() => { setGuide(false); dialog.current?.querySelector<HTMLElement>('.workspace-bar__side > .icon-btn')?.focus() }}
          tab={tab} tool={tool} busy={busy} offered={offered} go={go} />
        <div className="workspace-content">
          {tab === 'overview' && <WorkspaceOverview offered={offered} disabled={busy} area={next => visit(next)} tool={go} />}

          <div {...area('workflowTab')}>
            {tools('workflowTab')}
            <div className="tool-pane" data-pane={flows ? tool : undefined}>
              {(['steps', 'goal', 'batch', 'schedule', 'graph'] as const).map(id => flow === id && <ToolHead key={id} tool={id} />)}
              <div className="workspace-grid workspace-main" data-tab={tab} data-tool={flow} data-dock={dock} style={{ '--split': split + '%' } as React.CSSProperties}>
                <section className="schedule-list" hidden={!planning}>
                  <Crash tool={t('work.tool.schedule.name')}><ScheduleCards schedules={schedules} tools={lent} busy={busy} blocked={noSchedules} locks={status?.protection?.mode === 'enterprise'} /></Crash>
                </section>
                <section className="work-input" hidden={flow === 'batch' || planning && (plan.kind === 'file' || !!noSchedules)}>
                  <ScheduleSource on={planning} draft={plan} change={setPlan} files={lent.files}><WorkText inputRef={inputRef} label={t(flow === 'goal' ? 'work.input.optional' : 'work.input.text')} placeholder={t('work.input.drop')} rows={12}
                    value={source} put={setSource} take={files => take(files, setSource, { named: true })} disabled={busy} listen={listen}>
                    {/^\s*[[{]/.test(source) && <button type="button" className="btn btn--ghost btn--sm" disabled={busy} onClick={() => {
                      setNotice(''); setError('')
                      try {
                        const { text, repeated } = formatJson(source)
                        setSource(text)
                        if (repeated.length) setNotice(t('work.error.repeated', { keys: repeated.join(', ') }))
                      } catch { setError(t('work.error.json')) }
                    }}>{t('models.workspace.json')}</button>}
                  </WorkText></ScheduleSource>
                </section>
                <section className="work-do" hidden={planning && !!noSchedules}>
                  <div hidden={!planning} className="tool-form">
                    <Segmented name="schedule-what" label={t('work.schedule.what')} value={planGraph ? 'graph' : 'steps'} onChange={value => setPlanGraph(value === 'graph')}
                      options={[{ value: 'steps', label: t('work.schedule.whatSteps') }, { value: 'graph', label: t('work.schedule.whatGraph') }]} />
                    {plan.kind === 'file' && <p>{t('work.schedule.fromFile')}</p>}
                    {planGraph && <><FlowWords nodes={nodes} /><p>{t('models.workspace.graphResults')}</p><button type="button" className="btn btn--secondary btn--sm" onClick={() => show('workflowTab', 'graph')}>{t('work.schedule.toGraph')}</button></>}
                  </div>
                  <div hidden={flow !== 'steps' && (!planning || planGraph)}>
                    <StepsEditor value={steps} onChange={setSteps} example={example} busy={busy} fail={fail}>
                      {flow === 'steps' && <Go label={t('models.workspace.go')} disabled={busy} why={why} onClick={() => void perform(run, true)} />}
                    </StepsEditor>
                  </div>
                  <div hidden={flow !== 'goal'}>
                    <GoalAgent busy={busy} blocked={needsChat} tooLong={source.length > 100_000} fail={fail} changed={() => { if (proposal) setProposal(undefined, 'goal') }}
                      run={wanted => void perform(signal => pursue(signal, wanted, picked), true)} />
                  </div>
                  <div hidden={flow !== 'batch'}>
                    <BatchFiles busy={busy} blocked={needsChat} profile={profile} model={picked?.id} perform={perform} progress={setProgress} fail={fail}
                      read={async (file, signal) => {
                        let encoding: Encoding | undefined
                        const text = await textOf(file, noVision, signal, undefined, found => { stored(file)(found); encoding = found })
                        return { text, encoding }
                      }}>{flow === 'batch' && settings}</BatchFiles>
                  </div>
                  <div hidden={flow !== 'graph'}>
                    <ToolWindow title={t('work.tool.graph.name')} id="flow" {...frame('graph')}>
                      <Crash tool={t('work.tool.graph.name')}><FlowEditor models={installed} model={picked?.id} nodes={nodes} set={setNodes} busy={busy} source={source} steps={instructions} onOutput={takeAsInput}
                        profile={profile} perform={performAt('graph')} fail={fail} material={material} progress={setProgress} blocked={needsChat} propose={wanted => {
                          // what to confirm stands in the workspace, also for a tool in its own window
                          if (!open || tool !== 'graph') reveal('graph')
                          setProposal(wanted, 'graph')
                          requestAnimationFrame(() => dialog.current?.querySelector<HTMLElement>('.action-preview')?.focus())
                        }} /></Crash>
                    </ToolWindow>
                  </div>
                  {flow !== 'batch' && settings}
                </section>
                <section className="schedule-new" hidden={!planning || !!noSchedules}>
                  <Crash tool={t('work.tool.schedule.name')}><NewSchedule schedules={schedules} nodes={nodes} graph={planGraph} draft={plan} setDraft={setPlan} busy={busy} files={lent.files}
                    spec={{ text: source, steps: instructions, profile, knowledge, folders, model: picked?.id }} /></Crash>
                </section>
                {flows && flow !== 'batch' && !planning && dock !== 'stackDock' && <ColumnDivider split={split} mirrored={dock === 'rightDock'} resize={resize} />}
              </div>
            </div>
          </div>

          <div {...area('soundTab')}>
            {tools('soundTab')}
            <div {...pane('speak')}><ToolHead tool="speak" />
              <ReadAloud voices={voices} take={(files, put) => take(files, put)} busy={busy} blocked={noAudio} listen={listen} perform={perform} progress={setProgress} /></div>
            <div {...pane('transcribe')}><ToolHead tool="transcribe" />
              <Transcribe recognition={recognition} take={(files, put) => take(files, put)} busy={busy} blocked={noAudio} listen={listen && canTranscribe}
                use={text => { takeAsInput(text); visit('workflowTab', 'steps') }} /></div>
            <div {...pane('talk')}><ToolHead tool="talk" />
              <Talk voices={voices} missing={noAudio ? [] : missingForTalk} busy={busy} blocked={noAudio ?? needsChat} start={() => void perform(conversation, true)} /></div>
            <div {...pane('song')}>
              <ToolWindow title={t('work.tool.song.name')} hint={t('work.tool.song.how')} id="song" {...frame('song')}>
                {toolsReady && songModel && <Crash tool={t('work.tool.song.name')}><SongStudio model={songModel} blocked={noAudio} busy={busy} perform={performAt('song')} /></Crash>}
              </ToolWindow></div>
            <div {...pane('compose')}>
              <ToolWindow title={t('work.tool.compose.name')} hint={t('work.tool.compose.how')} id="music" {...frame('compose')}>
                {toolsReady && <Crash tool={t('work.tool.compose.name')}><Composer singers={[...available.filter(m => m.backend === 'diffsinger'), ...speech]} selected={pinned} busy={busy} perform={performAt('compose')} blocked={needsChat} /></Crash>}
              </ToolWindow></div>
            <div {...pane('split')}><ToolHead tool="split" />
              <SplitMusic models={stemModels} chosen={stemModel} pick={chooseStems} busy={busy} blocked={noAudio} perform={perform} /></div>
          </div>

          <div {...area('visualTab')}>
            {tools('visualTab')}
            <div className="tool-pane" data-pane={tool}>
              {toolsReady && <Crash tool={t('creative.films.title')}><LostFilms busy={busy} /></Crash>}
              {!canRender(status) && <p className="tool-need">{featureReason(status?.features, 'images')}</p>}
              <div hidden={tool !== 'layers'}><ToolHead tool="layers" />
                <Crash tool={t('creative.layers.title')}><div className="tool-form"><LayerEditor draft="workspace" place /></div></Crash></div>
              <div hidden={tool !== 'convert'}>
                <ToolWindow title={t('work.tool.convert.name')} hint={t('work.tool.convert.how')} id="visual" {...frame('convert')}>
                  {toolsReady && offered('convert') && <Crash tool={t('work.tool.convert.name')}><Guided selected={pinned} models={available} catalog={{ list, reload }} busy={busy} perform={performAt('convert')} progress={setProgress} /></Crash>}
                </ToolWindow></div>
              <div hidden={tool !== 'compare'}>
                <ToolWindow title={t('work.tool.compare.name')} hint={t('work.tool.compare.how')} id="compare" {...frame('compare')}>
                  <Crash tool={t('work.tool.compare.name')}><CompareSettings busy={busy} perform={performAt('compare')} onOpen={look} /></Crash>
                </ToolWindow></div>
              <div hidden={tool !== 'render'}>
                <ToolWindow title={t('work.tool.render.name')} hint={t('work.tool.render.how')} id="render" {...frame('render')}>
                  <Crash tool={t('work.tool.render.name')}><RenderModels shown={tool === 'render'} busy={busy} perform={performAt('render')} progress={setProgress} /></Crash>
                </ToolWindow></div>
            </div>
          </div>

          <div {...area('timeline')}>
            <div className="tool-pane">
              <ToolWindow title={t('work.tool.film.name')} hint={t('work.tool.film.how')} id="cut" {...frame('film')}>
                <Crash tool={t('models.workspace.timeline')}><Timeline busy={busy} perform={performAt('film')} progress={setProgress} cpu={cpu} newClip={canRender(status) ? () => go('clip') : undefined} noFilm={status?.protection?.profile === 'high' ? t('models.workspace.toolBlocked') : undefined}
                  onShow={id => { dialog.current?.close(); openVideo(id) }} active={inWindow('film') || open && (tab === 'timeline' || places.film === 'float')}
                  noCaptions={noAudio ?? (canTranscribe ? null : t('work.talk.noCaptions'))} canInstall={!noAudio} /></Crash>
              </ToolWindow>
            </div>
          </div>

          <div {...area('textTab')}>
            {tools('textTab')}
            {toolsReady && <>
              <div {...pane('folder')}><Crash tool={t('agent.folder.title')}><FolderAgent enterprise={status?.protection?.mode === 'enterprise'} blocked={noSteps ?? noChat} canInstall={canInstall} /></Crash></div>
              <div {...pane('diff')}><Crash tool={t('work.texts.title')}><CompareTexts source={source} busy={busy} blocked={noSteps ?? noChat} read={readText} fail={fail}
                explain={text => void perform(signal => { setResults([]); return runSteps(signal, text, [t('work.texts.explainPrompt')], picked, { title: t('work.texts.explained') }) }, true)} /></Crash></div>
              <div {...pane('code')}><Crash tool={t('work.code.title')}><CodeArea busy={busy} blocked={noSteps ?? noChat} canInstall={canInstall} model={picked?.id} perform={perform} progress={setProgress} /></Crash></div>
            </>}
          </div>

          <div {...area('learnTab')}>
            <div className="tool-pane">
              {toolsReady && <Crash tool={t('models.workspace.learnTab')}><LearnArea busy={busy} blocked={noSteps ?? noChat} canInstall={canInstall} model={picked?.id} read={readText}
                fail={fail} perform={perform} progress={setProgress}
                toSound={text => { setDraft('work.speech', text); visit('soundTab', 'speak') }} /></Crash>}
            </div>
          </div>

          {/* What came of it, below the tool that made it */}
          <div className="workspace-made" hidden={!results.length && !proposal && !(produced && tool === madeBy)}>
            {proposal && <section className="action-preview" tabIndex={-1}>
              <p>{t('models.workspace.flowReview')}</p>
              <pre>{proposal.value}</pre>
              {(proposal.action === 'video' && canRender(status) || proposal.action === 'speech' && !!speech.length) &&
                <ApprovedOutput key={proposal.action + proposal.value} video={proposal.action === 'video'} text={proposal.value}
                  voices={speech} perform={perform} progress={setProgress} deliver={blob => { deliver(blob); setMadeBy(tool); setProposal(undefined, tool) }} busy={busy} />}
              <div className="library-tools">
                <button type="button" className="btn btn--primary" disabled={busy || proposal.action === 'draft' && !!off('image')} onClick={() => void perform(async () => {
                  if (proposal.action === 'speech') { setDraft('work.speech', proposal.value); visit('soundTab', 'speak') }
                  if (proposal.action === 'video') { setDraft('work.prompt', proposal.value); visit('visualTab', 'render') }
                  if (proposal.action === 'export') downloadText('Studio.txt', proposal.value, 'text/plain')
                  if (proposal.action === 'draft') {
                    const job = await api.createJob({ prompt: proposal.value, preset: 'entwurf', width: 1216, height: 896 })
                    change(tool!, old => ({ cards: [...old.cards, { model: '', label: job.sheet, text: job.prompt }] }))
                  }
                  // only now: after an error the proposal is still there
                  setProposal(undefined, tool)
                })}>{proposal.action === 'video' ? t('models.workspace.toVideo') : proposal.action === 'speech' ? t('models.workspace.toSpeech') : proposal.action === 'draft' ? t('models.workspace.approveImage') : t('models.workspace.approveExport')}</button>
                <button type="button" className="btn btn--ghost" onClick={() => setProposal(undefined, tool)}>{t('models.workspace.dismiss')}</button>
              </div>
              {proposal.action === 'draft' && off('image') && <p>{off('image')}</p>}
            </section>}
            {produced && mediaUrl && open && tool === madeBy && <section className="generated-output">
              {produced.type.startsWith('video/') ? <video controls src={mediaUrl} className="timeline-view" /> : <audio controls src={mediaUrl} />}
              <div className="library-tools">
                <a className="btn btn--secondary btn--sm" href={mediaUrl} download={produced.type.startsWith('video/') ? 'Studio.mp4' : 'Studio.wav'}>{t('models.workspace.download')}</a>
                <ToTimeline blob={produced} disabled={busy} />
                <button type="button" className="btn btn--ghost btn--sm" onClick={() => { deliver(undefined); display('') }}>{t('models.workspace.dismiss')}</button>
              </div>
            </section>}
            <Crash tool={t('models.workspace.output')}><WorkResults cards={results} busy={busy} use={flows ? takeAsInput : undefined} resume={resume} clear={() => clearResults(tool!)} proposed={!!proposal} /></Crash>
          </div>
        </div>
      </div>
    </dialog>, document.body)}
  </>
}
