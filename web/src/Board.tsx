import { memo, useEffect, useMemo, useRef, useState } from 'react'
import {
  Background, BackgroundVariant, ConnectionMode, Handle, MarkerType, Position, ReactFlow,
  ReactFlowProvider, useReactFlow, useViewport, type Connection, type Edge, type Node,
  type NodeChange, type NodeProps, type Viewport, type XYPosition,
} from '@xyflow/react'
import {
  ArrowDown, ArrowUp, ArrowLeftRight, ArrowRight, BookOpen, Box, Check, ChevronDown, ChevronLeft, ChevronRight,
  Clapperboard, Clock3, Copy, FileInput, FileJson, FileSpreadsheet, Film, Hand, ImagePlus, Images, Keyboard,
  LayoutGrid, ListVideo, LocateFixed, MapPin, MessageSquareText, Minus, MousePointer2, PanelRightOpen, Plus,
  Redo2, Scan, Search, StickyNote, TableProperties, Trash2, Undo2, Unlink, Upload, UserRound, X,
} from 'lucide-react'
import type { Asset, BoardProps } from './types'
import { useDocument } from './sync'
import { parseScript, type ScriptShot } from './boardScript'
import {
  appendScript, categories, isShot, kinds, makeLink, shotCsv, shotPlan, shotText,
  slot, STEP_X, STEP_Y, swapShots, timecode, type Card, type Category, type Graph, type Reference,
} from './boardData'
import '@xyflow/react/dist/style.css'
import './board.css'
import Continuity from './Continuity'

type Snapshot = { graph: Graph; active: string }
type Stored = Snapshot & { viewport?: Viewport }
type StoryNode = Node<{ card: Card; index: number; poster?: Asset; ending?: Asset }, 'story'>
type Picker = 'first' | 'last' | 'prompt'
type Action = 'shot' | 'note' | 'continue' | 'copy'
type Inspector = 'visual' | 'script' | 'references'
const refIcons = { character: UserRound, location: MapPin, prop: Box }

const WIDTH = 300, HEIGHT = 248
const FIT = { padding: { x: '24px', y: '76px' }, minZoom: 0.06, maxZoom: 1.22 } as const
const MAX_ZOOM = 2.75
const OVERLAY = 1120
const motion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 210
const ports = [Position.Left, Position.Right, Position.Top, Position.Bottom]
const uid = () => crypto.randomUUID()
const number = (n: number) => String(n).padStart(2, '0')
const thumb = (a: Asset) => a.thumb || a.url
const cardHeight = (c: Card) => isShot(c) ? HEIGHT : 170

function inside(c: Card, view: Viewport, rect: DOMRect) {
  const x = c.position.x * view.zoom + view.x
  const y = c.position.y * view.zoom + view.y
  return x >= 12 && x + WIDTH * view.zoom <= rect.width - 12 &&
    y >= 62 && y + cardHeight(c) * view.zoom <= rect.height - 68
}

// A distant note or a previous large monitor should not make all shots illegible.
// This is viewport-only. It never rearranges cards or writes to the board.
function openingView(graph: Graph, rect: DOMRect, active: string, saved?: Viewport): Viewport {
  const { cards } = graph
  if (!cards.length) return { x: 0, y: 0, zoom: 1 }
  const focus = cards.find(c => c.id === active) || cards.find(isShot) || cards[0]
  let left = Infinity, top = Infinity, right = -Infinity, bottom = -Infinity
  for (const c of cards) {
    left = Math.min(c.position.x, left)
    top = Math.min(c.position.y, top)
    right = Math.max(c.position.x + WIDTH, right)
    bottom = Math.max(c.position.y + cardHeight(c), bottom)
  }
  const w = Math.max(1, rect.width - 48), h = Math.max(1, rect.height - 152)
  const all = Math.min(w / (right - left), h / (bottom - top), FIT.maxZoom)
  if (saved && saved.zoom >= 0.76 && saved.zoom <= MAX_ZOOM && inside(focus, saved, rect) &&
      (all < 0.72 || saved.zoom > FIT.maxZoom || cards.every(c => inside(c, saved, rect)))) return saved
  const zoom = Math.max(FIT.minZoom, all >= 0.72 ? all : Math.min(1, w / WIDTH, h / cardHeight(focus)))
  const offset = (a: number, b: number, center: number, available: number) => {
    const span = available / zoom
    return (b - a <= span) ? (a + b) / 2 : Math.max(a + span / 2, Math.min(center, b - span / 2))
  }
  return {
    x: rect.width / 2 - offset(left, right, focus.position.x + WIDTH / 2, w) * zoom,
    y: rect.height / 2 - offset(top, bottom, focus.position.y + cardHeight(focus) / 2, h) * zoom,
    zoom,
  }
}

function validBoard(entry: Stored) {
  const graph = entry?.graph
  if (!Array.isArray(graph?.cards) || !Array.isArray(graph?.links)) return false
  const ids = new Set<string>()
  for (const c of graph.cards) {
    if (!c || !c.id || typeof c.id !== 'string' || ids.has(c.id) || !['shot', 'note'].includes(c.kind) ||
        !Number.isFinite(c.position?.x) || !Number.isFinite(c.position?.y) || !Number.isFinite(c.seconds) ||
        typeof c.title !== 'string' || typeof c.text !== 'string') return false
    if ((c.scene != null && typeof c.scene !== 'string') || (c.dialogue != null && typeof c.dialogue !== 'string')) return false
    if (c.references != null && (!Array.isArray(c.references) || c.references.some(r =>
      !r || !kinds.includes(r.kind) || typeof r.assetId !== 'string' || !r.assetId))) return false
    ids.add(c.id)
  }
  return graph.links.every(l => !!l?.id && ids.has(l.source) && ids.has(l.target))
}

function freePosition(cards: Card[], center: XYPosition, origin?: Card) {
  const start = origin ? { x: origin.position.x + STEP_X, y: origin.position.y } : {
    x: Math.round(center.x - WIDTH / 2), y: Math.round(center.y - HEIGHT / 2),
  }
  const free = (p: XYPosition) => cards.every(c =>
    Math.abs(c.position.x - p.x) >= WIDTH + 22 || Math.abs(c.position.y - p.y) >= HEIGHT + 22)
  if (free(start)) return start
  const distance = (c: Card) => Math.hypot(start.x - c.position.x, start.y - c.position.y)
  const base = origin?.position || cards.reduce((a, b) => distance(a) < distance(b) ? a : b).position
  for (let radius = 1; ; radius++) {
    for (let n = 0; n <= radius; n++) {
      for (const [x, y] of [[n, radius], [radius, n], [-n, radius], [-radius, n],
        [n, -radius], [radius, -n], [-n, -radius], [-radius, -n]]) {
        const p = { x: base.x + x * STEP_X, y: base.y + y * STEP_Y }
        if (free(p)) return p
      }
    }
  }
}

const CardNode = memo(function CardNode({ data: { card, index, poster, ending }, selected }: NodeProps<StoryNode>) {
  const [tail, setTail] = useState(false)
  useEffect(() => { setTail(false) }, [poster?.id, ending?.id, selected])
  const frame = tail && ending ? ending : poster
  if (card.kind === 'note') return (
    <article className={'jb-note' + (selected ? ' jb-picked' : '')}>
      <strong><StickyNote size={16} />注释</strong>
      <p>{card.text || '双击写下注释'}</p>
    </article>
  )
  return (
    <article className={'jb-shot' + (selected ? ' jb-picked' : '')}>
      {ports.map(side => <Handle key={side} id={side} type="source" position={side}
        title="拖到另一镜头的圆点建立连接" />)}
      <div className={'jb-poster' + (!frame && (card.scene || card.dialogue) ? ' jb-script-poster' : '')}>
        {card.scene && <span className="jb-scene" title={card.scene}><MapPin size={13}/>{card.scene}</span>}
        {!frame && card.dialogue && <span className="jb-cue"><MessageSquareText size={15}/><span>{card.dialogue}</span></span>}
        {frame ? <img src={thumb(frame)} alt={frame.name} draggable={false} /> :
          <button className="jb-add-image nodrag nopan" title="选择首帧">
            <ImagePlus />{card.first ? '重新选择首帧' : '添加首帧'}
          </button>}
        {poster && ending && (selected
          ? <div className="jb-compare nodrag nopan" onClick={e => e.stopPropagation()} onDoubleClick={e => e.stopPropagation()}>
              <button aria-pressed={!tail} title="预览首帧" onClick={() => setTail(false)}>首帧</button>
              <button aria-pressed={tail} title="预览尾帧" onClick={() => setTail(true)}>尾帧</button>
            </div>
          : <small><Images size={14} />首尾帧</small>)}
        {!!card.references?.length && <small className="jb-count" title="关联的角色、场景和道具参考图">
          <Images size={14}/>{card.references.length}
        </small>}
      </div>
      <div className="jb-shot-head">
        <b>{number(index)}</b><strong>{card.title || '未命名镜头'}</strong>
        <span><Clock3 size={15} />{card.seconds} 秒</span>
      </div>
      <p title={card.text || card.dialogue || undefined}>{card.text || (frame && card.dialogue) || '双击编辑镜头提示词'}</p>
    </article>
  )
}, (a, b) => a.selected === b.selected && a.data.card === b.data.card &&
  a.data.index === b.data.index && a.data.poster === b.data.poster && a.data.ending === b.data.ending)
const nodeTypes = { story: CardNode }

function ZoomBar({ fit, focus, manual }: { fit: () => void; focus?: () => void; manual: () => void }) {
  const { zoomIn, zoomOut, zoomTo } = useReactFlow()
  const { zoom } = useViewport()
  return <div className="jb-control jb-zoom" role="group" aria-label="画布缩放">
    <button title="缩小" disabled={zoom <= FIT.minZoom} onClick={() => { manual(); void zoomOut({ duration: motion() }) }}><Minus /></button>
    <button title="还原到 100%" onClick={() => { manual(); void zoomTo(1, { duration: motion() }) }}>{Math.round(zoom * 100)}%</button>
    <button title="放大" disabled={zoom >= MAX_ZOOM} onClick={() => { manual(); void zoomIn({ duration: motion() }) }}><Plus /></button>
    <i />
    <button title="适应画布 Shift+1" onClick={fit}><Scan /></button>
    <button title="定位选中内容 Shift+2" disabled={!focus} onClick={focus}><LocateFixed /></button>
  </div>
}

function Shortcuts({ close }: { close: () => void }) {
  const modal = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const dialog = modal.current!
    dialog.showModal()
    return () => dialog.close()
  }, [])
  return <dialog ref={modal} className="jb-library jb-help" aria-label="画布操作"
    onCancel={close} onClick={e => { if (e.target === modal.current) close() }}>
    <div>
      <header><strong>画布操作</strong><button title="关闭" onClick={close}><X /></button></header>
      <dl>{[
        ['移动画布', '拖动空白处'], ['调整缩放', '滚轮 / 双指捏合'],
        ['选择 / 抓手', 'V / H'], ['适应画布 / 聚焦选中', 'Shift + 1 / 2'],
        ['上一镜 / 下一镜', '[ / ]'], ['编辑提示词或注释', '双击卡片'],
        ['连接镜头', '拖动卡片边缘圆点'], ['删除选中卡片或连线', 'Delete'],
        ['复制卡片', 'Ctrl + D'], ['撤销 / 重做', 'Ctrl + Z / Ctrl + Y'],
        ['收起面板', 'Esc'],
      ].map(([label, keys]) => <div key={label}><dt>{label}</dt><dd>{keys}</dd></div>)}</dl>
    </div>
  </dialog>
}

function Library({ mode, images, prompts, currentPrompt, selected, close, choose, value }: {
  mode: Picker; images: Asset[]; prompts: BoardProps['prompts']; currentPrompt: string
  selected?: Asset; close: () => void; choose: (s: string) => void; value?: string
}) {
  const modal = useRef<HTMLDialogElement>(null)
  const [query, setQuery] = useState('')
  const isText = mode === 'prompt'
  const name = isText ? '提示词' : mode === 'first' ? '首帧' : '尾帧'
  const search = query.trim().toLowerCase()
  const match = (s: string) => s.toLowerCase().includes(search)
  const items = currentPrompt.trim() ? [
    { id: 'current', title: '生成器当前提示词', text: currentPrompt, category: '' }, ...prompts,
  ] : prompts
  const list = items.filter(p => match(p.title + p.category + p.text))
  const art = images.filter(a => match(a.name + a.category))
  useEffect(() => {
    const dialog = modal.current!
    dialog.showModal()
    return () => dialog.close()
  }, [])
  return <dialog className="jb-library" ref={modal} aria-label={'选择' + name}
    onCancel={close} onClick={e => { if (e.target === modal.current) close() }}>
    <div>
      <header><strong>选择{name}</strong><button title="关闭" onClick={close}><X /></button></header>
      <label className="jb-search">
        <Search size={16} />
        <input autoFocus placeholder={isText ? '搜索标题或提示词' : '搜索本项目图片'} value={query}
          onChange={e => setQuery(e.target.value)} />
      </label>
      <div className={isText ? 'jb-words' : 'jb-gallery'}>
        {isText ? list.map(p => <button key={p.id} onClick={() => choose(p.text)}>
          <strong>{p.title}</strong><p>{p.text}</p>
        </button>) : art.map(a => <button key={a.id} className={a.id === value ? 'jb-current' : ''}
          onClick={() => choose(a.id)} title={a.name}>
          <img loading="lazy" src={thumb(a)} alt="" />
          <span>{a.name}</span>
          {a.id === selected?.id && <small>当前素材</small>}
        </button>)}
        {!(isText ? list : art).length && <p className="jb-placeholder">
          {search ? '没有匹配结果' : isText ? '本项目还没有保存提示词' : '请先在素材库中导入图片，或在审片时截帧'}
        </p>}
      </div>
    </div>
  </dialog>
}

const scriptExample = [
  '第 1 场 车站 · 外 · 日',
  '镜头 1 全景（4秒）',
  '镜头沿站台推进，列车缓缓进站。',
  '站务员：请站在黄线后方。',
  '',
  '镜头 2 特写（3秒）',
  '乘客翻过手中的旧车票。',
  '',
  '第 2 场 车厢 · 内 · 日',
  '[00:07-00:12] 窗外的房屋渐渐远去。',
  '乘客：下一站是哪儿？',
].join('\n')

function ScriptImport({ count, close, append }: {
  count: number; close: () => void; append: (shots: ScriptShot[]) => void
}) {
  const modal = useRef<HTMLDialogElement>(null)
  const file = useRef<HTMLInputElement>(null)
  const preview = useRef<HTMLDivElement>(null)
  const [source, setSource] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [duration, setDuration] = useState('5')
  const [page, setPage] = useState(0)
  const isDuration = Number.isSafeInteger(+duration) && +duration > 0
  const { shots, warnings, defaultCount } = useMemo(
    () => parseScript(source, isDuration ? +duration : 5), [source, duration, isDuration])
  const scenes = new Set(shots.map(s => s.scene).filter(Boolean)).size
  const total = shots.reduce((t, shot) => t + shot.seconds, 0)
  const limit = 30, pages = Math.ceil(shots.length / limit)
  useEffect(() => {
    const dialog = modal.current!
    dialog.showModal()
    return () => dialog.close()
  }, [])
  function go(n: number) {
    setPage(n)
    preview.current?.scrollTo(0, 0)
  }
  function change(text: string) {
    setSource(text)
    setError('')
    go(0)
  }
  async function read(input: File) {
    setLoading(true)
    try {
      const text = new TextDecoder('utf-8', { fatal: true }).decode(await input.arrayBuffer())
      if (!text.trim() || text.includes('\0')) throw new Error()
      change(text)
    } catch {
      setError('文件无法读取。请使用非空 UTF-8 文本，或直接粘贴剧本。')
    } finally { setLoading(false) }
  }
  return <dialog className="jb-library jb-import" ref={modal} aria-label="导入剧本" onCancel={close}>
    <div>
      <header><strong><FileInput size={19}/>导入剧本</strong><button title="关闭" onClick={close}><X /></button></header>
      <div className="jb-import-body">
        <section>
          <div className="jb-import-head">
            <label htmlFor="jb-source">剧本文本</label>
            <button onClick={() => file.current?.click()} disabled={loading}><Upload />读取文件</button>
            <input hidden ref={file} type="file" accept=".txt,.md,.fountain,.srt" onChange={e => {
              const picked = e.target.files?.[0]
              if (picked) void read(picked)
              e.target.value = ''
            }} />
          </div>
          <textarea id="jb-source" autoFocus disabled={loading} value={source}
            placeholder={'粘贴剧本，或读取 TXT、MD、Fountain 和 SRT 文本。\n\n' + scriptExample}
            onChange={e => change(e.target.value)} />
          <div className="jb-import-meta">
            <label>默认时长<input type="number" min="1" step="1" value={duration}
              onChange={e => setDuration(e.target.value)} aria-invalid={!isDuration}/>秒</label>
            {!!defaultCount && <span>{defaultCount} 镜使用默认时长</span>}
          </div>
          <p className={error || !isDuration ? 'jb-warning' : ''} role="status">
            {error || (!isDuration ? '请填写正整数秒数。' : '按场次和镜号拆分，普通文本按空行分镜。修改原文即可更新预览。')}
          </p>
        </section>
        <section>
          <div className="jb-import-head">
            <strong>分镜预览</strong>
            <span>{scenes > 0 && scenes + ' 场 · '}{shots.length} 镜头 · {total} 秒</span>
          </div>
          {!!warnings.length && <details className="jb-warnings">
            <summary>{warnings.length} 条时间提示</summary>
            {warnings.map(w => <p key={w}>{w}</p>)}
          </details>}
          <div className="jb-preview" ref={preview}>
            {!shots.length ? <div className="jb-import-blank">
              <Clapperboard size={28} />
              <strong>{source.trim() ? '还没有可用的镜头' : '等待剧本文本'}</strong>
              {!source.trim() && <button onClick={() => change(scriptExample)}>试用格式示例</button>}
            </div> : shots.slice(page * limit, (page + 1) * limit).map((shot, i) => {
              const position = page * limit + i
              return <article key={position}>
                {shot.scene && (!i || shots[position - 1].scene !== shot.scene) &&
                  <h4><MapPin size={14} />{shot.scene}</h4>}
                <div><b>{number(count + position + 1)}</b><strong>{shot.title}</strong><small>{shot.seconds} 秒</small></div>
                {shot.text && <p>{shot.text}</p>}
                {shot.dialogue && <p className="jb-preview-dialogue">{shot.dialogue}</p>}
                {!shot.text && !shot.dialogue && <p className="jb-warning">仅含标题，导入后可补写画面</p>}
              </article>
            })}
          </div>
          {pages > 1 && <div className="jb-pages">
            <button title="上一页" disabled={!page} onClick={() => go(page - 1)}><ChevronLeft /></button>
            {page + 1} / {pages}
            <button title="下一页" disabled={page + 1 >= pages} onClick={() => go(page + 1)}><ChevronRight /></button>
          </div>}
        </section>
      </div>
      <footer><span>{count ? '保留原有 ' + count + ' 个镜头，新镜头追加在画布下方。' : '确认后按预览顺序排列镜头。'}</span>
        <button onClick={close}>取消</button>
        <button className="jb-action" disabled={loading || !!error || !shots.length || !isDuration}
          onClick={() => append(shots)}>追加 {shots.length} 个镜头</button>
      </footer>
    </div>
  </dialog>
}

function ReferencePicker({ card, kind, images, close, save }: {
  card: Card; kind: Category; images: Asset[]; close: () => void; save: (items: Reference[]) => void
}) {
  const modal = useRef<HTMLDialogElement>(null)
  const [query, setQuery] = useState('')
  const [draft, setDraft] = useState(card.references || [])
  const [tab, setTab] = useState(kind)
  const ids = new Set(draft.filter(r => r.kind === tab).map(r => r.assetId))
  const list = images.filter(a => (a.name + ' ' + a.category).toLowerCase().includes(query.trim().toLowerCase()))
  useEffect(() => {
    const dialog = modal.current!
    dialog.showModal()
    return () => dialog.close()
  }, [])
  return <dialog className="jb-library jb-ref-picker" ref={modal} aria-label="关联参考图" onCancel={close}>
    <div>
      <header><strong>关联参考图</strong><button title="关闭" onClick={close}><X/></button></header>
      <div className="jb-tabs">
        {kinds.map(k => {
          const Icon = refIcons[k]
          return <button key={k} aria-pressed={tab === k} onClick={() => { setTab(k); setQuery('') }}>
            <Icon />{categories[k]} {draft.filter(r => r.kind === k).length}
          </button>
        })}
      </div>
      <label className="jb-search">
        <Search size={16} />
        <input autoFocus placeholder="搜索本项目图片或分类" value={query} onChange={e => setQuery(e.target.value)} />
      </label>
      <div className="jb-gallery">
        {list.map(a => <button key={a.id} aria-pressed={ids.has(a.id)} title={a.name}
          className={ids.has(a.id) ? 'jb-current' : ''} onClick={() => {
            setDraft(ids.has(a.id) ? draft.filter(r => r.kind !== tab || r.assetId !== a.id) :
              [...draft, { kind: tab, assetId: a.id }])
          }}>
          <img loading="lazy" src={thumb(a)} alt="" /><span>{a.name}</span>
          {ids.has(a.id) && <small><Check />已选</small>}
        </button>)}
        {!list.length && <p className="jb-placeholder">{query ? '没有匹配的图片' : '请先导入项目图片，或在审片时截取静帧。'}</p>}
      </div>
      <footer><span>参考图保留在分镜中，首尾帧单独设置。</span>
        <button onClick={close}>取消</button><button className="jb-action" onClick={() => save(draft)}>确认关联（{draft.length}）</button>
      </footer>
    </div>
  </dialog>
}

export default function Board(props: BoardProps) {
  return <ReactFlowProvider key={props.projectId}><Workspace {...props} /></ReactFlowProvider>
}

function Workspace({ startImport, projectId, assets, prompts, currentPrompt, selected, toast, onUse }: BoardProps) {
  const images = useMemo(() => assets.filter(a => a.kind === 'image'), [assets])
  const media = useMemo(() => new Map(images.map(a => [a.id, a])), [images])
  const [initial] = useState<Stored>(() => ({ graph: { cards: [], links: [] }, active: '' }))
  const [remote, write, ready] = useDocument<Stored>(projectId, 'board', initial)
  const valid = useMemo(() => validBoard(remote), [remote])
  const doc = valid ? remote : initial
  const ownGraph = useRef(initial.graph)
  const [dragPreview, setDragPreview] = useState<Graph>()
  const graph = dragPreview || doc.graph
  const [active, setActive] = useState(initial.active)
  const [panel, setPanel] = useState(() => window.innerWidth > OVERLAY)
  const [picker, setPicker] = useState<Picker>()
  const [importing, setImporting] = useState(!!startImport)
  const [continuity, setContinuity] = useState(false)
  const [reference, setReference] = useState<Category>()
  const [inspector, setInspector] = useState<Inspector>('visual')
  const [help, setHelp] = useState(false)
  const [hand, setHand] = useState(false)
  const [query, setQuery] = useState('')
  const history = useRef({ undo: [] as Snapshot[], redo: [] as Snapshot[], group: '' })
  const canvas = useRef<HTMLDivElement>(null)
  const textField = useRef<HTMLTextAreaElement>(null)
  const nameField = useRef<HTMLInputElement>(null)
  const viewMode = useRef<'opening' | 'fit' | 'manual'>('opening')
  const current = useRef({ graph, active })
  current.current = { graph, active }
  const { screenToFlowPosition, fitView, getViewport, setCenter, setViewport: move } = useReactFlow<StoryNode>()
  const { cards, links } = graph
  const shots = useMemo(() => cards.filter(isShot), [cards])
  const lookup = useMemo(() => new Map(cards.map(c => [c.id, c])), [cards])
  const card = lookup.get(active)
  const line = links.find(l => l.id === active)
  const previous = lookup.get((line || links.find(l => l.target === active))?.source || '')
  const following = lookup.get(line?.target || '')
  const showPanel = panel && cards.length > 0
  const plan = useMemo(() => shotPlan(graph, media), [graph, media])
  const total = plan.at(-1)?.end || 0
  const numbers = useMemo(() => new Map(shots.map((shot, i) => [shot.id, i + 1])), [shots])
  const order = (shot: Card) => number(numbers.get(shot.id) || 0)
  const index = (numbers.get(active) || 0) - 1
  const match = query.trim().toLowerCase()
  const matches = (c: Card) => !match || [isShot(c) ? order(c) : '注释', c.title, c.text, c.scene || '', c.dialogue || '',
    ...(c.references || []).map(ref => media.get(ref.assetId)?.name || '')]
    .some(s => s.toLowerCase().includes(match))
  const visibleShots = shots.filter(matches)
  const notes = cards.filter(c => !isShot(c) && matches(c))
  const manual = () => { viewMode.current = 'manual' }
  const fit = () => {
    viewMode.current = 'fit'
    if (cards.length) void fitView({ ...FIT, duration: motion() })
    else void move({ x: 0, y: 0, zoom: 1 })
  }

  // Reset the undo boundary whenever Codex or a second tab replaces the document.
  useEffect(() => {
    if (doc.graph === ownGraph.current) return
    ownGraph.current = doc.graph
    history.current = { undo: [], redo: [], group: '' }
    setDragPreview(undefined)
    setPicker(undefined)
    setReference(undefined)
    setContinuity(false)
    setQuery('')
    setActive(doc.active || '')
    const raf = requestAnimationFrame(() => {
      const rect = canvas.current?.getBoundingClientRect()
      if (!rect?.width || !rect.height) return
      const next = openingView(doc.graph, rect, doc.active, doc.viewport)
      viewMode.current = next === doc.viewport ? 'manual' : 'opening'
      void move(next)
    })
    return () => cancelAnimationFrame(raf)
  }, [doc, move])

  useEffect(() => {
    if (!ready || !valid || !canvas.current) return
    let size = canvas.current.getBoundingClientRect()
    let small = window.innerWidth <= OVERLAY
    let timer: number
    const observer = new ResizeObserver(([entry]) => {
      const rect = entry.contentRect
      if (Math.abs(rect.width - size.width) + Math.abs(rect.height - size.height) < 8) return
      const before = size
      size = rect
      if (window.innerWidth <= OVERLAY && !small) setPanel(false)
      small = window.innerWidth <= OVERLAY
      clearTimeout(timer)
      timer = window.setTimeout(() => {
        if (!rect.width || !rect.height) return
        const { graph, active } = current.current
        if (viewMode.current === 'fit') void fitView(FIT)
        else if (viewMode.current === 'opening') void move(openingView(graph, rect, active))
        else {
          const v = getViewport()
          const focus = graph.cards.find(c => c.id === active)
          if (focus && inside(focus, v, before) && !inside(focus, v, rect)) reveal(focus)
        }
      }, 50)
    })
    observer.observe(canvas.current)
    return () => { clearTimeout(timer); observer.disconnect() }
  }, [ready, valid, fitView, move, getViewport])

  function publish(next: Graph, id: string) {
    ownGraph.current = next
    setDragPreview(undefined)
    setActive(id)
    write({ graph: next, active: id, viewport: getViewport() })
  }

  function select(id: string) {
    setActive(id)
    setPanel(true)
    setQuery('')
    history.current.group = ''
  }
  function commit(next: Graph, nextId = active, group = '') {
    const stack = history.current
    if (!group || stack.group !== group) {
      stack.undo.push({ graph: doc.graph, active })
      if (stack.undo.length > 80) stack.undo.shift()
    }
    stack.redo = []
    stack.group = group
    publish(next, nextId)
  }
  function rewind(way: 'undo' | 'redo') {
    const stack = history.current
    const target = stack[way].pop()
    if (!target) return
    stack[way === 'undo' ? 'redo' : 'undo'].push({ graph, active })
    stack.group = ''
    publish(target.graph, target.active)
    const dest = target.graph.cards.find(c => c.id === target.active)
    if (dest) reveal(dest)
  }
  function patch(change: Partial<Card>, group = '', id = active) {
    commit({ ...graph, cards: cards.map(c => c.id === id ? { ...c, ...change } : c) },
      id, group ? id + ':' + group : '')
  }
  function onNodesChange(changes: NodeChange<StoryNode>[]) {
    const moved = new Map<string, XYPosition>()
    let dragging = false
    for (const change of changes) {
      if (change.type === 'position' && change.position) {
        moved.set(change.id, change.position)
        dragging ||= !!change.dragging
      }
      if (change.type === 'select' && change.selected) setActive(change.id)
    }
    if (!moved.size) return
    const next = {
      ...graph, cards: cards.map(c => moved.has(c.id) ? { ...c, position: moved.get(c.id)! } : c),
    }
    if (dragging) setDragPreview(next)
    else commit(next)
  }
  function reveal(c: Card, focus = false) {
    requestAnimationFrame(() => {
      if (!canvas.current) return
      const rect = canvas.current.getBoundingClientRect()
      const v = getViewport()
      if (!focus && inside(c, v, rect) && v.zoom >= 0.72) return
      manual()
      void setCenter(c.position.x + WIDTH / 2, c.position.y + cardHeight(c) / 2, {
        zoom: Math.max(FIT.minZoom, Math.min(Math.max(v.zoom, focus ? 1.48 : 0.95),
          (rect.width - 48) / WIDTH, (rect.height - 152) / cardHeight(c))),
        duration: motion(),
      })
    })
  }
  function edit(c: Card, title = false) {
    select(c.id)
    setInspector('visual')
    reveal(c)
    requestAnimationFrame(() => {
      const input = title && isShot(c) ? nameField.current : textField.current
      input?.focus()
      if (title) input?.select()
    })
  }
  function navigate(delta: number) {
    const next = shots[index < 0 ? (delta > 0 ? 0 : shots.length - 1) : index + delta]
    if (next) { select(next.id); reveal(next) }
  }
  function focusActive() {
    if (card) reveal(card, true)
    else if (line) {
      manual()
      void fitView({ ...FIT, nodes: [{ id: line.source }, { id: line.target }], duration: motion() })
    }
  }
  function append(rows: ScriptShot[]) {
    if (!rows.length) return
    const next = appendScript(graph, rows, uid)
    const added = next.cards.slice(cards.length)
    const first = added[0]
    commit(next, first.id)
    setImporting(false)
    setHand(false)
    setPanel(true)
    setInspector('visual')
    setQuery('')
    requestAnimationFrame(() => {
      const rect = canvas.current?.getBoundingClientRect()
      if (!rect) return
      manual()
      void move(openingView({ cards: added, links: [] }, rect, first.id))
    })
    toast('已追加 ' + rows.length + ' 个镜头，可一次撤销')
  }
  function reorder(c: Card, direction: -1 | 1) {
    const next = shots[(numbers.get(c.id) || 0) - 1 + direction]
    if (next) commit(swapShots(graph, c.id, next.id))
  }
  function add(action: Action, at?: XYPosition) {
    const bounds = canvas.current!.getBoundingClientRect()
    const center = at || screenToFlowPosition({ x: bounds.left + bounds.width / 2, y: bounds.top + bounds.height / 2 })
    const source = action === 'continue' || action === 'copy' ? card : undefined
    const copy = action === 'copy' && source
    const next: Card = {
      id: uid(), position: freePosition(cards, center, source),
      kind: copy ? copy.kind : action === 'note' ? 'note' : 'shot',
      title: copy ? copy.title + ' 副本' : '', text: copy ? copy.text : '',
      seconds: copy ? copy.seconds : 5, first: copy ? copy.first : source?.last,
      last: copy ? copy.last : undefined,
      scene: source?.scene, references: source?.references, dialogue: copy ? copy.dialogue : undefined,
    }
    const continuation = action === 'continue' && source
    commit({ cards: [...cards, next], links: continuation ? [...links, makeLink(continuation.id, next.id)] : links }, next.id)
    setHand(false)
    edit(next, next.kind === 'shot')
    if (continuation) toast(continuation.last ? '已用上一镜的尾帧作为新镜头首帧' : '已连接新镜头，上镜还没有尾帧')
  }
  function remove() {
    if (!card && !line) return
    commit({
      cards: cards.filter(c => c.id !== active),
      links: links.filter(l => l.id !== active && l.target !== active && l.source !== active),
    }, '')
    setQuery('')
  }
  function connect({ source, target }: Connection) {
    if (source === target) return toast('请选择另一个镜头')
    if (links.some(l => l.target === target)) return toast('此镜头已有上镜，请先断开原连线')
    const ancestors = new Map(links.map(l => [l.target, l.source]))
    let parent = source
    for (let i = 0; i < links.length && ancestors.has(parent); i++) {
      parent = ancestors.get(parent)!
      if (parent === target) return toast('这条连线会让镜头首尾循环')
    }
    const last = lookup.get(source)?.last
    const carry = last && !lookup.get(target)?.first && media.has(last)
    commit({
      cards: carry ? cards.map(c => c.id === target ? { ...c, first: last } : c) : cards,
      links: [...links, makeLink(source, target)],
    }, target)
    if (carry) toast('已复制上镜尾帧到当前首帧')
  }
  function useShot() {
    if (!card) return
    if (!card.text.trim() && !card.dialogue?.trim()) return toast('请先填写镜头提示词或对白')
    if (card.last && !card.first) return toast('请先设置首帧，或移除尾帧')
    const frames: Asset[] = []
    for (const id of [card.first, card.last]) {
      if (!id) continue
      const image = media.get(id)
      if (!image) return toast('素材已移除，请重新选择首尾帧')
      frames.push(image)
    }
    onUse(shotText(card), frames, card.seconds)
  }
  useEffect(() => {
    const keys = (e: KeyboardEvent) => {
      if (!ready || !valid || picker || reference || importing || continuity || help ||
          !canvas.current?.getClientRects().length || e.isComposing || e.defaultPrevented) return
      if (document.querySelector('dialog[open], .jc-veil, [role="dialog"][aria-modal="true"]')) return
      if (e.target instanceof HTMLElement && e.target.closest('input,textarea,select,[contenteditable=true],dialog')) return
      const cmd = e.ctrlKey || e.metaKey, key = e.key.toLowerCase()
      if (cmd && key === 'z') rewind(e.shiftKey ? 'redo' : 'undo')
      else if (cmd && key === 'y') rewind('redo')
      else if (cmd && key === 'd' && card) add('copy')
      else if (cmd || e.altKey) return
      else if (e.shiftKey && e.code === 'Digit1') fit()
      else if (e.shiftKey && e.code === 'Digit2' && (card || line)) focusActive()
      else if (key === '?') setHelp(true)
      else if (key === 'v' || key === 'h') setHand(key === 'h')
      else if (key === '[' || key === ']') navigate(key === '[' ? -1 : 1)
      else if ((key === 'backspace' || key === 'delete') && active && !e.repeat) remove()
      else if (key === 'escape') { setActive(''); setPanel(false); setHand(false) }
      else return
      e.preventDefault()
    }
    window.addEventListener('keydown', keys)
    return () => window.removeEventListener('keydown', keys)
  })

  const nodes = useMemo<StoryNode[]>(() => {
    let index = 0
    return cards.map(c => ({
      id: c.id, type: 'story', position: c.position, selected: c.id === active,
      data: { card: c, index: isShot(c) ? ++index : 0, poster: media.get(c.first || ''), ending: media.get(c.last || '') },
      ariaLabel: isShot(c) ? '镜头 ' + index + ' ' + c.title : '注释',
      connectable: isShot(c) && !hand, width: WIDTH, height: cardHeight(c),
      measured: { width: WIDTH, height: cardHeight(c) },
    }))
  }, [cards, active, media, hand])
  const edges = useMemo(() => links.flatMap((link): Edge[] => {
    const a = lookup.get(link.source)?.position, b = lookup.get(link.target)?.position
    if (!a || !b) return []
    const dx = b.x - a.x, dy = b.y - a.y
    const side = Math.abs(dx) > Math.abs(dy) ? (dx > 0 ? 0 : 1) : (dy > 0 ? 2 : 3)
    const picked = link.id === active
    const lit = picked || link.source === active || link.target === active
    const color = lit ? 'var(--jb-hot)' : '#80838c'
    return [{
      ...link, type: 'default', selected: picked, sourceHandle: ports[side ^ 1], targetHandle: ports[side],
      ariaLabel: '镜头 ' + numbers.get(link.source) + ' 到 ' + numbers.get(link.target),
      style: { stroke: color, strokeWidth: picked ? 3.5 : lit ? 2.5 : 2 },
      markerEnd: { type: MarkerType.ArrowClosed, color: lit ? '#d3fa69' : color, width: 8, height: 8 },
      interactionWidth: 24,
    }]
  }), [links, lookup, active, numbers])
  const openCard = (c: Card) => { select(c.id); reveal(c) }
  const takePrevious = (c: Card) => {
    if (!previous?.last || !media.has(previous.last)) return toast('请先为上镜设置尾帧')
    patch({ first: previous.last }, '', c.id)
    toast('已复制上镜尾帧')
  }
  const row = (c: Card, sortable = false) => {
    const image = media.get(c.first || '')
    const i = (numbers.get(c.id) || 0) - 1
    return <div className="jb-round" key={c.id}>
      <button className="jb-row" onClick={() => openCard(c)}>
        {image ? <img alt="" loading="lazy" src={thumb(image)} /> : <span>{isShot(c) ? <Film /> : <StickyNote />}</span>}
        <strong>{isShot(c) ? <><b>{order(c)}</b>{c.title || '未命名镜头'}
          <small>{timecode(plan[i].start)} – {timecode(plan[i].end)} · {c.seconds} 秒</small>
        </> : c.text || '注释'}</strong>
        {!sortable && <ChevronRight />}
      </button>
      {sortable && <div className="jb-sort">
        <button title={'上移镜头 ' + order(c)} disabled={i === 0 || !!match} onClick={() => reorder(c, -1)}><ArrowUp /></button>
        <button title={'下移镜头 ' + order(c)} disabled={i === shots.length - 1 || !!match} onClick={() => reorder(c, 1)}><ArrowDown /></button>
      </div>}
    </div>
  }
  function exportBoard(format: 'json' | 'csv') {
    const csv = format === 'csv'
    const data = csv ? shotCsv(plan) : JSON.stringify({ graph, active, viewport: getViewport(), shots: plan }, null, 2)
    const link = document.createElement('a')
    link.href = URL.createObjectURL(new Blob([data], { type: csv ? 'text/csv;charset=utf-8' : 'application/json' }))
    link.download = projectId + '-board.' + format
    link.click()
    window.setTimeout(() => URL.revokeObjectURL(link.href), 2000)
  }
  const frame = (c: Card, role: 'first' | 'last') => {
    const asset = media.get(c[role] || '')
    const label = role === 'first' ? '首帧' : '尾帧'
    return <div className="jb-slot">
      <button className="jb-frame" aria-label={'选择' + label} title={asset?.name || '选择' + label}
        onClick={() => setPicker(role)}>
        {asset ? <><img src={thumb(asset)} alt={asset.name} /><small>{label}</small></> :
          <><ImagePlus size={19} />{c[role] ? '素材已移除' : '添加' + label}</>}
      </button>
      {c[role] && <button className="jb-clear" title={'移除' + label}
        onClick={() => patch({ [role]: undefined })}><X /></button>}
    </div>
  }
  if (!ready) return <div className="jb-root"><div className="jb-empty" role="status">正在读取分镜文档…</div></div>
  if (!valid) return <div className="jb-root">
    <div className="jb-empty"><strong>画布数据格式有误</strong>请在项目中检查 board 文档，修复后将自动重新加载。</div>
  </div>
  return <div className="jb-root">
    <div className={'jb-canvas' + (hand ? ' jb-panning' : '')} ref={canvas}>
      <ReactFlow<StoryNode>
        nodeTypes={nodeTypes} nodes={nodes} edges={edges}
        colorMode="dark" attributionPosition="bottom-center"
        onInit={flow => {
          const rect = canvas.current?.getBoundingClientRect()
          if (rect?.width && rect.height) void flow.setViewport(openingView(graph, rect, active, doc.viewport))
        }}
        minZoom={FIT.minZoom} maxZoom={MAX_ZOOM}
        onMoveStart={event => { if (event) manual() }}
        elementsSelectable={!hand} nodesDraggable={!hand} nodesConnectable={!hand}
        panOnDrag zoomOnDoubleClick={false}
        deleteKeyCode={null} selectionKeyCode={null} multiSelectionKeyCode={null}
        connectionMode={ConnectionMode.Loose} connectionLineStyle={{ stroke: 'var(--jb-hot)', strokeWidth: 2.5 }}
        onNodesChange={onNodesChange} onConnect={connect}
        onNodeDragStart={(_, n) => setActive(n.id)}
        onPaneClick={() => {
          if (hand) return
          setActive('')
          setQuery('')
          if (window.innerWidth <= OVERLAY) setPanel(false)
        }}
        onNodeClick={(event, n) => {
          if (hand) return
          openCard(n.data.card)
          if ((event.target as Element).closest('.jb-add-image')) setPicker('first')
        }}
        onEdgeClick={(_, e) => select(e.id)}
        onNodeDoubleClick={(event, n) => {
          if (!hand) edit(n.data.card, !!(event.target as Element).closest('.jb-shot-head'))
        }}
        nodeDragThreshold={3}
      >
        <Background variant={BackgroundVariant.Dots} gap={24} size={1.2} color="#404247" />
      </ReactFlow>
      <button className="jb-control jb-total" title="查看镜头列表和计划总时长" onClick={() => select('')}
        aria-expanded={showPanel && !card && !line} disabled={!cards.length}>
        <ListVideo /><strong>分镜列表</strong><ChevronDown />
        <span><i />{shots.length} 镜头<em />{total} 秒</span>
      </button>
      <div className="jb-control jb-history" role="group" aria-label="画布操作">
        <button title="撤销 Ctrl+Z" disabled={!history.current.undo.length} onClick={() => rewind('undo')}><Undo2 /></button>
        <button title="重做 Ctrl+Shift+Z" disabled={!history.current.redo.length} onClick={() => rewind('redo')}><Redo2 /></button>
        <i />
        {!!cards.length && <button className="jb-file" title="导入剧本" onClick={() => setImporting(true)}>
          <FileInput /><span>导入剧本</span>
        </button>}
        <button className="jb-file" title="导出全部镜头 CSV" disabled={!shots.length} onClick={() => exportBoard('csv')}>
          <FileSpreadsheet /><span>CSV</span>
        </button>
        <button className="jb-file" title="导出画布 JSON" disabled={!cards.length} onClick={() => exportBoard('json')}>
          <FileJson /><span>JSON</span>
        </button>
        <i />
        <button title="画布操作与快捷键 ?" onClick={() => setHelp(true)}><Keyboard /></button>
        {!showPanel && !!cards.length && <button title="展开分镜面板" onClick={() => setPanel(true)}><PanelRightOpen /></button>}
      </div>
      <div className="jb-control jb-tools" role="group" aria-label="分镜工具">
        <button title="选择与移动卡片 V" aria-pressed={!hand} onClick={() => setHand(false)}><MousePointer2 /></button>
        <button title="平移画布 H" aria-pressed={hand} onClick={() => setHand(true)}><Hand /></button>
        <i />
        <button className="jb-new" onClick={() => add('shot')} title="添加镜头"><Plus /><span>添加镜头</span></button>
        <button title="添加注释" onClick={() => add('note')}><StickyNote /><span>注释</span></button>
        <button title="自动排列全部镜头和注释" disabled={cards.length < 2} onClick={() => {
          const ordered = [...shots, ...cards.filter(c => !isShot(c))]
          commit({ cards: ordered.map((c, i) => ({ ...c, position: slot(i) })), links })
          requestAnimationFrame(fit)
        }}><LayoutGrid /><span>整理</span></button>
        <button title="连续性矩阵 · 批量关联参考图" data-testid="continuity-open"
          disabled={!shots.length} onClick={() => setContinuity(true)}>
          <TableProperties /><span>连续性</span>
        </button>
      </div>
      {!cards.length && <div className="jb-empty jb-start">
        <div className="jb-slate"><Clapperboard size={38} strokeWidth={1.6} /></div>
        <strong>开始设计你的分镜</strong>
        <span>导入剧本预览分场、对白和时长，也可以从一个镜头开始。</span>
        <div>
          <button className="jb-action" onClick={() => setImporting(true)}><FileInput />导入剧本</button>
          <button onClick={() => add('shot')}><Plus />新建镜头</button>
        </div>
      </div>}
      <ZoomBar fit={fit} focus={card || line ? focusActive : undefined} manual={manual} />
    </div>
    {showPanel && <button className="jb-shade" aria-label="收起分镜面板" onClick={() => setPanel(false)} />}
    {showPanel && <aside className="jb-panel" aria-label="分镜面板">
      <header>
        {card && isShot(card) ? <div className="jb-nav" role="group" aria-label="按编号切换镜头">
          <button title="上一镜 [" disabled={index === 0} onClick={() => navigate(-1)}><ChevronLeft /></button>
          <strong aria-live="polite">镜头 {order(card)} <span>/ {number(shots.length)}</span></strong>
          <button title="下一镜 ]" disabled={index === shots.length - 1} onClick={() => navigate(1)}><ChevronRight /></button>
        </div> : <strong>
          {card ? <><StickyNote />注释</> : line ? <><ArrowRight />镜头连接</> : <><ListVideo />分镜列表</>}
        </strong>}
        {card && <>
          <button title="复制 Ctrl+D" onClick={() => add('copy')}><Copy /></button>
          <button className="jb-delete" title="删除 Delete" onClick={remove}><Trash2 /></button>
        </>}
        <button title="收起面板" onClick={() => setPanel(false)}><X /></button>
      </header>
      {card ? <>
        <div className="jb-inspector" key={card.id} onBlur={() => { history.current.group = '' }}>
          {isShot(card) && <>
            <div className="jb-title-row">
              <label>镜头名称
                <input ref={nameField} placeholder="未命名镜头" value={card.title}
                  onChange={e => patch({ title: e.target.value }, 'title')} />
              </label>
              <label title="送入生成器时会同时带入计划时长">计划时长
                <span className="jb-duration">
                  <input type="number" step={1} min={1} value={card.seconds || ''}
                    onChange={e => patch({ seconds: Math.max(0, Math.round(Number(e.target.value))) }, 'seconds')}
                    onBlur={() => { if (!card.seconds) patch({ seconds: 1 }, 'seconds') }} />秒
                </span>
              </label>
            </div>
            <div className="jb-tabs" role="group" aria-label="镜头内容">
              <button aria-pressed={inspector === 'visual'} onClick={() => setInspector('visual')}>画面</button>
              <button aria-pressed={inspector === 'script'} onClick={() => setInspector('script')}>场次与对白</button>
              <button aria-pressed={inspector === 'references'} onClick={() => setInspector('references')}>参考图 {card.references?.length || 0}</button>
            </div>
            {inspector === 'visual' && <div className="jb-frames">
              <div className="jb-field-title">首尾帧
                {previous?.last && previous.last !== card.first &&
                  <button onClick={() => takePrevious(card)}>沿用上镜尾帧</button>}
              </div>
              <div className="jb-pair">
                {frame(card, 'first')}
                <button title="交换首尾帧" disabled={!card.first && !card.last}
                  onClick={() => patch({ first: card.last, last: card.first })}><ArrowLeftRight /></button>
                {frame(card, 'last')}
              </div>
            </div>}
          </>}
          {isShot(card) && inspector === 'references' ? <div className="jb-references">
            {kinds.map(kind => {
              const refs = (card.references || []).filter(r => r.kind === kind)
              const Icon = refIcons[kind]
              return <section key={kind}>
                <div className="jb-field-title">
                  <strong><Icon size={15} />{categories[kind]}<small>{refs.length}</small></strong>
                  <button onClick={() => setReference(kind)}><Plus />关联{categories[kind]}图</button>
                </div>
                {refs.map(ref => {
                  const asset = media.get(ref.assetId)
                  return <div className="jb-ref" key={ref.assetId}>
                    {asset ? <img alt="" src={thumb(asset)} /> : <ImagePlus />}
                    <div>
                      <strong title={asset?.name}>{asset?.name || '素材已移除'}</strong>
                      {asset && <>
                        <button disabled={card.first === asset.id} onClick={() => patch({ first: asset.id })}>
                          {card.first === asset.id ? '已作首帧' : '设为首帧'}
                        </button>
                        <button disabled={card.last === asset.id} onClick={() => patch({ last: asset.id })}>
                          {card.last === asset.id ? '已作尾帧' : '设为尾帧'}
                        </button>
                      </>}
                    </div>
                    <button title={'解除关联 ' + (asset?.name || categories[kind])}
                      onClick={() => patch({ references: card.references?.filter(r => r !== ref) })}><X /></button>
                  </div>
                })}
              </section>
            })}
            <p>参考图用于对照。送入生成器时只带已设置的首尾帧。</p>
          </div> : isShot(card) && inspector === 'script' ? <>
            <label className="jb-scene-field">场次
              <input placeholder="场次、地点、内外景和时间" value={card.scene || ''}
                onChange={e => patch({ scene: e.target.value }, 'scene')} />
            </label>
            <div className="jb-writing jb-lines">
              <div className="jb-field-title"><label htmlFor="jb-lines">对白与旁白</label></div>
              <div className="jb-editor">
                <textarea id="jb-lines" placeholder="说话人和台词，每行一句" value={card.dialogue || ''}
                  onChange={e => patch({ dialogue: e.target.value }, 'dialogue')} />
              </div>
            </div>
            <div className="jb-prompt-preview">
              <strong>送入生成器的内容</strong>
              <p>{shotText(card) || '尚未填写镜头内容'}</p>
            </div>
          </> : <div className="jb-writing">
            <div className="jb-field-title">
              <label htmlFor="jb-text">{isShot(card) ? '镜头提示词' : '注释内容'}</label>
              {isShot(card) && <button onClick={() => setPicker('prompt')}><BookOpen />从词库导入</button>}
            </div>
            <div className="jb-editor">
              <textarea id="jb-text" ref={textField} placeholder={isShot(card) ? '描述画面、动作和运镜…' : '记录场景、人物或后续修改…'}
                value={card.text} onChange={e => patch({ text: e.target.value }, 'text')} />
              <small>{Array.from(card.text).length} 字</small>
            </div>
          </div>}
        </div>
        {isShot(card) && <footer>
          <button onClick={() => add('continue')} title="新建相连镜头，有尾帧时复制为下一镜首帧">
            <Plus />续接下一镜
          </button>
          <button className="jb-action" onClick={useShot} title="送入场次、镜头提示词、对白、首尾帧和计划时长">
            送入生成器<ArrowRight />
          </button>
        </footer>}
      </> : line && previous && following ? <div className="jb-inspector jb-link">
        <div>{row(previous)}<ArrowDown />{row(following)}</div>
        <button onClick={() => takePrevious(following)} disabled={!previous.last || previous.last === following.first}>
          {previous.last && previous.last === following.first ? '下镜已使用上镜尾帧' :
            previous.last ? '复制上镜尾帧为下镜首帧' : '上一镜还没有尾帧'}
        </button>
        <button onClick={remove}><Unlink />断开连接</button>
      </div> : <>
        <label className="jb-search">
          <Search size={16} />
          <input aria-label="搜索分镜" placeholder="搜索镜号、场次、对白或参考图" value={query} onChange={e => setQuery(e.target.value)}
            onKeyDown={e => {
              const first = visibleShots[0] || notes[0]
              if (e.key === 'Enter' && !e.nativeEvent.isComposing && first) openCard(first)
            }} />
          {query && <button title="清空搜索" onClick={() => setQuery('')}><X /></button>}
        </label>
        <div className="jb-list">
          {!!visibleShots.length && <p>{match ? '清空搜索后可调整镜序' : '箭头调整镜序，画布位置和连线保持原样。'}</p>}
          {visibleShots.map(c => row(c, true))}
          {!!notes.length && <><p>注释</p>{notes.map(c => row(c))}</>}
          {!visibleShots.length && !notes.length && <p className="jb-placeholder">没有找到分镜或注释</p>}
        </div>
      </>}
    </aside>}
    {importing && <ScriptImport count={shots.length} close={() => setImporting(false)} append={append} />}
    {continuity && <Continuity graph={graph} images={images} projectId={projectId} apply={commit}
      close={() => setContinuity(false)} undo={() => rewind('undo')} canUndo={!!history.current.undo.length}
      openShot={(c, frames) => {
        setContinuity(false)
        setInspector(frames ? 'visual' : 'references')
        openCard(c)
      }} />}
    {reference && card && <ReferencePicker card={card} kind={reference} images={images}
      close={() => setReference(undefined)} save={references => {
        patch({ references })
        setReference(undefined)
      }} />}
    {help && <Shortcuts close={() => setHelp(false)} />}
    {picker && card && <Library mode={picker} images={images} prompts={prompts} currentPrompt={currentPrompt}
      selected={selected} value={picker === 'prompt' ? undefined : card[picker]}
      close={() => setPicker(undefined)} choose={value => {
        if (picker === 'prompt') patch({ text: value })
        else patch({ [picker]: value })
        setPicker(undefined)
      }} />}
  </div>
}
