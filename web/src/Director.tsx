import { useEffect, useRef, useState } from 'react'
import {
  AlertCircle, ArrowDown, ArrowRight, ArrowUp, ArrowUpRight, Bot, Check, CheckCheck, ChevronDown, ChevronLeft,
  ChevronRight, Clapperboard, Clock3, Copy, Cpu, Download, FileJson, FileText, Film, History, ImagePlus,
  Link2, ListVideo, LoaderCircle, Pencil, Plus, RefreshCw, ScanLine, Search, SquareArrowOutUpRight, Upload, X
} from 'lucide-react'
import type { Asset } from './types'
import { api, flushDocuments } from './sync'
import { Dialog } from './Parts'
import { stamp } from './model'
import { categories, kinds, type Reference } from './boardData'
import './director.css'

type Props = {
  path: string
  assets: Asset[]
  version: number
  toast: (text: string) => void
  board: () => void
  batches: () => void
}
type Source = 'rules' | 'ollama' | 'agent'
type Brief = { script: string; goal: string; style: string; duration: number }
type Shot = {
  title: string; scene: string; seconds: number; framing: string; movement: string
  intent: string; prompt: string; dialogue?: string
}
type Plan = { title: string; summary: string; shots: Shot[] }
type Summary = {
  id: string; created: number; source: Source; model: string; title: string
  count: number; duration: number; applied_rev: number | null
}
type Draft = Summary & {
  brief: Brief; plan: Plan; board_rev: number; warnings: string[]; assignments: Assignment[]
  timeline: { index: number; start: number; end: number }[]
}
type Catalog = { board_rev: number; total: number; plans: Summary[] }
type Assignment = { index: number; first?: string; last?: string; references?: Reference[] }
type ApplyResult = { id: string; board_rev: number; added: number; already_applied: boolean }
type Review = { reviewed: number[]; assignments: Assignment[] }
type Panel = 'history' | 'apply' | 'import' | 'edit' | 'assets' | 'summary' | ''
type Request = { source: Source; brief: Brief; plan?: Plan; model?: string }
const methods = [
  { id: 'rules', icon: ListVideo, text: '离线规则', help: '按剧本段落和标点拆镜，分配时长。无需连接模型。' },
  { id: 'ollama', icon: Cpu, text: '本机模型', help: '通过本机 Ollama 分析剧本。手动读取并选择已安装的模型。' },
  { id: 'agent', icon: Bot, text: '代理方案', help: '将创作要求交给代理，再导入返回的 JSON。镜场只读取文件内容。' },
] as const
const emptyBrief: Brief = { script: '', goal: '', style: '', duration: 15 }
const example: Brief = {
  script: '傍晚，最后一班渡船缓缓驶离堤岸。\n雾气漫过船舷，岸边的灯火逐一隐去。\n远处的灯塔亮起，一束光扫过水面。',
  goal: '让观众先感到孤单，再从灯光里找到方向。', style: '蓝灰色水彩，潮湿的空气，保留一点暖黄。', duration: 12
}
const emptyReview: Review = { reviewed: [], assignments: [] }
const pad = (n: number) => String(n).padStart(2, '0')
const timecode = (sec: number) => pad(Math.floor(sec / 60)) + ':' + pad(sec % 60)
const message = (error: unknown) => error instanceof Error ? error.message : '操作未完成，请重试。'
const timing = (shots: Shot[]) => shots.reduce((sum, shot) => sum + shot.seconds, 0)
const label = (s: Summary) => s.source === 'rules' ? '离线规则' : s.source === 'agent' ? '代理方案 / 修订' : '本机 · ' + s.model
const assigned = (a: Assignment) => !!(a.first || a.last || a.references?.length)
const ids = (a: Assignment) => [a.first, a.last, ...a.references?.map(r => r.assetId) ?? []].filter((id): id is string => !!id)
function locationFor(id: string) {
  const url = new URL(location.href)
  for (const key of ['batch', 'asset', 'task', 't', 'direction', 'selection', 'vision']) url.searchParams.delete(key)
  if (id) url.searchParams.set('direction', id)
  return url
}
function briefIssue(b: Brief) {
  if (!b.script.trim()) return '请先填写剧本。'
  if (b.script.length > 12000 || b.goal.length > 1000 || b.style.length > 1000) return '剧本最多 12000 字，风格和创作目标各 1000 字。'
  if (!Number.isInteger(b.duration) || b.duration < 1 || b.duration > 180) return '总时长须为 1 至 180 的整数秒。'
  return ''
}
function readBrief(key: string): Brief | undefined {
  try {
    const item = JSON.parse(sessionStorage.getItem(key) || 'null')
    if (item && typeof item.script === 'string' && typeof item.goal === 'string' && typeof item.style === 'string'
      && typeof item.duration === 'number') return item
  } catch { /* In-memory entry still works when browser storage is unavailable. */ }
}
function readReview(key: string): Review {
  try {
    const item = JSON.parse(sessionStorage.getItem(key) || 'null')
    if (item && Array.isArray(item.reviewed) && Array.isArray(item.assignments) &&
      item.assignments.every((a: Assignment) => Number.isInteger(a?.index)
        && (!a.references || (Array.isArray(a.references) && a.references.every(r => r?.assetId && kinds.includes(r.kind)))))) return item
  } catch { /* A corrupt session record must not prevent reading server proposals. */ }
  return emptyReview
}
function textField(input: unknown, name: string, limit: number, optional = false) {
  if (optional && input == null) return ''
  if (typeof input !== 'string' || (!optional && !input.trim()) || input.length > limit) {
    throw new Error(name + '须为' + (optional ? '不超过 ' : '1 到 ') + limit + ' 字的文本。')
  }
  return input.trim()
}
function parsePlan(input: unknown): Plan {
  if (!input || typeof input !== 'object' || !('shots' in input) || !Array.isArray(input.shots)
    || !input.shots.length || input.shots.length > 32) throw new Error('方案需包含 1 至 32 个镜头，请检查 shots 数组。')
  const value = input as Record<string, unknown>
  return {
    title: textField(value.title, '提案标题 title', 120),
    summary: textField(value.summary, '提案概述 summary', 2000),
    shots: input.shots.map((s, i) => {
      const prefix = '第 ' + (i + 1) + ' 镜 · '
      if (!Number.isInteger(s?.seconds) || s.seconds < 1 || s.seconds > 60) throw new Error(prefix + 'seconds 应为 1 至 60 的整数。')
      return {
        title: textField(s.title, prefix + '标题 title', 120), scene: textField(s.scene, prefix + '场次 scene', 240),
        seconds: s.seconds, framing: textField(s.framing, prefix + '景别 framing', 120),
        movement: textField(s.movement, prefix + '运镜 movement', 120), intent: textField(s.intent, prefix + '意图 intent', 600),
        prompt: textField(s.prompt, prefix + '提示词 prompt', 3000), dialogue: textField(s.dialogue, prefix + '对白 dialogue', 1000, true),
      }
    }),
  }
}
function readAgent(raw: string, current: Brief, useFile: boolean) {
  if (!raw.trim()) return {}
  let embedded = false
  try {
    const input = JSON.parse(raw.trim().replace(/^~~~(?:json)?\s*/i, '').replace(/\s*~~~$/, '')
      .replace(/^\x60{3}(?:json)?\s*/i, '').replace(/\s*\x60{3}$/, ''))
    const plan = parsePlan(input?.plan ?? input)
    const src = input?.brief
    embedded = !!src
    const brief: Brief = src && useFile ? {
      script: textField(src.script, '剧本', 12000), goal: textField(src.goal, '创作目标', 1000, true),
      style: textField(src.style, '风格', 1000, true), duration: src.duration
    } : current
    const issue = briefIssue(brief) || (timing(plan.shots) !== brief.duration
      ? '镜头合计 ' + timing(plan.shots) + ' 秒，剧本要求 ' + brief.duration + ' 秒。请先统一时长。' : '')
    return { plan, brief, embedded: !!src, issue }
  } catch (e) {
    return { embedded, issue: e instanceof SyntaxError ? 'JSON 格式有误，请检查括号、引号和逗号。' : message(e) }
  }
}
function agentTask(brief: Brief) {
  return [
    '请担任影视导演，按照创作要求拆分镜头。保持人物、场景和动作连续，只返回有效 JSON。',
    '输出对象为 { "brief": 原创作要求, "plan": { "title": "提案标题", "summary": "创作思路", "shots": [镜头对象] } }。',
    '镜头对象包含 title 标题、scene 场次、seconds 整数秒、framing 景别、movement 运镜、intent 叙事意图、prompt 可直接使用的中文画面提示词、dialogue 对白。除 seconds 外均为文本，只有对白允许留空。',
    '共 1 至 32 镜，每镜 1 至 60 秒，合计恰为 ' + brief.duration + ' 秒。标题、景别、运镜各最多 120 字，场次 240 字，意图 600 字，提示词 3000 字，对白 1000 字，创作思路 2000 字。',
    JSON.stringify(brief, null, 2)
  ].join('\n')
}

export default function Director({ path, assets, version, toast, board, batches }: Props) {
  const root = path + '/directing'
  const sessionKey = 'jingchang.director.' + path
  const [storedBrief] = useState(() => readBrief(sessionKey))
  const [brief, setBrief] = useState(storedBrief ?? emptyBrief)
  const [method, setMethod] = useState<Source>('rules')
  const [models, setModels] = useState<string[]>([])
  const [model, setModel] = useState('')
  const [catalog, setCatalog] = useState<Catalog>()
  const [draft, setDraft] = useState<Draft>()
  const [index, setIndex] = useState(0)
  const [review, setReview] = useState<Review>(emptyReview)
  const [panel, setPanel] = useState<Panel>('')
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [syncError, setSyncError] = useState('')
  const [formError, setFormError] = useState('')
  const [retry, refresh] = useState(0)
  const [offset, setOffset] = useState(0)
  const [raw, setRaw] = useState('')
  const [useFile, setUseFile] = useState(true)
  const [edit, setEdit] = useState<Plan>()
  const [editAt, editIndex] = useState(0)
  const [pick, setPick] = useState<Assignment>()
  const [saving, setSaving] = useState(false)
  const script = useRef<HTMLTextAreaElement>(null)
  const reading = useRef<HTMLDivElement>(null)
  const file = useRef<HTMLInputElement>(null)
  const initial = useRef(true)
  const active = useRef('')
  const mounted = useRef(true)
  const chosenBrief = useRef(!!storedBrief)
  const seq = useRef(0)
  const liveAction = useRef(false)
  const linked = useRef(new URLSearchParams(location.search).get('direction'))
  const applied = draft?.applied_rev != null
  const hasReceipt = useRef(false)
  hasReceipt.current = applied
  const shot = draft?.plan.shots[index]
  const span = draft?.timeline[index]
  const bindings = applied ? draft.assignments ?? [] : review.assignments
  const entry = bindings.find(a => a.index === index + 1)
  const pictures = assets.filter(a => a.kind === 'image')
  const byId = new Map(pictures.map(a => [a.id, a]))
  const invalidRefs = review.assignments.find(a => ids(a).some(id => !byId.has(id)))
  const stale = draft && catalog && !applied && catalog.board_rev !== draft.board_rev
  const blocked = !!busy || saving
  const issue = briefIssue(brief)
  const agent = panel === 'import' ? readAgent(raw, brief, useFile) : {}
  const mode = methods.find(m => m.id === method)!
  const canCreate = method === 'agent' || (!issue && (method !== 'ollama' || !!model))
  const editTotal = edit ? timing(edit.shots) : 0
  const pages = catalog?.total ?? 0
  const recent = !offset && catalog?.plans[0]
  const reviewed = review.reviewed.includes(index)

  function recordBrief(value: Brief) {
    setBrief(value)
    chosenBrief.current = true
    setFormError('')
    try { sessionStorage.setItem(sessionKey, JSON.stringify(value)) } catch { /* The form stays editable. */ }
  }
  function reuse(value: Brief, sample = false) {
    const next = { ...emptyBrief, ...value }
    if (brief.script.trim() && JSON.stringify(brief) !== JSON.stringify(next) &&
      !window.confirm('替换左侧的创作要求？已保存的提案会保留。')) return
    recordBrief(next)
    if (sample) setMethod('rules')
    script.current?.focus()
  }
  function remember(value: Review) {
    setReview(value)
    try { sessionStorage.setItem(sessionKey + '.' + draft?.id, JSON.stringify(value)) } catch { /* Keep this page's selection. */ }
  }
  function show(value: Draft) {
    active.current = value.id
    setDraft(value)
    setIndex(0)
    setPanel('')
    setError('')
    setReview(value.applied_rev == null ? readReview(sessionKey + '.' + value.id) : emptyReview)
    if (!chosenBrief.current) setBrief({ ...emptyBrief, ...value.brief })
    window.history.replaceState(window.history.state, '', locationFor(value.id))
  }
  async function open(id: string) {
    if (!/^[a-zA-Z0-9_-]{1,128}$/.test(id) || id === 'models') {
      setError('提案链接无效，请从提案历史中选择。')
      return
    }
    const token = ++seq.current
    setBusy('正在载入提案')
    setError('')
    try {
      const data = await api<Draft>(root + '/' + encodeURIComponent(id))
      if (!mounted.current || token !== seq.current) return
      show(data)
      setCatalog(old => old && { ...old, board_rev: data.board_rev })
    } catch (e) {
      if (mounted.current && token === seq.current) {
        setPanel('')
        setError(message(e) + '　可从提案历史中重新选择。')
      }
    } finally { if (mounted.current && token === seq.current) setBusy('') }
  }
  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false; seq.current++ }
  }, [path])
  useEffect(() => {
    let live = true
    async function sync() {
      try {
        await flushDocuments(path)
        const list = await api<Catalog>(root + '?limit=20&offset=' + offset)
        if (!live) return
        setCatalog(list)
        setSyncError('')
        const selected = list.plans.find(p => p.id === active.current)
        if (selected?.applied_rev != null && !hasReceipt.current) {
          const receipt = await api<Draft>(root + '/' + selected.id)
          if (live && active.current === selected.id) setDraft(receipt)
        }
        if (!liveAction.current && !active.current && !offset && initial.current) {
          const id = linked.current || list.plans[0]?.id
          if (id) { initial.current = false; void open(id) }
        }
      } catch (e) { if (live) setSyncError(message(e)) }
    }
    void sync()
    return () => { live = false }
  }, [root, version, retry, offset])
  useEffect(() => {
    if (reading.current) reading.current.scrollTop = 0
    document.querySelector('.jc-director .jcd-shot[aria-current="true"]')?.scrollIntoView({ block: 'nearest' })
  }, [index, draft?.id])
  useEffect(() => {
    if (!panel) return
    const escape = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !e.isComposing) { e.preventDefault(); close() }
    }
    window.addEventListener('keydown', escape, true)
    return () => window.removeEventListener('keydown', escape, true)
  }, [panel, saving, edit, pick, entry])

  function close() {
    if (saving) return
    if (panel === 'edit' && JSON.stringify(edit) !== JSON.stringify(draft?.plan) && !window.confirm('放弃本次修订？')) return
    if (panel === 'assets' && JSON.stringify(pick) !== JSON.stringify(entry ?? { index: index + 1 }) && !window.confirm('放弃本次素材选择？')) return
    setPanel('')
    setFormError('')
  }
  function modal(type: Panel) {
    setFormError('')
    setPanel(type)
    if (type === 'edit') { setEdit(draft?.plan); editIndex(index) }
    if (type === 'assets') setPick(entry ?? { index: index + 1 })
    if (type === 'history') { setOffset(0); refresh(n => n + 1) }
  }
  async function copy(text: string, note: string) {
    try { await navigator.clipboard.writeText(text); toast(note) }
    catch { toast('无法写入剪贴板，请检查浏览器权限。') }
  }
  function download() {
    if (!draft) return
    const data = JSON.stringify({ brief: draft.brief, plan: draft.plan }, null, 2)
    const url = URL.createObjectURL(new Blob([data], { type: 'application/json' }))
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = '镜场提案-' + draft.id.slice(0, 10) + '.json'
    anchor.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
  async function readModels() {
    if (blocked) return
    setBusy('正在读取本机模型')
    setFormError('')
    setModel('')
    setModels([])
    try {
      const response = await api<{ models: string[] }>(root + '/models')
      setModels(response.models)
      if (!response.models.length) setFormError('本机没有可用模型，请先在 Ollama 安装文本模型。')
    } catch (e) { setFormError(message(e)) }
    finally { setBusy('') }
  }
  async function importFile(item?: File) {
    if (!item) return
    setFormError('')
    setRaw('')
    if (item.size > 1024 * 1024) { setFormError('文件超过 1 MB，请仅保留创作要求和提案。'); return }
    try { setRaw(await item.text()); setUseFile(true) }
    catch { setFormError('读取失败，请选择 UTF-8 编码的 JSON 文件。') }
  }
  async function create(input: Request) {
    if (blocked || liveAction.current) return
    if (briefIssue(input.brief)) { setFormError(briefIssue(input.brief)); return }
    setError('')
    setFormError('')
    setBusy(input.source === 'ollama' ? '本机模型正在拆镜' : input.source === 'rules' ? '正在拆分剧本' : '正在保存提案')
    liveAction.current = true
    setSaving(true)
    try {
      if (input.plan) input.plan = parsePlan(input.plan)
      const next = await api<Draft>(root, input)
      if (!mounted.current) return
      initial.current = false
      if (panel === 'import') setRaw('')
      show(next)
      if (panel === 'edit') setIndex(Math.min(editAt, next.count - 1))
      setOffset(0)
      refresh(n => n + 1)
      setCatalog(old => old && { ...old, board_rev: next.board_rev })
      toast(next.applied_rev != null ? '相同方案已追加，已定位原提案。' : '提案已保存，可逐镜审阅。')
    } catch (e) { setFormError(message(e)) }
    finally { liveAction.current = false; setSaving(false); setBusy('') }
  }
  async function apply() {
    if (!draft || applied || blocked || stale || invalidRefs || liveAction.current) return
    liveAction.current = true
    setSaving(true)
    setError('')
    try {
      await flushDocuments(path)
      const result = await api<ApplyResult>(root + '/' + encodeURIComponent(draft.id) + '/apply', {
        board_rev: draft.board_rev, assignments: review.assignments
      })
      if (!mounted.current) return
      const receipt = await api<Draft>(root + '/' + encodeURIComponent(draft.id))
      if (!mounted.current || active.current !== draft.id) return
      setDraft(receipt)
      setReview(emptyReview)
      setPanel('')
      toast(result.already_applied ? '该提案已追加，未重复写入。' : '已追加 ' + result.added + ' 个镜头。')
    } catch (e) { setError(message(e)); setPanel('') }
    finally { liveAction.current = false; setSaving(false); refresh(n => n + 1) }
  }
  function toggleReview() {
    remember({ ...review, reviewed: reviewed ? review.reviewed.filter(n => n !== index) : [...review.reviewed, index] })
    if (!reviewed && draft && index + 1 < draft.count) setIndex(index + 1)
  }
  function savePick() {
    if (!pick) return
    const kept = review.assignments.filter(a => a.index !== pick.index)
    remember({ ...review, assignments: assigned(pick) ? [...kept, pick] : kept })
    setPanel('')
  }
  function changeShot(patch: Partial<Shot>) {
    if (edit) setEdit({ ...edit, shots: edit.shots.map((s, i) => i === editAt ? { ...s, ...patch } : s) })
    setFormError('')
  }
  function generate() {
    if (!canCreate || blocked) return
    if (method === 'agent') modal('import')
    else void create({ source: method, brief, ...(method === 'ollama' ? { model } : {}) })
  }

  const editor = <aside className="jcd-inputs" aria-label="导演创作要求">
    <div className="jcd-topline"><FileText/><strong>创作要求</strong>
      <button disabled={blocked} onClick={() => reuse(example, true)}>载入示例</button>
    </div>
    <div className="jcd-input-scroll">
      <div className="jcd-method" role="group" aria-label="提案来源">
        {methods.map(m => <button key={m.id} disabled={blocked} aria-pressed={method === m.id} onClick={() => {
          setMethod(m.id); setFormError('')
        }}><m.icon/>{m.text}</button>)}
      </div>
      <p className="jcd-intro">{mode.help}</p>
      {method === 'ollama' && <div className="jcd-model">
        <button className="jcd-outline" disabled={blocked} onClick={() => void readModels()}><RefreshCw/>{models.length ? '刷新' : '读取本机模型'}</button>
        {!!models.length && <select disabled={blocked} aria-label="选择本机模型" value={model} onChange={e => { setModel(e.target.value); setFormError('') }}>
          <option value="">选择模型</option>{models.map(id => <option key={id}>{id}</option>)}
        </select>}
      </div>}
      {method === 'agent' && <button className="jcd-outline jcd-contract" disabled={blocked || !!issue}
        onClick={() => void copy(agentTask(brief), '已复制创作要求与代理输出格式。')}><Copy/>复制代理任务</button>}
      <label className="jcd-script"><span>剧本<small>{brief.script.length.toLocaleString()} / 12,000</small></span>
        <textarea aria-label="剧本" maxLength={12000} value={brief.script} ref={script} disabled={blocked}
          onKeyDown={e => { if ((e.ctrlKey || e.metaKey) && e.key === 'Enter' && !e.nativeEvent.isComposing) { e.preventDefault(); generate() } }}
          placeholder="粘贴剧本，或写下一个场景。&#10;换行可以标出动作或情绪的转折。"
          onChange={e => recordBrief({ ...brief, script: e.target.value })}/>
      </label>
      <label className="jcd-style"><span>视觉风格</span>
        <textarea aria-label="视觉风格" maxLength={1000} rows={2} value={brief.style} disabled={blocked}
          onChange={e => recordBrief({ ...brief, style: e.target.value })} placeholder="色调、光线、画面质感"/>
      </label>
      <label className="jcd-style"><span>创作目标<small>选填</small></span>
        <textarea aria-label="创作目标" maxLength={1000} value={brief.goal} rows={2} disabled={blocked}
          onChange={e => recordBrief({ ...brief, goal: e.target.value })} placeholder="希望观众看到什么、感受到什么？"/>
      </label>
      <div className="jcd-length">
        <label>总时长<input aria-label="总时长（秒）" type="number" min="1" max="180" step="1" value={brief.duration || ''} disabled={blocked}
          onChange={e => recordBrief({ ...brief, duration: +e.target.value })}/>秒</label>
        {[15, 30, 60].map(n => <button key={n} aria-pressed={brief.duration === n} disabled={blocked} onClick={() => recordBrief({ ...brief, duration: n })}>{n}s</button>)}
      </div>
    </div>
    <div className="jcd-submit">
      {!panel && formError ? <Problem text={formError}/> : issue && issue !== '请先填写剧本。' ? <Problem text={issue}/> : null}
      <button disabled={blocked || !canCreate} className="jcd-action" onClick={generate} title="剧本输入区按 Ctrl + Enter">
        {busy ? <><LoaderCircle className="jcd-spin"/>{busy}</> : method === 'agent' ? <><FileJson/>导入代理方案</> : <><Clapperboard/>生成提案</>}
      </button>
    </div>
  </aside>

  const workspace = <section className="jcd-work" aria-label="分镜提案">
    <div className="jcd-tools">
      <div className="jcd-credit">
        {draft?.source === 'agent' ? <Bot/> : draft?.source === 'ollama' ? <Cpu/> : <ListVideo/>}
        {draft ? <><span title={label(draft)}>{label(draft)}</span><i/>{stamp(draft.created)}</> : <span>分镜提案</span>}
      </div>
      {recent && draft && recent.id !== draft.id && recent.created > draft.created &&
        <button className="jcd-recent" disabled={blocked} title={recent.title} onClick={() => void open(recent.id)}>最新提案<ArrowUpRight/></button>}
      {draft && <>
        <button title="将这份提案的创作要求带回左侧" disabled={blocked} onClick={() => reuse(draft.brief)}><ArrowDown/>沿用剧本</button>
        <button title="复制这份提案的本机链接" disabled={blocked} onClick={() => void copy(locationFor(draft.id).href, '已复制提案链接。')}><Link2/></button>
        <button title="导出创作要求及提案 JSON" disabled={blocked} onClick={download}><Download/></button>
      </>}
      <button className="jcd-outline" disabled={blocked} onClick={() => modal('history')} aria-label="提案历史"><History/>提案历史{pages > 0 && <small>{pages}</small>}</button>
    </div>
    {(syncError || error || stale) && <div className="jcd-alert" role="alert"><AlertCircle/>
      <span>{error || syncError || '画布已更新。重新载入当前提案并核对后再追加。'}</span>
      <button disabled={blocked} onClick={() => {
        refresh(n => n + 1)
        if (draft) void open(draft.id)
        else { setError(''); initial.current = true; linked.current = null }
      }}><RefreshCw/>重新载入</button>
    </div>}
    {draft && shot && span ? <>
      <div className="jcd-overview">
        <div className="jcd-title-row">
          <h1 className="jcd-plan-title" title={draft.plan.title}>{draft.plan.title}</h1>
          <span>{draft.count} 镜</span><span><Clock3/>{draft.duration} 秒</span>
          <button className="jcd-revise" disabled={blocked} onClick={() => modal('edit')}><Pencil/>修订提案</button>
        </div>
        <div className="jcd-abstract">
          <p className="jcd-summary">{draft.plan.summary}</p>
          <button onClick={() => modal('summary')}>{draft.warnings.length ? <><AlertCircle/>{draft.warnings.length} 项提示</> : '查看全文'}<ChevronDown/></button>
        </div>
        <div className="jcd-rhythm" role="group" aria-label="镜头时长分布">
          {draft.plan.shots.map((part, i) => <button key={i} style={{ flexGrow: part.seconds }} aria-pressed={index === i}
            aria-label={'第 ' + (i + 1) + ' 镜，' + part.seconds + ' 秒'}
            title={pad(i + 1) + ' · ' + part.title + ' · ' + part.seconds + ' 秒'} onClick={() => setIndex(i)}><i/></button>)}
        </div>
      </div>
      <div className="jcd-panes">
        <div className="jcd-sequence">
          <div className="jcd-caption"><ListVideo/>镜头顺序<small>{pad(index + 1)} / {pad(draft.count)}</small></div>
          <div className="jcd-scroller" role="group" aria-label="逐镜审阅" onKeyDown={e => {
            if (!['ArrowDown', 'ArrowUp'].includes(e.key)) return
            e.preventDefault()
            const next = Math.min(draft.count - 1, Math.max(0, index + (e.key === 'ArrowDown' ? 1 : -1)))
            setIndex(next)
            e.currentTarget.querySelectorAll<HTMLButtonElement>('.jcd-shot')[next]?.focus()
          }}>
            {draft.plan.shots.map((item, i) => {
              const mark = review.reviewed.includes(i)
              const assignment = bindings.find(a => a.index === i + 1)
              const thumb = assignment && byId.get(ids(assignment)[0])
              return <button className="jcd-shot" key={i} aria-current={index === i} onClick={() => setIndex(i)} title={item.title}>
                {thumb ? <img src={thumb.thumb} alt=""/> : <strong>{pad(i + 1)}</strong>}
                <span><b>{item.title}</b><small>{timecode(draft.timeline[i].start)}　{item.framing}</small></span>
                <small>{mark && <Check/>}{item.seconds}s</small>
              </button>
            })}
          </div>
        </div>
        <div className="jcd-detail">
          <div className="jcd-caption"><ScanLine/>镜头 {pad(index + 1)}
            <code>{timecode(span.start)} – {timecode(span.end)}</code>
            <button title="上一镜" disabled={!index} onClick={() => setIndex(index - 1)}><ArrowUp/></button>
            <button title="下一镜" disabled={index === draft.count - 1} onClick={() => setIndex(index + 1)}><ArrowDown/></button>
          </div>
          <div className="jcd-reading" ref={reading}>
            <h2>{shot.title}</h2>
            <div className="jcd-kinds"><span>{shot.framing}</span><span>{shot.movement}</span><span>{shot.seconds} 秒</span></div>
            <dl><dt>场次</dt><dd>{shot.scene}</dd>
              <dt>意图</dt><dd>{shot.intent}</dd>
              {shot.dialogue && <><dt>对白</dt><dd>{shot.dialogue}</dd></>}
            </dl>
            <div className="jcd-prompt">
              <strong>画面提示词<button title="复制本镜提示词" onClick={() => void copy(shot.prompt, '已复制本镜提示词。')}><Copy/>复制</button></strong>
              <p>{shot.prompt}</p>
            </div>
            {applied && entry && <div className="jcd-frames">
              {[[entry.first,'首帧'],[entry.last,'尾帧'],...(entry.references||[]).map(r=>[r.assetId,r.kind==='character'?'角色':r.kind==='location'?'场景':'道具'])].map(([id,role],n)=>{
                const media=id&&byId.get(id)
                return media?<a key={n} href={media.url} target="_blank" rel="noopener noreferrer" title={'查看原图 · '+media.name}>
                  <img src={media.thumb} alt={media.name}/><span>{role}</span></a>:null
              })}
            </div>}
          </div>
          {!applied && <div className="jcd-review-row">
            <button className="jcd-outline" disabled={blocked} onClick={() => modal('assets')}><ImagePlus/>{entry ? '调整素材' : '关联素材'}</button>
            <div className="jcd-thumbs">{entry && ids(entry).slice(0, 4).map((id, i) => {
              const a = byId.get(id)
              return a ? <img src={a.thumb} alt={a.name} key={i} title={a.name}/> : <AlertCircle key={i}/>
            })}</div>
            <button aria-pressed={reviewed} disabled={blocked} title={reviewed ? '取消本镜审阅标记' : '标记本镜已审阅'} onClick={toggleReview}><Check/>{reviewed ? '已审阅' : index + 1 === draft.count ? '标为已审' : '已审，下一镜'}</button>
          </div>}
        </div>
      </div>
      <div className="jcd-footer">
        {applied ? <>
          <span className="jcd-applied"><CheckCheck/>已追加到分镜 · v{draft.applied_rev}</span>
          <button onClick={batches}>批量制片<ArrowUpRight/></button>
          <button className="jcd-action" onClick={board}>打开分镜<ArrowRight/></button>
        </> : <>
          <span>已审 {review.reviewed.length} / {draft.count} 镜{review.assignments.length ? '　已配图 ' + review.assignments.length + ' 镜' : ''}</span>
          {invalidRefs && <button className="jcd-bad" onClick={() => setIndex(invalidRefs.index - 1)}>第 {invalidRefs.index} 镜素材已失效</button>}
          <button disabled={blocked} title="查看已有分镜" onClick={board}>查看画布<SquareArrowOutUpRight/></button>
          <button className="jcd-action" disabled={blocked || !!stale || !!invalidRefs} onClick={() => modal('apply')}><Plus/>追加到分镜</button>
        </>}
      </div>
    </> : busy || (!catalog && !syncError) ? <div className="jcd-loading"><LoaderCircle className="jcd-spin"/>{busy || '正在读取提案'}</div>
      : <Sample load={() => reuse(example, true)} importPlan={() => { setMethod('agent'); modal('import') }}/>}
  </section>

  const editing = edit?.shots[editAt]
  const prev = Math.max(0, offset - 20)
  const dialogTitle: Record<Panel, string> = {
    '': '', history: '提案历史', apply: '确认追加到分镜', import: '导入代理方案', edit: '修订提案并另存',
    assets: '第 ' + pad(index + 1) + ' 镜 · 关联项目素材', summary: '提案详情'
  }
  return <>
    <div className="jc-director">{editor}{workspace}</div>
    {panel && <Dialog title={dialogTitle[panel]} close={close} wide={panel !== 'apply'}>
      <div className="jcd-modal">
        {panel === 'history' && <>
          <div className="jcd-history-head">
            <strong>{pages} 份提案</strong>
            <button disabled={blocked} onClick={() => refresh(n => n + 1)}><RefreshCw/>刷新</button>
            <button disabled={blocked || offset === 0} onClick={() => setOffset(prev)} title="上一页"><ChevronLeft/></button>
            <small>{Math.floor(offset / 20) + 1} / {Math.max(1, Math.ceil(pages / 20))}</small>
            <button disabled={blocked || offset + 20 >= pages} onClick={() => setOffset(offset + 20)} title="下一页"><ChevronRight/></button>
          </div>
          {syncError && <Problem text={syncError}/>}
          <div className="jcd-history">
            {catalog?.plans.map(p => <button key={p.id} disabled={blocked} aria-current={p.id === draft?.id} onClick={() => void open(p.id)}>
              <span><b>{p.title}</b><small>{label(p)}　·　{stamp(p.created)}</small></span>
              <small>{p.count} 镜　{p.duration} 秒</small>
              {p.applied_rev != null ? <em><CheckCheck/>已追加</em> : <small>待审阅</small>}<ChevronRight/>
            </button>)}
            {!pages && <p>还没有提案。生成或导入的提案会保留在这里。</p>}
          </div>
        </>}
        {panel === 'summary' && draft && <>
          <h2>{draft.title}</h2><p>{draft.plan.summary}</p>
          {draft.warnings.map((text, i) => <Problem key={i} text={text}/>)}
          <div className="jcd-block"><strong>原始剧本</strong><p>{draft.brief.script}</p></div>
          {draft.brief.goal && <p>创作目标　{draft.brief.goal}</p>}
          {draft.brief.style && <p>视觉风格　{draft.brief.style}</p>}
          <div className="jcd-end"><small>{label(draft)} · {draft.duration} 秒</small>
            <button className="jcd-outline" onClick={() => { reuse(draft.brief); close() }}>沿用剧本</button>
            <button className="jcd-action" onClick={close}>继续审阅</button>
          </div>
        </>}
        {panel === 'apply' && draft && <>
          <h2>{draft.title}</h2>
          <p>在画布 v{draft.board_rev} 末尾新增 <b>{draft.count} 个镜头 · {draft.duration} 秒</b>。保留已有分镜，本次不会提交生成任务。</p>
          <div className="jcd-block">
            <strong>已审阅 {review.reviewed.length} / {draft.count} 镜</strong>
            <p>{review.assignments.length ? '将同时写入 ' + review.assignments.length + ' 个镜头的素材关联。' : '未指定参考图，可稍后在分镜画布补充。'}</p>
            {review.reviewed.length < draft.count && <p>还有 {draft.count - review.reviewed.length} 镜未标记，本次将一并追加。</p>}
          </div>
          {draft.warnings.map((text, i) => <Problem key={i} text={text}/>)}
          {stale && <Problem text="画布已更新。请返回并重新载入，核对后再追加。"/>}
          {applied && <Problem text="这份提案已追加到分镜。"/>}
          {invalidRefs && <Problem text="素材列表发生变化，请返回核对。"/>}
          <div className="jcd-end">
            <button className="jcd-outline" disabled={saving} onClick={close}>返回审阅</button>
            <button className="jcd-action" disabled={saving || !!stale || applied || !!invalidRefs}
              onClick={() => void apply()}>{saving ? <><LoaderCircle className="jcd-spin"/>正在追加</> : '确认追加'}</button>
          </div>
        </>}
        {panel === 'import' && <div className="jcd-import"
          onDragOver={e => { e.stopPropagation(); e.preventDefault() }} onDrop={e => {
            e.stopPropagation(); e.preventDefault()
            if (!saving) void importFile(e.dataTransfer.files[0])
          }}>
          <div className="jcd-import-bar">
            <strong>粘贴方案或拖入 JSON</strong>
            <button disabled={saving || !!issue} title={issue || '复制当前剧本和代理返回格式'} onClick={() => void copy(agentTask(brief), '已复制代理任务。')}><Copy/>复制代理任务</button>
            <input type="file" accept=".json,application/json" ref={file} hidden onChange={e => { void importFile(e.target.files?.[0]); e.target.value = '' }}/>
            <button className="jcd-outline" disabled={saving} onClick={() => file.current?.click()}><Upload/>选择 JSON 文件</button>
          </div>
          <textarea className="jcd-json" aria-label="代理方案 JSON" spellCheck={false} disabled={saving} maxLength={1000000} value={raw}
            placeholder={'支持含 brief 和 plan 的完整提案，或含 title、summary、shots 的方案对象。\n单独导入方案时会使用左侧剧本。'}
            onChange={e => { setRaw(e.target.value); setUseFile(true); setFormError('') }}/>
          {agent.embedded && <label className="jcd-check"><input type="checkbox" checked={useFile} disabled={saving} onChange={e => { setUseFile(e.target.checked); setFormError('') }}/>采用文件内的创作要求，保留左侧输入</label>}
          {agent.plan && <div className="jcd-block"><strong>{agent.plan.title}　·　{agent.plan.shots.length} 镜　·　{timing(agent.plan.shots)} 秒</strong><p>{agent.plan.summary}</p></div>}
          {(formError || agent.issue) && <Problem text={formError || agent.issue || ''}/>}
          <div className="jcd-end"><small>导入仅保存提案，不会调用模型或修改分镜。</small>
            <button disabled={saving || !agent.plan || !agent.brief || !!agent.issue} className="jcd-action"
              onClick={() => agent.plan && agent.brief && void create({ source: 'agent', plan: agent.plan, brief: agent.brief })}>
              {saving ? '正在保存' : '保存并审阅'}<ArrowRight/>
            </button>
          </div>
        </div>}
        {panel === 'edit' && edit && editing && draft && <>
          <div className="jcd-edit-grid">
            <label>提案标题<input maxLength={120} value={edit.title} disabled={saving} onChange={e => setEdit({ ...edit, title: e.target.value })}/></label>
            <label>选择修订的镜头<select disabled={saving} value={editAt} onChange={e => editIndex(+e.target.value)}>
              {edit.shots.map((s,i) => <option key={i} value={i}>{pad(i+1)}　{s.title}</option>)}
            </select></label>
            <label className="jcd-span">提案概述<textarea maxLength={2000} value={edit.summary} disabled={saving} rows={2} onChange={e => setEdit({ ...edit, summary: e.target.value })}/></label>
            <label>镜头标题<input maxLength={120} value={editing.title} disabled={saving} onChange={e => changeShot({ title: e.target.value })}/></label>
            <label>镜头时长（秒）<input type="number" min="1" max="60" value={editing.seconds || ''} disabled={saving} onChange={e => changeShot({ seconds: +e.target.value })}/></label>
            <label>景别<input maxLength={120} value={editing.framing} disabled={saving} onChange={e => changeShot({ framing: e.target.value })}/></label>
            <label>运镜<input maxLength={120} value={editing.movement} disabled={saving} onChange={e => changeShot({ movement: e.target.value })}/></label>
            <label>场次<input maxLength={240} value={editing.scene} disabled={saving} onChange={e => changeShot({ scene: e.target.value })}/></label>
            <label>对白<input maxLength={1000} value={editing.dialogue ?? ''} disabled={saving} onChange={e => changeShot({ dialogue: e.target.value })}/></label>
            <label className="jcd-span">意图<textarea maxLength={600} value={editing.intent} disabled={saving} rows={2} onChange={e => changeShot({ intent: e.target.value })}/></label>
            <label className="jcd-span">画面提示词<textarea maxLength={3000} value={editing.prompt} disabled={saving} rows={3} onChange={e => changeShot({ prompt: e.target.value })}/></label>
          </div>
          {!!formError && <Problem text={formError}/>}
          <div className="jcd-end"><small>修订版总时长 {editTotal} 秒，最多 180 秒。保留原提案，重新审阅与选图。</small>
            <button className="jcd-outline" disabled={saving} onClick={close}>取消</button>
            <button className="jcd-action" disabled={saving || editTotal < 1 || editTotal > 180 || JSON.stringify(edit) === JSON.stringify(draft.plan)}
              onClick={() => void create({ source: 'agent', plan: edit, brief: { ...draft.brief, duration: editTotal } })}>{saving ? '正在保存' : '另存提案'}</button>
          </div>
        </>}
        {panel === 'assets' && pick && <Pictures items={pictures} pick={pick} set={setPick} save={savePick} close={close}/>}
      </div>
    </Dialog>}
  </>
}

function Problem({ text }: { text: string }) {
  return <div className="jcd-problem" role="alert"><AlertCircle/><span>{text}</span></div>
}

function Pictures({ items, pick, set, save, close }: {
  items: Asset[]; pick: Assignment; set: (a: Assignment) => void; save: () => void; close: () => void
}) {
  const [kind, setKind] = useState<'first' | 'last' | Reference['kind']>('first')
  const [search, setSearch] = useState('')
  const selected = (k: typeof kind) => k === 'first' || k === 'last' ? [pick[k]].filter(Boolean) :
    (pick.references ?? []).filter(ref => ref.kind === k).map(ref => ref.assetId)
  const chosen = selected(kind)
  const matches = items.filter(a => (a.name + ' ' + a.category).toLowerCase().includes(search.toLowerCase().trim()))
  const role = { first: '首帧', last: '尾帧', ...categories }
  const roles = ['first', 'last', ...kinds] as const
  const full = (pick.references?.length ?? 0) >= 24
  function toggle(id: string, k = kind) {
    if (k === 'first' || k === 'last') {
      set({ ...pick, [k]: pick[k] === id ? undefined : id })
    } else {
      const refs = pick.references ?? []
      const references = selected(k).includes(id) ? refs.filter(r => r.kind !== k || r.assetId !== id) : [...refs, { kind: k, assetId: id }]
      if (references.length <= 24) set({ ...pick, references })
    }
  }
  return <>
    <div className="jcd-roles">
      {roles.map(k => <button key={k} aria-pressed={kind === k} onClick={() => setKind(k)}>{role[k]}
        {!!selected(k).length && <small>{selected(k).length}</small>}</button>)}
      <label><Search/><input value={search} aria-label="搜索项目图片" placeholder="搜索项目图片" onChange={e => setSearch(e.target.value)}/></label>
    </div>
    <div className="jcd-pictures">
      {matches.map(a => <button key={a.id} title={a.name} aria-pressed={chosen.includes(a.id)} onClick={() => toggle(a.id)}
        disabled={kind !== 'first' && kind !== 'last' && !chosen.includes(a.id) && full}>
        <img src={a.thumb} alt="" loading="lazy"/><span>{a.name}</span>{chosen.includes(a.id) && <i><Check/></i>}
      </button>)}
      {!matches.length && <p>{items.length ? '没有匹配的图片' : '当前项目还没有图片。可先将图片导入素材库，再回到这里关联。'}</p>}
    </div>
    {assigned(pick) && <div className="jcd-tags">
      {roles.flatMap(k => selected(k).map(id => id && <button key={k + id} title="解除关联" onClick={() => toggle(id, k)}>
        {role[k]}<span>{items.find(a => a.id === id)?.name ?? '图片已失效'}</span><X/></button>))}
    </div>}
    <div className="jcd-end">
      <small>{full ? '已达到 24 张参考图上限。' : '首尾帧各选一张，角色、场景、道具可多选。确认追加后写入画布。'}</small>
      <button onClick={close}>取消</button>
      <button className="jcd-action" onClick={save} disabled={ids(pick).some(id => !items.some(a => a.id === id))}>确认关联</button>
    </div>
  </>
}

function Sample({ load, importPlan }: { load: () => void; importPlan: () => void }) {
  return <div className="jcd-sample">
    <div>
      <div className="jcd-sample-label"><Film/>拆镜示例　/　12 秒</div>
      <h1>从一段剧本到三个镜头</h1>
      <p>把渡船离岸、雾起和灯塔亮起，分别交给三个景别。</p>
      <div className="jcd-strip">
        {['渡船离岸', '雾过船舷', '灯塔亮起'].map((title, i) =>
          <div key={title}><Harbor frame={i}/><div><small>0{i + 1}</small><strong>{title}</strong><span>{['远景', '近景', '全景'][i]}</span></div></div>
        )}
      </div>
      <div className="jcd-sample-end">
        <button className="jcd-outline" onClick={load}>试用这段剧本<ArrowRight/></button>
        <button onClick={importPlan}><FileJson/>已有 JSON，直接导入</button>
      </div>
    </div>
  </div>
}

// A small, original framing study for the empty workspace. These are never project assets.
function Harbor({ frame }: { frame: number }) {
  return <svg viewBox="0 0 300 170" aria-hidden="true" className="jcd-harbor">
    <defs>
      <linearGradient id={'jcd-sky' + frame} x1="0" y1="0" x2="0" y2="1">
        <stop offset="0" stopColor={['#293e50', '#637c88', '#203444'][frame]}/>
        <stop offset="1" stopColor={['#d9c2a2', '#bfc5c0', '#7d99a5'][frame]}/>
      </linearGradient>
      <linearGradient id={'jcd-sea' + frame} x1="0" y1="0" x2="0" y2="1">
        <stop offset="0" stopColor="#617989"/><stop offset="1" stopColor="#253640"/>
      </linearGradient>
    </defs>
    <rect width="300" height="115" fill={'url(#jcd-sky' + frame + ')'}/>
    <path d="M0 75L22 76L58 95L92 91L126 101L187 100L222 89L260 92L300 81V117H0Z" fill="#435c6d" opacity=".5"/>
    <rect y="106" width="300" height="64" fill={'url(#jcd-sea' + frame + ')'}/>
    {Array.from({ length: 25 }, (_, i) => <path key={i} stroke="#d2e2dd" strokeOpacity=".31" strokeWidth={i % 3 === 0 ? 1.1 : .7}
      d={'M' + (i * 47 % 305 - 15) + ' ' + (108 + i * 21 % 60) + 'h' + (7 + i * 37 % 44)}/>)}
    {frame === 0 && <>
      <path fill="#243640" d="M0 77H12V85H34V92H59V103H84V109H0ZM96 115H174L162 124H104ZM102 115V104H112V97H138V104H150L159 115Z"/>
      <path d="M110 108h34M117 100h14" stroke="#ffe4ab" strokeWidth="3" strokeDasharray="4 2"/>
      <path d="M100 122L11 129L87 126L44 132L113 125Z" fill="#cbd4cd" opacity=".6"/>
      <path d="M124 98V82M117 88H131" stroke="#243640" strokeWidth="2"/>
      <circle cx="227" cy="68" r="10" fill="#f8dca1" opacity=".85"/>
    </>}
    {frame === 1 && <>
      <path d="M0 60L300 80V117L0 126Z" fill="#c7c9c3" opacity=".54"/>
      <path d="M-1 112L300 84M34 109V170M160 97V170M255 89V170" stroke="#293e49" strokeWidth="7"/>
      <path d="M-2 108L300 80" stroke="#a8b0a9" strokeWidth="2"/>
      <path d="M0 142L300 103V170H0Z" fill="#172932"/>
      <path d="M0 149L300 110" stroke="#456070" strokeWidth="3"/>
      <g fill="#f6db9e" opacity=".7"><circle cx="47" cy="88" r="2.5"/><circle cx="65" cy="86" r="1.7"/><circle cx="230" cy="80" r="1.6"/></g>
    </>}
    {frame === 2 && <>
      <path d="M130 114L179 94L215 93L237 84L300 96V125Z" fill="#182b36"/>
      <path d="M197 97L202 56H213L220 97Z" fill="#c4c4ad"/>
      <path d="M197 62H218M200 59V46H215V59" stroke="#172c37" strokeWidth="3"/>
      <path d="M196 46L208 36L220 46Z" fill="#172c37"/>
      <path d="M209 51L-5 67V111L209 54Z" fill="#fae5a5" opacity=".52"/>
      <circle cx="207" cy="53" r="5" fill="#fff2bb"/>
      <path d="M192 116L218 117L208 120L222 122L190 124L211 127L180 128L199 133L188 137L214 135" stroke="#efd395" opacity=".65" fill="none"/>
    </>}
    <path d="M12 25V12H25M275 12H288V25M12 145V158H25M275 158H288V145" stroke="white" opacity=".7" fill="none"/>
  </svg>
}
