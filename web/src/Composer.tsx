import { useEffect, useRef, useState, type DragEvent, type ReactNode } from 'react'
import {
  Aperture, ArrowLeftRight, BookMarked, Check, ChevronDown, ChevronLeft, ChevronRight, CircleAlert,
  Clock3, Copy, Expand, FolderOpen, Gpu, Image as Photo, ImagePlus, Layers3,
  ListVideo, LoaderCircle, Orbit, Play, Plug, Plus, RotateCcw, Search,
  Settings2, Sparkles, Terminal, Upload, Video, X, ZoomIn,
} from 'lucide-react'
import { fmt, fresh, money, providers, ready, statusLabel, type Init, type Job, type Model, type Spec, type State } from './model'
import type { Asset } from './types'
import { api } from './sync'
import './composer.css'

type Props = {
  init: Init
  state: State
  spec: Spec
  specs?: Record<Asset['kind'], Spec>
  change: (spec: Spec, kind?: Asset['kind']) => void
  switchKind: (kind: Asset['kind']) => void
  choose: (index: number) => void
  toast: (message: string) => void
  queue: () => void
  refresh: () => void
  library: () => void
  selected?: Asset
  select?: (asset: Asset) => void
  monitor?: ReactNode
  settings?: () => void
  upload?: () => void
  openLibrary?: () => void
}

type Quote = { id: string; price: number | null; expires: number; budget_hint?: string; source_label?: string }
type Pending = Quote & { spec: Spec; model: Model }
type Modal = 'models' | 'prompt' | 'confirm' | 'image' | 'reuse' | null
const kindName = { video: '视频', image: '图片' }
const selfHosted = (m: Model) => m.provider === 'comfyui'
const openaiImage = (m: Model) => m.provider === 'openai_image'
const codex = (m: Model) => m.provider === 'codex_local'
const paired = (m: Model) => m.kind === 'video' && !m.reference_mode
const origin = (m: Model) => selfHosted(m) ? 'ComfyUI · 自托管' : codex(m) ? '本机 Codex · 账号额度'
  : openaiImage(m) ? m.source_label || 'OpenAI 兼容接口' : providers[m.provider] + ' · 云端'
const connected = (init: Init, m: Model) => selfHosted(m) ||
  !!init.connections[codex(m) ? 'codex' : m.provider.startsWith('mxb_') ? 'mxb' : m.provider]?.ready
const billText = (m: Model, price?: number | null) => selfHosted(m) ? '自托管'
  : openaiImage(m) && price == null ? '费用未知' : money(price, m.id)
const showValue = (v: string) => v === 'auto' ? '自动' : v
const bLine = 'kling-v4.5-preview-line-b1080'
const followsFrame = (m: Model, spec: Spec) => m.provider === 'mxb_video' && m.id !== bLine && !!spec.inputs[0]
const displayRatio = (m: Model, spec: Spec) => followsFrame(m, spec) ? '跟随首帧' : showValue(spec.ratio)
const role = (m: Model, index: number) => paired(m) ? (index === 0 ? '首帧' : '尾帧')
  : openaiImage(m) ? '图 ' + (index + 1)
  : m.id === 'comfy-moss-edit' && !index ? '原图' : '参考 ' + (index + 1)
const terms = (m: Model) => {
  if (!m.max_inputs) return '纯文生图'
  if (openaiImage(m)) return '文生图 · 改图 · 多图参考'
  if (m.id === 'comfy-moss-edit') return '原图 + 3 张参考'
  if (!paired(m)) return (m.min_inputs ? m.min_inputs + '–' : '最多 ') + m.max_inputs + ' 张参考'
  return (m.min_inputs ? '首帧必填' : '可纯文生') + (m.allows_last ? ' · 支持尾帧' : ' · 可加首帧')
}

function ModelMark({ model }: { model: Model }) {
  const Icon = selfHosted(model) ? Gpu : openaiImage(model) ? Plug : codex(model) ? Terminal : model.provider === 'grsai' ? Orbit : Aperture
  return <span className="mk-mark" data-source={model.provider}><Icon size={20}/></span>
}

function Overlay({ title, close, children, mode, locked = false }: {
  title: string; close: () => void; children: ReactNode; mode: string; locked?: boolean
}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const dialog = ref.current!
    dialog.showModal()
    dialog.querySelector<HTMLElement>('[data-focus]')?.focus()
    return () => dialog.close()
  }, [])
  return <dialog className="mk-modal" data-mode={mode} role="dialog" aria-label={title} ref={ref}
    onKeyDown={e => { if (e.key === 'Escape') e.stopPropagation() }}
    onCancel={e => { e.preventDefault(); if (!locked) close() }}
    onMouseDown={e => { if (e.target === e.currentTarget && !locked) close() }}>
    <div className="mk-modal-content">
      <div className="mk-modal-head"><strong>{title}</strong>
        <button className="mk-icon" title="关闭" aria-label="关闭" disabled={locked} onClick={close}><X size={19}/></button>
      </div>
      {children}
    </div>
  </dialog>
}

function ModelBrowser({ init, active, choose, close, getDraft }: {
  init: Init; active: Model; choose: (model: Model, draft: Spec, reduce: boolean) => void
  close: () => void; getDraft: (model: Model) => Spec
}) {
  const [query, setQuery] = useState('')
  const [kind, setKind] = useState('全部')
  const [route, setRoute] = useState('')
  const [conflict, setConflict] = useState<Model>()
  const normalize = (s: string) => s.toLowerCase().replace(/[\s·_-]/g, '')
  const filtered = init.models.filter(m => {
    if (kind !== '全部' && kindName[m.kind] !== kind) return false
    if (route && !m.provider.startsWith(route)) return false
    const keys = [m.name, m.id, origin(m), terms(m), kindName[m.kind], ...m.resolutions, m.note].join(' ')
    return query.trim().split(/\s+/).every(word => normalize(keys).includes(normalize(word)))
  }).sort((a, b) => Number(b.kind === active.kind) - Number(a.kind === active.kind))

  function pick(m: Model) {
    const draft = getDraft(m)
    const count = draft.inputs.filter(Boolean).length
    if (count > m.max_inputs || (count && paired(m) && !m.allows_last && !draft.inputs[0])) {
      setConflict(m)
      return
    }
    choose(m, draft, false)
  }

  return <Overlay title="选择生成模型" mode="models" close={close}>
    <div className="mk-filter-row">
      <label className="mk-search"><Search size={17}/>
        <input data-focus value={query} placeholder="搜索模型、服务商或能力" aria-label="搜索模型"
          onChange={e => { setQuery(e.target.value); setConflict(undefined) }}/>
        {query && <button className="mk-icon" title="清空搜索" onClick={() => { setQuery(''); setConflict(undefined) }}><X size={15}/></button>}
      </label>
      <label className="mk-route"><select aria-label="服务来源" value={route}
        onChange={e => { setRoute(e.target.value); setConflict(undefined) }}>
        <option value="">全部来源</option><option value="comfyui">ComfyUI · 自托管</option>
        <option value="openai_image">OpenAI 兼容接口</option>
        <option value="mxb">漫小白 · 云端</option><option value="grsai">GRSAI · 云端</option>
        <option value="codex_local">本机 Codex</option>
      </select><ChevronDown size={14}/></label>
    </div>
    <div className="mk-browse-tabs">
      {['全部', '视频', '图片'].map(k => <button key={k} aria-pressed={k === kind}
        onClick={() => { setKind(k); setConflict(undefined) }}>{k}</button>)}
      <span>{filtered.length} 个模型</span>
    </div>
    <div className="mk-model-scroll">
      {filtered.map(m => {
        const values = Object.values(m.prices)
        const price = values.length ? Math.min(...values) : null
        return <button className="mk-model-item" key={m.id} aria-pressed={active.id === m.id} onClick={() => pick(m)}>
          <ModelMark model={m}/>
          <span className="mk-model-name"><b>{m.name}</b><small>{origin(m)}{!connected(init, m) && ' · 未配置'}</small></span>
          <span className="mk-capability"><span>{kindName[m.kind]} · {m.resolutions.map(showValue).join(' / ')}</span>
            <small>{terms(m)}</small></span>
          <span className="mk-price">{billText(m, price)}{new Set(values).size > 1 ? ' 起' : ''}</span>
          <span className="mk-checked">{active.id === m.id && <Check size={16}/>}</span>
        </button>
      })}
      {!filtered.length && <div className="mk-empty">没有匹配的模型
        <button onClick={() => { setQuery(''); setKind('全部'); setRoute('') }}>清除筛选</button>
      </div>}
    </div>
    {conflict && <div className="mk-conflict">
      <p>{conflict.name} {conflict.max_inputs ? '最多可用 ' + conflict.max_inputs + ' 张图片，切换时将按顺序保留。' : '不支持参考图，切换时将移除当前参考图。'}素材库中的原件会保留。</p>
      <div className="mk-actions"><button className="mk-minor" onClick={() => setConflict(undefined)}>取消</button>
        <button className="mk-primary" onClick={() => choose(conflict, getDraft(conflict), true)}>确认切换</button>
      </div>
    </div>}
  </Overlay>
}

function Progress({ state, queue }: Pick<Props, 'state' | 'queue'>) {
  const items = ready(state)
  const job = items[0] ?? state.jobs.find(j => j.status === 'unknown') ?? state.jobs[0]
  const active = !!items.length
  return <button className="mk-progress" onClick={queue} title={job?.message || '查看生成任务'}>
    {active ? <LoaderCircle className="mk-spin" size={15}/> : <ListVideo size={16}/>}
    <span>{active ? (statusLabel[job.status] || job.status) + (items.length > 1 ? ' · ' + items.length : '')
      : job?.status === 'unknown' ? '待核查' : '生成任务'}</span>
    {active && job.progress>5 && <><progress aria-label="任务进度" value={job.progress} max={100}/><b>{job.progress}%</b></>}
    <ChevronRight size={14}/>
  </button>
}

function AssetRail({ state, selected, select, upload, openLibrary, queue, useImage, useJob, current, section, setSection }: {
  useImage: (a: Asset) => void; useJob: (job: Job) => void; current: Model; section: string; setSection: (s: string) => void
} & Pick<Props, 'state' | 'selected' | 'select' | 'upload' | 'openLibrary' | 'queue'>) {
  const track = useRef<HTMLDivElement>(null)
  const [edges, setEdges] = useState({ left: false, right: true })
  const [kind, setKind] = useState('all')
  const products = new Set([...state.jobs.flatMap(j => j.results), ...state.events.filter(e => e.stage === '生成').flatMap(e => e.outputs)])
  const results = state.assets.filter(a => products.has(a.id))
  const assets = (section === 'results' ? results : state.assets).filter(a => kind === 'all' || a.kind === kind)
  const selectedJob = selected && state.jobs.find(j => j.results.includes(selected.id))
  const visible = assets.some(a => a.id === selected?.id)

  useEffect(() => {
    const el = track.current!
    const check = () => setEdges({ left: el.scrollLeft > 2, right: el.scrollLeft + el.clientWidth < el.scrollWidth - 2 })
    const wheel = (e: WheelEvent) => {
      if (e.ctrlKey || e.shiftKey || Math.abs(e.deltaX) >= Math.abs(e.deltaY) || el.scrollWidth <= el.clientWidth) return
      e.preventDefault()
      el.scrollLeft += e.deltaY * (e.deltaMode === 1 ? 20 : 1)
    }
    const resize = new ResizeObserver(check)
    resize.observe(el)
    el.addEventListener('scroll', check)
    el.addEventListener('wheel', wheel, { passive: false })
    check()
    return () => {
      resize.disconnect()
      el.removeEventListener('scroll', check)
      el.removeEventListener('wheel', wheel)
    }
  }, [assets.length])
  useEffect(() => {
    const el = track.current!
    const active = el.querySelector<HTMLElement>('[aria-current="true"]')
    if (active) active.scrollIntoView({ block: 'nearest', inline: 'nearest' })
    else el.scrollLeft = 0
  }, [selected?.id, section, kind, visible])
  const scroll = (direction: number) => track.current?.scrollBy({ left: direction * track.current.clientWidth * .82, behavior: 'smooth' })

  return <section className="mk-rail" aria-label="项目素材与生成结果">
    <div className="mk-rail-head">
      <button aria-pressed={section === 'assets'} onClick={() => { setSection('assets'); setKind('all') }}>项目素材 <small>{state.assets.length}</small></button>
      <button aria-pressed={section === 'results'} onClick={() => { setSection('results'); setKind('all') }}>生成结果 <small>{results.length}</small></button>
      <label className="mk-kind-filter"><select value={kind} onChange={e => setKind(e.target.value)} aria-label="按素材类型筛选">
        <option value="all">全部</option><option value="video">视频</option><option value="image">图片</option>
      </select><ChevronDown size={13}/></label>
      <div className="mk-grow"/>
      {selectedJob && <button className="mk-use-job" onClick={() => useJob(selectedJob)} title="复用当前结果的参数"><RotateCcw size={14}/>复用参数</button>}
      <Progress state={state} queue={queue}/>
      {upload && <button className="mk-icon" title="导入本地素材" aria-label="导入本地素材" onClick={upload}><Upload size={16}/></button>}
      {openLibrary && <button className="mk-icon" title="展开素材库" aria-label="展开素材库" onClick={openLibrary}><FolderOpen size={17}/></button>}
    </div>
    <div className="mk-gallery">
      <div className="mk-track" ref={track}>
        {assets.map(a => <div key={a.id} className="mk-tile">
          <button aria-current={selected?.id === a.id} title={a.name} onClick={() => select?.(a)} draggable
            onDragStart={e => { e.dataTransfer.setData('application/jingchang', a.id); e.dataTransfer.effectAllowed = 'copy' }}>
            <span><img draggable={false} src={a.thumb} alt="" loading="lazy"/>
              <small>{a.kind === 'video' ? <><Play size={10} fill="currentColor"/>{fmt(Math.round(a.duration))}</> : a.category}</small>
            </span>
            <em>{a.name}</em>
          </button>
          {a.kind === 'image' && current.max_inputs > 0 && <button className="mk-add-from-rail" onClick={() => useImage(a)}
            aria-label={(paired(current) ? '设为首帧 ' : '添加参考图 ') + a.name} title={paired(current) ? '设为首帧' : '添加参考图'}><Plus size={15}/></button>}
        </div>)}
        {!assets.length && <div className="mk-empty">
          {kind !== 'all' ? '没有匹配的素材' : section === 'results' ? '生成的图片和视频会保存在这里' : '暂无项目素材'}
          {kind !== 'all' ? <button onClick={() => setKind('all')}>查看全部</button> :
            section === 'results' ? <button onClick={queue}>查看任务</button> : <button onClick={upload}>导入本地素材</button>}
        </div>}
      </div>
      {edges.left && <button className="mk-page mk-left" onClick={() => scroll(-1)} title="上一组素材"><ChevronLeft size={17}/></button>}
      {edges.right && <button className="mk-page mk-right" onClick={() => scroll(1)} title="下一组素材"><ChevronRight size={17}/></button>}
    </div>
  </section>
}

function Approval({ pending, paused, busy, close, approve, revise }: {
  pending: Pending; paused: boolean; busy: boolean; close: () => void; approve: () => void; revise: () => void
}) {
  const { spec, model, expires, price } = pending
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [])
  const remaining = Math.max(0, Math.ceil(expires - now / 1000))
  const source = pending.source_label || origin(model)
  const label = selfHosted(model) ? '确认使用 ComfyUI' : codex(model) ? '确认使用 Codex 额度'
    : openaiImage(model) && price == null ? '接受未知费用并生成一次'
    : price == null ? '确认按平台账单生成一次' : '确认付费生成一次'
  return <Overlay title="确认本次生成" mode="confirm" close={close} locked={busy}>
    <div className="mk-confirm-body">
      <div className="mk-confirm-head"><ModelMark model={model}/>
        <div className="mk-model-name"><b>{model.name}</b><small>{source}</small></div>
        <div className="mk-bill"><small>{price != null && !selfHosted(model) ? '预估费用' : '计费方式'}</small>
          <strong>{billText(model, price)}</strong></div>
      </div>
      {pending.budget_hint && <p role="note" className="mk-budget-hint">{pending.budget_hint}</p>}
      <div className="mk-confirm-params">
        <span>{kindName[model.kind]} · 1 次</span><span>{displayRatio(model, spec)}</span><span>{showValue(spec.resolution)}</span>
        {model.kind === 'video' && <span>{spec.duration} 秒</span>}
      </div>
      {!!spec.inputs.length && <div className="mk-confirm-refs">{spec.inputs.map((id, i) =>
        <figure key={i}><img src={'/thumb/' + id} alt=""/><figcaption>{role(model, i)}</figcaption></figure>)}</div>}
      <pre className="mk-summary">{spec.prompt}</pre>
      <p className="mk-caution"><CircleAlert size={16}/>{selfHosted(model)
        ? '将把提示词和所选图片传给自托管的 ComfyUI，可在本机运行或经隧道连接。计算资源费用由你承担。'
        : openaiImage(model) ? '将把提示词' + (spec.inputs.length ? '和所选原图' : '') + '发送到' + source +
          '。本次没有报价，可能产生费用。请先核对服务端配置与计费规则。'
        : codex(model) ? '本机 CLI 将把提示词和参考图发给 Codex，消耗当前登录账号额度。'
        : '将把提示词和所选图片发给 ' + providers[model.provider] + '。' +
          (price == null ? '本次未取得单价，实际费用以平台账单为准。' : '预估费用以平台实际账单为准。') + '审核拒绝也可能扣费。'}</p>
    </div>
    <div className="mk-actions">
      <small><Clock3 size={13}/>{remaining ? '有效期 ' + fmt(remaining) : '预检已过期'}</small>
      <button className="mk-minor" disabled={busy} onClick={close}>返回修改</button>
      <button className="mk-primary" disabled={busy || paused} onClick={remaining ? approve : revise}>
        {busy ? '提交中…' : paused ? '已暂停' : remaining ? label : '重新预检'}
      </button>
    </div>
  </Overlay>
}

export function Composer(props: Props) {
  const { init, state, spec, specs, change, switchKind, choose, toast, queue, refresh, library, settings, monitor } = props
  const model = init.models.find(m => m.id === spec.model)!
  const video = model.kind === 'video'
  const frames = paired(model)
  const inputs = spec.inputs.filter(Boolean)
  const asset = (id: string) => state.assets.find(a => a.id === id && a.kind === 'image')
  const [modal, show] = useState<Modal>(null)
  const [picture, setPicture] = useState<Asset>()
  const [reuse, setReuse] = useState<Job>()
  const [pending, setPending] = useState<Pending>()
  const [busy, setBusy] = useState(false)
  const [section, setSection] = useState('assets')
  const [over, setOver] = useState(-1)
  const [copied, setCopied] = useState(false)
  const requestLock = useRef(false)
  const prompt = useRef<HTMLTextAreaElement>(null)
  const previewArea = useRef<HTMLDivElement>(null)
  const editor = useRef<HTMLDivElement>(null)
  const latest = useRef(spec)
  latest.current = spec
  const online = connected(init, model)
  const estimate = model.prices[spec.resolution]
  useEffect(() => {
    if (modal) previewArea.current?.querySelector('video')?.pause()
  }, [modal])
  const frameWarning = spec.model === bLine && inputs.some(id => {
    const a = asset(id)
    const [w, h] = spec.ratio.split(':').map(Number)
    return a && (a.width - a.height) * (w - h) < 0
  })
  const close = () => show(null)
  const update = (values: Partial<Spec>) => change({ ...spec, ...values })
  const getDraft = (m: Model) => specs?.[m.kind] || (m.kind === model.kind ? spec : fresh(m))

  function selectModel(next: Model, draft: Spec, reduce: boolean) {
    const previous = init.models.find(m => m.id === draft.model)
    const refs = reduce || !paired(next) ? draft.inputs.filter(Boolean) : draft.inputs
    const nextSpec = fresh(next, draft.prompt, refs)
    if (next.ratios.includes(draft.ratio)) nextSpec.ratio = draft.ratio
    if (next.resolutions.includes(draft.resolution)) nextSpec.resolution = draft.resolution
    if (next.durations.includes(draft.duration)) nextSpec.duration = draft.duration
    change(nextSpec, next.kind)
    if (previous && refs.length && paired(previous) !== paired(next)) {
      toast(paired(next) ? '图片已按顺序设为首尾帧，请核对' : '图片已改为角色或场景参考，请核对顺序')
    }
    close()
    if (next.kind !== model.kind) editor.current?.scrollTo(0, 0)
  }

  function place(index: number, id: string) {
    if (!asset(id)) return toast('请先从视频截取画面，再添加为参考图')
    if (index >= model.max_inputs) return toast('参考图数量已达模型上限')
    const list = [...spec.inputs]
    list[index] = id
    update({ inputs: Array.from(list, item => item || '') })
  }

  function swap(a: number, b: number) {
    const list = [...spec.inputs]
    const old = list[a]
    list[a] = list[b] || ''
    list[b] = old || ''
    update({ inputs: list })
  }

  function remove(index: number) {
    const list = [...spec.inputs]
    if (frames) list[index] = ''
    else list.splice(index, 1)
    update({ inputs: list })
  }

  function drop(e: DragEvent<HTMLDivElement>, index: number) {
    if (!e.dataTransfer.types.includes('application/jingchang')) return
    e.preventDefault()
    e.stopPropagation()
    setOver(-1)
    const from = e.dataTransfer.getData('application/jingchang-slot')
    if (from && (!/^\d+$/.test(from) || spec.inputs[Number(from)] !== e.dataTransfer.getData('application/jingchang'))) return
    if (from && spec.inputs[index]) return swap(Number(from), index)
    if (from && !frames) {
      const list = [...inputs]
      list.push(...list.splice(Number(from), 1))
      update({ inputs: list })
    } else if (from) swap(Number(from), index)
    else place(index, e.dataTransfer.getData('application/jingchang'))
  }

  function useImage(a: Asset) {
    if (!frames && inputs.includes(a.id)) return toast('这张图已经在参考列表中')
    if (!frames && inputs.length >= model.max_inputs) return toast('参考图数量已达模型上限')
    place(frames ? 0 : inputs.length, a.id)
    toast(frames ? '已设为首帧' : '已加入参考图')
  }

  function insertPicture(i: number) {
    const field = prompt.current!
    const text = '<Picture ' + (i + 1) + '>'
    const cursor = field.selectionStart + text.length
    update({ prompt: spec.prompt.slice(0, field.selectionStart) + text + spec.prompt.slice(field.selectionEnd) })
    requestAnimationFrame(() => { field.focus(); field.setSelectionRange(cursor, cursor) })
  }

  async function copyText() {
    try {
      await navigator.clipboard.writeText(spec.prompt)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1600)
    } catch {
      prompt.current?.select()
      toast('浏览器未允许复制，可手动复制所选文字')
    }
  }

  async function preview() {
    if (requestLock.current || state.paused) return
    if (!online) return settings ? settings() : toast('请先在连接设置中检查登录或密钥')
    if (!spec.prompt.trim()) {
      prompt.current?.focus()
      return toast('请填写提示词')
    }
    if (frames && !spec.inputs[0] && (model.min_inputs || spec.inputs[1])) return toast('请先选择首帧')
    if (inputs.length < model.min_inputs) return toast(spec.model === 'comfy-moss-edit' ? '请先选择要编辑的原图' : '请添加参考图')
    if (inputs.length > model.max_inputs) return toast('参考图过多，请移除多余的图片')
    if (inputs.some(id => !asset(id))) return toast('部分图片已不可用，请重新选择')
    if (frameWarning) return toast('可灵 B 线的画幅和首尾帧横竖方向需要一致')
    const request = { ...spec, inputs }
    requestLock.current = true
    setBusy(true)
    try {
      const quote = await api<Quote>('/p/' + state.project.id + '/preview', request)
      refresh()
      if (latest.current !== spec) return toast('草稿已修改，请按最新参数重新预检')
      setPending({ ...quote, spec: request, model })
      show('confirm')
    } catch (e) {
      toast((e as Error).message)
    } finally {
      setBusy(false)
      requestLock.current = false
    }
  }

  async function confirm() {
    if (!pending || requestLock.current || state.paused) return
    if (Date.now() >= pending.expires * 1000) return toast('预检已过期，请重新核对')
    if (pending.spec.model !== spec.model || pending.spec.prompt !== spec.prompt ||
        pending.spec.duration !== spec.duration || pending.spec.resolution !== spec.resolution ||
        pending.spec.ratio !== spec.ratio || JSON.stringify(pending.spec.inputs) !== JSON.stringify(inputs)) {
      close()
      return toast('草稿已更改，请重新核对参数和费用')
    }
    setBusy(true)
    requestLock.current = true
    try {
      await api('/jobs/' + pending.id + '/confirm', { approved: true })
      setSection('results')
      queue()
    } catch (e) {
      toast((e as Error).message + '，请先查看任务记录，避免重复提交')
      refresh()
    } finally {
      close()
      setPending(undefined)
      setBusy(false)
      requestLock.current = false
    }
  }

  function frame(index: number) {
    const item = asset(spec.inputs[index])
    const label = role(model, index)
    const required = index < model.min_inputs
    const action = item ? '更换' : '选择'
    const heading = frames || index === 0 && model.id === 'comfy-moss-edit' ? label : item ? label : '添加参考图'
    return <div key={index} className="mk-slot" data-filled={!!item} data-over={over === index}
      onDragOver={e => {
        if (!e.dataTransfer.types.includes('application/jingchang')) return
        e.preventDefault()
        e.stopPropagation()
        setOver(index)
      }}
      onDragLeave={() => setOver(-1)} onDrop={e => drop(e, index)}>
      <button className="mk-frame" title={item?.name || action + heading} aria-label={action + heading}
        onClick={() => choose(index)} draggable={!!item} onDragStart={e => {
          if (!item) return
          e.dataTransfer.setData('application/jingchang', item.id)
          e.dataTransfer.setData('application/jingchang-slot', String(index))
          e.dataTransfer.effectAllowed = 'move'
        }} onDragEnd={() => setOver(-1)}>
        {item ? <img draggable={false} src={item.thumb} alt={item.name}/> : <ImagePlus size={19}/>}
        <span>{heading}{(frames || required) && <small>{required ? '必填' : '可选'}</small>}</span>
      </button>
      {item && <>
        <button className="mk-slot-view" title={'预览' + label} onClick={() => { setPicture(item); show('image') }}><ZoomIn size={14}/></button>
        <button className="mk-slot-remove" title={'移除' + label} onClick={() => remove(index)}><X size={14}/></button>
      </>}
    </div>
  }

  function setting(key: 'ratio' | 'resolution' | 'duration', label: string, values: (string | number)[]) {
    const locked = key === 'ratio' && followsFrame(model, spec)
    const fixed = locked || values.length === 1
    return <label className="mk-option">
      <span>{label}</span>
      <div className="mk-choice">
        <select aria-label={label} disabled={fixed} value={spec[key]} onChange={e =>
          update({ [key]: key === 'duration' ? Number(e.target.value) : e.target.value })}>
          {values.map(v => <option key={v} value={v}>{locked ? '跟随首帧' : key === 'duration' ? v + ' 秒' : showValue(String(v))}</option>)}
        </select>
        {!fixed && <ChevronDown size={14}/>}
      </div>
    </label>
  }

  const textArea = (expanded: boolean) => <textarea aria-label="提示词" data-focus={expanded || undefined}
    ref={expanded ? undefined : prompt} value={spec.prompt} onChange={e => update({ prompt: e.target.value })}
    placeholder={model.reference_mode ? '按参考图顺序指定角色与场景，再描述动作和镜头变化…'
      : openaiImage(model) && inputs.length ? '说明要修改哪张图、保留哪些内容，并按图号指定参考用途…'
      : model.id === 'comfy-moss-edit' ? '描述原图中要保留和修改的部分，注明每张参考图的用途…'
        : video ? '描述主体动作、镜头运动与环境变化…' : '描述主体、场景、构图和光线…'}/>
  const length = spec.prompt.length.toLocaleString() + ' 字符'
  const copy = <button className="mk-icon" disabled={!spec.prompt} title={copied ? '已复制' : '复制提示词'} onClick={copyText}>
    {copied ? <Check size={15}/> : <Copy size={15}/>}</button>
  const heading = frames ? (model.allows_last ? '首尾帧' : '起始画面') : model.reference_mode ? '角色与场景参考'
    : openaiImage(model) ? '改图与参考图' : '参考图'
  return <section className="jc-make">
    <aside className="mk-settings" aria-label="生成参数">
      <div className="mk-switch">
        {(['video', 'image'] as const).map(kind => <button key={kind} aria-pressed={model.kind === kind}
          onClick={() => { switchKind(kind); editor.current?.scrollTo(0, 0) }}>
          {kind === 'video' ? <Video size={17}/> : <Photo size={16}/>}{kindName[kind]}生成
        </button>)}
      </div>
      <div className="mk-editor" ref={editor}>
        <button className="mk-model" onClick={() => show('models')} aria-haspopup="dialog" title="选择生成模型">
          <ModelMark model={model}/>
          <span className="mk-model-name"><b>{model.name}</b>
            <small>{origin(model)}{!online && <em>待配置</em>}</small>
          </span>
          <ChevronDown size={17}/>
        </button>
        {model.max_inputs > 0 && <section className="mk-references">
          <div className="mk-field-title"><b>{heading}</b>
            {!frames && <span>{inputs.length} / {model.max_inputs}</span>}
            <div className="mk-grow"/>
            <button onClick={() => choose(frames ? (spec.inputs[0] && model.allows_last && !spec.inputs[1] ? 1 : 0)
              : Math.min(inputs.length, model.max_inputs - 1))}><Layers3 size={14}/>素材库</button>
          </div>
          {frames ? <div className="mk-pair">
            {frame(0)}
            {model.allows_last && <>
              <button className="mk-swap" aria-label="交换首尾帧" title="交换首尾帧" onClick={() => swap(0, 1)}
                disabled={!inputs.length}><ArrowLeftRight size={15}/></button>
              {frame(1)}
            </>}
          </div> : <div className="mk-refs">
            {Array.from({ length: Math.min(inputs.length + 1, model.max_inputs) }, (_, i) => frame(i))}
          </div>}
          {model.id === 'h3-omni' && !!inputs.length && <div className="mk-tokens">
            <span>插入引用</span>{inputs.map((id, i) => <button key={i} title={asset(id)?.name}
              onClick={() => insertPicture(i)}>{'<Picture ' + (i + 1) + '>'}</button>)}
          </div>}
        </section>}

        <section className="mk-prompt">
          <div className="mk-field-title"><b>提示词</b><div className="mk-grow"/>
            <button onClick={library}><BookMarked size={14}/>从库中选择</button>
          </div>
          <div className="mk-write">
            {textArea(false)}
            <div className="mk-write-tools"><small>{length}</small><div className="mk-grow"/>{copy}
              <button className="mk-icon" title="展开编辑" onClick={() => show('prompt')}><Expand size={15}/></button>
            </div>
          </div>
        </section>

        <div className="mk-options">
          {setting('ratio', '画幅', model.ratios)}
          {setting('resolution', '清晰度', model.resolutions)}
          {video && setting('duration', '时长', model.durations)}
        </div>
        {frameWarning && <div className="mk-invalid"><CircleAlert size={15}/>请将画幅与首尾帧调整为相同的横竖方向</div>}
        <p className="mk-hint">{model.note}</p>
      </div>
      <div className="mk-footer">
        <button className="mk-primary mk-submit" disabled={busy || state.paused} onClick={preview} title="检查并生成">
          {busy ? <LoaderCircle className="mk-spin" size={17}/> : !online ? <Settings2 size={17}/> : <Sparkles size={17}/>}
          {state.paused ? '已暂停新生成' : busy ? '正在预检…' : !online ? '配置模型连接' : '核对参数与费用'}
          <span>{billText(model, estimate)}</span>
        </button>
        <small>{state.paused ? '已提交的任务仍可查看进度' : selfHosted(model) ? '预检会检查自托管服务和模型，确认后才开始计算'
          : openaiImage(model) ? online ? '预检只检查本地配置与输入，确认后才会发送' : '在启动镜场的环境中配置接口和密钥，重启后生效'
          : !online ? '请先在模型连接中检查账号或密钥' : '预检不扣费，确认后才会提交生成'}</small>
      </div>
    </aside>
    <section className="mk-workspace" aria-label="生成预览与素材">
      <div ref={previewArea} className="mk-monitor">{monitor}</div>
      <AssetRail {...props} current={model} section={section} setSection={setSection} useImage={useImage}
        useJob={job => { setReuse(job); show('reuse') }}/>
    </section>

    {modal === 'models' && <ModelBrowser init={init} active={model} choose={selectModel} close={close} getDraft={getDraft}/>}
    {modal === 'image' && picture && <Overlay title={picture.name} close={close} mode="image">
      <img className="mk-image-view" src={picture.url} alt={picture.name}/>
      <div className="mk-actions"><small>{picture.width} × {picture.height}</small>
        <button className="mk-minor" onClick={() => { props.select?.(picture); close() }}>在预览区查看</button>
      </div>
    </Overlay>}
    {modal === 'prompt' && <Overlay title="编辑提示词" close={close} mode="prompt">
      {textArea(true)}<div className="mk-actions"><small>{length}</small>{copy}
        <button className="mk-primary" onClick={close}>完成</button></div>
    </Overlay>}
    {modal === 'confirm' && pending && <Approval pending={pending} paused={state.paused} busy={busy} close={close}
      approve={confirm} revise={() => { close(); void preview() }}/>}
    {modal === 'reuse' && reuse && <Overlay mode="reuse" title="复用生成参数" close={close}>
      <div className="mk-confirm-body"><b>{reuse.label}</b>
        <p>{showValue(reuse.spec.ratio)} · {showValue(reuse.spec.resolution)}{reuse.spec.duration ? ' · ' + reuse.spec.duration + ' 秒' : ''} · {reuse.spec.inputs.length} 张输入图</p>
        <pre className="mk-summary">{reuse.spec.prompt}</pre>
        <p>将替换对应类型的草稿，不会提交生成。</p>
      </div>
      <div className="mk-actions">
        <button className="mk-minor" onClick={close}>取消</button>
        <button className="mk-primary" onClick={() => {
          const m = init.models.find(x => x.id === reuse.spec.model)
          close()
          if (!m) return toast('该型号已不可用')
          change({ ...reuse.spec, inputs: [...reuse.spec.inputs] }, m.kind)
          editor.current?.scrollTo(0, 0)
        }}>填入草稿</button>
      </div>
    </Overlay>}
  </section>
}
