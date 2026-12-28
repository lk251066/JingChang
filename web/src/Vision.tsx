import { useEffect, useRef, useState, type PointerEvent } from 'react'
import {
  ArrowUpRight, Check, Crop, FileImage, Film, ImagePlus, Images, LoaderCircle,
  Plus, RotateCcw, ScanEye, Search, SplitSquareHorizontal, X,
} from 'lucide-react'
import { fmt } from './model'
import type { Asset } from './types'

export type Engine = 'auto' | 'baseline' | 'dinov2'
export type Region = [number, number, number, number]
export type Seed = { reference: string; candidates: string[] }
export type VisionInput = Seed & {
  engine: Engine; threshold: number; samples: number; roi?: Region; reference_roi?: Region
}
type Sample = {
  time: number; score: number; parts: Record<string, number>
  weights?: Record<string, number>
  sharpness: number; exposure: number
}
type Item = {
  asset: string; kind: Asset['kind']; score: number; minimum: number; worstAt: number
  motion: number; drift: number[]; frames: Sample[]
}
export type VisionHead = { id: string; reference: string; engine: Engine; created: number; actor: string; count: number }
export type Catalog = {
  engines: Engine[]; default: Engine; limits: { candidates: number; samples: number; frames: number }
  reports: VisionHead[]; modelError?: string | null
}
export type VisionReport = Omit<VisionHead, 'count'> & {
  items: Item[]; duplicates: { a: string; b: string; score: number }[]
  threshold: number; samples: number; roi?: Region | null; reference_roi?: Region | null
}
export type Shared = {
  assets: Asset[]; media: Map<string, Asset>; view: (id: string, time?: number) => void
  catalog?: Catalog; busy: string; touch: () => void; active: boolean
}
export const number = (n: number) => n.toFixed(1)
export const engineName = (engine: Engine) => engine === 'dinov2' ? 'DINOv2' : engine === 'baseline' ? '画面特征' : '自动'
export const full: Region = [0, 0, 1, 1]
const description: Record<string, string> = {
  color: '色彩', structure: '结构', edges: '边缘', texture: '纹理', neural: '深层特征',
  sharpness: '清晰度', exposure: '曝光', motion: '帧差', similarity: '参考匹配', quality: '技术质量', duration: '时长适配',
}

export function Metrics({ values }: { values: Record<string, number | null> }) {
  return <div className="tk-metrics">{Object.entries(values).map(([key, score]) => score != null &&
    <div key={key} data-delta={key === 'motion'} title={key === 'motion' ? '相邻采样画面的灰度差，越高代表变化越大' : undefined}>
      <span>{description[key] || key}</span><i><i style={{ width: Math.max(0, Math.min(score, 100)) + '%' }}/></i>
      <b>{number(score)}{key === 'motion' && '%'}</b></div>)}</div>
}

export function EngineChoice({ catalog, engine, change }: {
  catalog?: Catalog; engine: Engine; change: (v: Engine) => void
}) {
  return <><label className="tk-field">识别方式
    <select value={engine} onChange={e => change(e.target.value as Engine)}>
      <option value="auto">自动{catalog && !catalog.modelError && ' · ' + engineName(catalog.default)}</option>
      {(catalog?.engines ?? ['baseline'] as Engine[]).map(k => <option key={k} value={k}>{engineName(k)}</option>)}
      {engine === 'dinov2' && !catalog?.engines.includes('dinov2') && <option disabled value="dinov2">DINOv2 · 当前不可用</option>}
    </select>
  </label>{catalog?.modelError && engine !== 'baseline' && <p className="tk-warning" role="alert">{catalog.modelError} 可手动改选“画面特征”。</p>}</>
}

export function AssetLibrary({ assets, kind, selected, reference, limit, seconds, pick, close }: {
  assets: Asset[]; kind?: Asset['kind']; selected: string[]; reference: boolean
  limit: number; seconds: number; pick: (id: string) => void; close: () => void
}) {
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState('')
  const visible = assets.filter(a => (!reference || a.kind === 'image') && (!filter || a.kind === filter)
    && (a.name + ' ' + a.category).toLowerCase().includes(query.trim().toLowerCase()))
  return <section className="tk-library" aria-label={reference ? '参考图库' : '候选素材库'}>
    <div className="tk-row">
      <h2>{reference ? '选择参考图' : '选择候选素材'}</h2>
      <span>{reference ? '仅图片' : selected.length + ' / ' + limit}</span>
      <div className="tk-fill"/>
      <label className="tk-search"><Search/><input placeholder="搜索名称或分类" aria-label="搜索素材" value={query} onChange={e => setQuery(e.target.value)}/></label>
      <button className="tk-minor" onClick={close}>{reference ? '返回' : '完成选择'}</button>
    </div>
    <div className="tk-row tk-filter">
      {!reference && [['', '全部'], ['video', '视频'], ['image', '图片']].map(([value, text]) =>
        <button key={value} aria-pressed={filter === value} onClick={() => setFilter(value)}>{text}</button>)}
      <span>{reference ? '选择一张用来比较外观的图片' : kind ? '同一镜头仅能使用同类素材' : '可多选'} · {visible.length} 份素材</span>
    </div>
    <div className="tk-grid">
      {visible.map(a => {
        const checked = selected.includes(a.id)
        const reason = reference || checked ? '' : kind && a.kind !== kind ? '同一镜头要选择同类素材'
          : selected.length >= limit ? '已达数量上限' : a.duration > seconds ? '视频超过 ' + seconds + ' 秒' : ''
        return <button className="tk-asset" data-id={a.id} key={a.id} disabled={!!reason} title={reason || a.name}
          aria-label={a.name} aria-pressed={checked} onClick={() => pick(a.id)}>
          <div><img src={a.thumb} loading="lazy" alt=""/>{checked && <i><Check/></i>}
            <small>{a.kind === 'video' ? fmt(a.duration, true) : a.width + ' × ' + a.height}</small>
          </div>
          <span>{a.kind === 'video' ? <Film/> : <FileImage/>}<b>{a.name}</b></span>
        </button>
      })}
      {!visible.length && <p className="tk-empty"><Images/>{query || filter ? '没有匹配的素材' : reference ? '请先在素材库导入参考图片' : '请先在素材库导入图片或视频'}</p>}
    </div>
  </section>
}

export function SourceButton({ asset, pick, clear }: { asset?: Asset; pick: () => void; clear?: () => void }) {
  return <div className="tk-reference">
    <button aria-label="选择参考图" title={asset?.name || '选择参考图'} onClick={pick}>
      {asset ? <img src={asset.thumb} alt=""/> : <ImagePlus/>}
      <span>{asset?.name || '选择参考图'}</span>
    </button>
    {asset && clear && <button className="tk-icon" title="移除参考图" onClick={clear}><X/></button>}
  </div>
}

export function Tray({ ids, media, select, remove, add, active }: {
  ids: string[]; media: Shared['media']; select: (id: string) => void
  remove: (id: string) => void; add: () => void; active?: string
}) {
  return <div className="tk-tray">
    {ids.map(id => <span key={id}>
      <button title={media.get(id)?.name} aria-pressed={id === active} onClick={() => select(id)}>
        {media.has(id) ? <img src={media.get(id)?.thumb} alt={media.get(id)?.name}/> : '缺失'}
      </button>
      <button title="移除候选" onClick={() => remove(id)}><X/></button>
    </span>)}
    <button aria-label="选择候选素材" title="选择候选素材" onClick={add}><Plus/>{!ids.length && '选择候选素材'}</button>
  </div>
}

function Rect({ region }: { region: Region }) {
  return <div className="tk-rect" style={{ left: region[0] * 100 + '%', top: region[1] * 100 + '%',
    width: region[2] * 100 + '%', height: region[3] * 100 + '%' }}/>
}

export function Screen({ asset, label, time, region, crop, view, play = false }: {
  asset?: Asset; label: string; time?: number; region?: Region | null; crop?: (region: Region) => void
  view: Shared['view']; play?: boolean
}) {
  const video = useRef<HTMLVideoElement>(null)
  const [edit, setEdit] = useState(false)
  const [draft, setDraft] = useState<Region>()
  const start = useRef<number[] | undefined>(undefined)
  const custom = region && (region[2] < 1 || region[3] < 1)
  const point = (e: PointerEvent) => {
    const rect = e.currentTarget.getBoundingClientRect()
    return [(e.clientX - rect.left) / rect.width, (e.clientY - rect.top) / rect.height]
      .map(n => Math.round(Math.max(0, Math.min(n, 1)) * 1000) / 1000)
  }
  function bounds(e: PointerEvent): Region {
    const [x, y] = point(e)
    const [a, b] = start.current!
    return [Math.min(x, a), Math.min(y, b), +Math.abs(x - a).toFixed(3), +Math.abs(y - b).toFixed(3)]
  }
  function seek() {
    const node = video.current
    if (node && node.readyState && time != null) { node.pause(); node.currentTime = time }
  }
  useEffect(seek, [time, asset?.id])
  useEffect(() => { setEdit(false); setDraft(undefined); start.current = undefined }, [asset?.id, !!crop])
  return <div className="tk-screen">
    <div className="tk-row">
      <strong>{label}</strong><span title={asset?.name}>{asset?.name || '未选择'}</span>
      <div className="tk-fill"/>
      {asset && crop && <>
        {custom && <button className="tk-icon" title="重置为全画面" onClick={() => { crop(full); setEdit(false) }}><RotateCcw/></button>}
        <button className="tk-crop" aria-pressed={edit} title="在画面上拖动，框选固定取样区" onClick={() => setEdit(!edit)}>
          <Crop/>{edit ? '取消' : '框选'}
        </button>
      </>}
      {asset && <button className="tk-icon" title="在制作现场查看" onClick={() => view(asset.id, video.current?.currentTime ?? time)}><ArrowUpRight/></button>}
    </div>
    <div className="tk-matte">
      {asset ? <div className="tk-picture" style={{ aspectRatio: asset.width + '/' + asset.height, width: 'min(100%, ' + (100 * asset.width / (asset.height || 1)) + 'cqh)' }}>
        {asset.kind === 'image' ? <img src={asset.url} alt={asset.name} draggable={false}/> :
          <video key={asset.id} ref={video} aria-label={asset.name} src={asset.url} playsInline controls={play}
            muted={!play} preload="auto" onLoadedMetadata={seek}/>}
        {draft && edit ? <Rect region={draft}/> : custom && <Rect region={region}/>}
        {edit && crop && <div className="tk-draw"
          onPointerDown={e => { e.currentTarget.setPointerCapture(e.pointerId); start.current = point(e) }}
          onPointerMove={e => { if (start.current) setDraft(bounds(e)) }}
          onPointerCancel={() => { start.current = undefined; setDraft(undefined) }}
          onPointerUp={e => {
            if (!start.current) return
            const box = bounds(e)
            if (box[2] >= 0.05 && box[3] >= 0.05) { crop(box); setEdit(false) }
            start.current = undefined
            setDraft(undefined)
          }}/>}
      </div> : <ImagePlus/>}
      {edit && <small>拖动框选 · 宽高至少 5%</small>}
    </div>
  </div>
}

export default function Vision({ media, assets, catalog, busy, view, report, seed, touch, run, useTakes, active }: Shared & {
  report?: VisionReport; seed?: Seed; run: (body: VisionInput) => void; useTakes: (seed: Seed) => void
}) {
  const [reference, setReference] = useState(report?.reference || seed?.reference || '')
  const [ids, setIds] = useState(report?.items.map(i => i.asset) || seed?.candidates || [])
  const [samples, setSamples] = useState(String(report?.samples ?? 5))
  const [threshold, setThreshold] = useState(String(report?.threshold ?? 60))
  const [engine, setEngine] = useState<Engine>(report?.engine ?? 'auto')
  const [roi, setRoi] = useState<Region>(report?.roi || full)
  const [refRoi, setRefRoi] = useState<Region>(report?.reference_roi || full)
  const [picker, setPicker] = useState<'ref' | 'candidates' | ''>(reference ? '' : 'ref')
  const [selected, select] = useState('')
  const [index, seek] = useState<number>()
  if (!active) return null
  const ranked = [...(report?.items || [])].sort((a, b) => b.score - a.score)
  const id = ids.includes(selected) ? selected : ranked[0]?.asset || ids[0]
  const candidate = media.get(id)
  const item = ranked.find(i => i.asset === id)
  const current = index ?? Math.max(0, item?.frames.findIndex(f => f.time === item.worstAt) ?? 0)
  const frame = item?.frames[current]
  const near = report?.duplicates.filter(pair => pair.a === id || pair.b === id) ?? []
  const limits = catalog?.limits || { candidates: 12, samples: 12, frames: 72 }
  const videos = ids.filter(i => media.get(i)?.kind === 'video').length
  const frames = ids.length + videos * (+samples - 1)
  const issue = !media.has(reference) ? '请先选择参考图' : !ids.length ? '请至少选择一份候选素材'
    : ids.some(i => !media.has(i)) ? '请移除不可用的候选'
    : catalog?.modelError && engine !== 'baseline' || engine === 'dinov2' && !catalog?.engines.includes(engine) ? '请检查识别方式'
    : !Number.isInteger(+samples) || +samples < 2 || +samples > limits.samples ? '每段采样需为 2 至 ' + limits.samples + ' 帧'
    : !threshold || +threshold < 0 || +threshold > 100 ? '请填写 0 至 100 的阈值'
    : frames > limits.frames ? '采样超过 ' + limits.frames + ' 帧，请减少候选或采样数' : ''
  function focus(asset: string) { select(asset); seek(undefined); setPicker('') }
  function toggle(asset: string) {
    touch()
    setIds(ids.includes(asset) ? ids.filter(i => i !== asset) : [...ids, asset])
    seek(undefined)
  }
  function compare() {
    if (issue || busy) return
    run({ reference, candidates: ids, engine, threshold: +threshold, samples: +samples, roi, reference_roi: refRoi })
  }
  const configure = (key: 'ref' | 'candidates') => setPicker(key)
  return <div className="tk-work">
    <aside className="tk-side">
      <fieldset disabled={!!busy}>
        <h3>参考图</h3>
        <SourceButton asset={media.get(reference)} pick={() => configure('ref')}/>
        <h3>候选素材 <span>{ids.length} / {limits.candidates}</span></h3>
        <Tray {...{ ids, media }} active={id} select={focus} remove={toggle} add={() => configure('candidates')}/>
        <div className="tk-rule"/>
        <EngineChoice catalog={catalog} engine={engine} change={v => { touch(); setEngine(v) }}/>
        <div className="tk-fields">
          <label className="tk-field">每段采样（帧）
            <input type="number" min={2} max={limits.samples} step={1} value={samples} onChange={e => { touch(); setSamples(e.target.value) }}/>
          </label>
          <label className="tk-field">偏离阈值（分）
            <input type="number" min={0} max={100} value={threshold} onChange={e => { touch(); setThreshold(e.target.value) }}/>
          </label>
        </div>
        <p>视频最长 5 分钟。低于阈值的采样点标黄。框选区域固定，适用于全部候选帧。仅比较外观，不判断身份。</p>
        {report && <button className="tk-minor" onClick={() => useTakes({ reference, candidates: ids })}>
          <SplitSquareHorizontal/>带入自动选片
        </button>}
      </fieldset>
      <div className="tk-submit">
        <button className="tk-primary" disabled={!!issue || !!busy} onClick={compare}>
          {busy ? <LoaderCircle className="tk-spin"/> : <ScanEye/>}{busy || (report ? '重新对比' : '开始对比')}
        </button>
        <small>{issue || '候选共 ' + frames + ' 帧 · 最多 ' + limits.frames + ' 帧'}</small>
      </div>
    </aside>
    {picker && !busy ? <AssetLibrary key={picker} assets={assets} selected={picker === 'ref' ? [reference] : ids}
      limit={limits.candidates} reference={picker === 'ref'} seconds={300} pick={asset => {
        if (picker === 'ref') { touch(); setReference(asset); setRefRoi(full); setPicker('candidates') }
        else toggle(asset)
      }} close={() => setPicker('')}/> :
      <div className="tk-eval">
        <div className="tk-screens">
          <Screen asset={media.get(reference)} label="参考" region={refRoi} crop={busy ? undefined : box => { touch(); setRefRoi(box) }} view={view}/>
          <Screen asset={candidate} label="候选" region={roi} time={frame?.time ?? 0}
            crop={busy ? undefined : box => { touch(); setRoi(box) }} view={view}/>
        </div>
        <div className="tk-bottom">
          <section className="tk-ranking">
            <h3>{report ? '外观匹配排名' : '待比较'}<span>{report ? '按平均分排序' : ids.length + ' 份'}</span></h3>
            {(report ? ranked.map(i => i.asset) : ids).map((asset, i) => {
              const a = media.get(asset), row = ranked[i]
              return <button key={asset} className="tk-ranked" data-id={asset} data-score={row?.score} aria-pressed={asset === id}
                onClick={() => focus(asset)}>
                <em>{i + 1}</em><img alt="" src={a?.thumb}/>
                <span><b>{a?.name || '素材不可用'}</b><small>{row ? '最低 ' + number(row.minimum) + ' · ' + row.drift.length + ' 处偏离' : a?.category}</small></span>
                {row && <strong>{number(row.score)}</strong>}
              </button>
            })}
          </section>
          <section className="tk-details">
            {frame && item ? <>
              <h3>采样详情<span>{number(frame.score)} 分 · {item.frames.length > 1 ? fmt(frame.time, true) : '静态图'}</span></h3>
              {item.frames.length > 1 && <div className="tk-samples">
                {item.frames.map((sample, i) => <button key={i} data-low={sample.score < +threshold} aria-label={fmt(sample.time, true) + ' · ' + number(sample.score) + ' 分'}
                  aria-pressed={current === i} title={fmt(sample.time, true) + ' · ' + number(sample.score) + ' 分'} onClick={() => seek(i)}>
                  <i style={{ height: Math.max(5, sample.score) + '%' }}/><span>{i + 1}</span>
                </button>)}
              </div>}
              <Metrics values={frame.parts}/>
              {frame.weights && <p>权重 · {Object.entries(frame.weights).map(([k, v]) =>
                (description[k] || k) + ' ' + +(v * 100).toFixed(1) + '%').join('，')}</p>}
              {near.map(pair => {
                const other = pair.a === id ? pair.b : pair.a
                return <button className="tk-near" key={other} onClick={() => ids.includes(other) ? focus(other) : view(other)}>
                  近重复 · {media.get(other)?.name || '另一素材'} · {number(pair.score)} 分
                </button>
              })}
              {!near.length && <p>采样点默认定位到最低分。结果受光线、构图和取样范围影响。</p>}
            </> : <p className="tk-empty"><ScanEye/>{busy || '选好参考和候选后开始对比，可先在画面上框选取样区域。'}</p>}
          </section>
        </div>
      </div>}
  </div>
}
