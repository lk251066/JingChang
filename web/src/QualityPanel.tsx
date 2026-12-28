import { useEffect, useMemo, useState } from 'react'
import { Check, ChevronDown, CircleAlert, Flag, ListPlus, LoaderCircle, ScanLine, X } from 'lucide-react'
import type { Asset } from './types'
import type { ReviewNote } from './editExchange'
import { api } from './sync'
import './quality.css'

const names = { black: '黑场', freeze: '画面冻结', silence: '静音', clipping: '削波风险' }
type Kind = keyof typeof names
export type Finding = { kind: Kind; start: number; end: number }
type Result = {
  asset: string; duration: number; audio: boolean; cached: boolean; findings: Finding[]
  total?: number; truncated?: boolean; peak_dbfs?: number | null
  summary?: Record<Kind, { count: number; seconds: number }>
}
type Props = {
  active: boolean; projectId: string; clips: Asset[]; only?: number; available: boolean
  notes: ReviewNote[]; notesReady: boolean; close: () => void
  locate: (track: number, seconds: number) => void
  annotate: (track: number, findings: Finding[]) => void
}

const settings = ['black', 'freeze', 'silence'] as const
const defaults = { black: '0.35', freeze: '1.5', silence: '1.0' }
const kinds = Object.keys(names) as Kind[]
const trackName = (track: number) => track ? 'B 片' : 'A 片'
const seconds = (n: number) => +n.toFixed(3) + ' 秒'
function stamp(seconds: number) {
  const ms = Math.round(seconds * 1000)
  return String(Math.floor(ms / 60000)).padStart(2, '0') + ':' + (ms % 60000 / 1000).toFixed(3).padStart(6, '0')
}

// 片名而非 A/B 位置写入原文，交换片源后仍能读懂同帧的多条意见。
function noteLine(clip: Asset, finding: Finding) {
  const name = clip.name.replace(/[\r\n]+/g, ' ')
  return '【技术疑点】' + name + ' · ' + names[finding.kind] + ' ' + stamp(finding.start) + '–' + stamp(finding.end) + '，请复核。'
}

function recorded(notes: ReviewNote[], clip: Asset) {
  return new Set(notes.filter(n => !n.asset || n.asset === clip.id).flatMap(n => n.text.split(/\r?\n/)))
}

export function mergeQualityNotes(existing: ReviewNote[], clip: Asset, findings: Finding[], fps: number) {
  const notes = [...existing]
  const seen = recorded(notes, clip)
  const frame = (time: number) => Math.floor(time * fps + 0.0001)
  let first: ReviewNote | undefined
  let added = 0
  for (const finding of findings) {
    const line = noteLine(clip, finding)
    if (seen.has(line)) continue
    const time = Math.max(0, Math.min(finding.start, clip.duration - 0.001))
    // 同帧的单片意见优先，其次合并到双片意见，保留另一片的专属批注。
    const own = notes.findIndex(n => n.asset === clip.id && frame(n.time) === frame(time))
    const index = own >= 0 ? own : notes.findIndex(n => !n.asset && frame(n.time) === frame(time))
    const previous = notes[index]
    const note: ReviewNote = previous
      ? { ...previous, text: previous.text + (previous.text && !previous.text.endsWith('\n') ? '\n' : '') + line, status: 'open' }
      : { id: crypto.randomUUID(), asset: clip.id, time, text: line, status: 'open' }
    if (previous) notes[index] = note
    else notes.push(note)
    first ??= note
    seen.add(line)
    added++
  }
  return { notes: notes.sort((a, b) => a.time - b.time), first, added }
}

function Working({ track, since }: { track: number; since: number }) {
  const [elapsed, setElapsed] = useState(0)
  useEffect(() => {
    const tick = () => setElapsed(Math.floor((Date.now() - since) / 1000))
    tick()
    const timer = window.setInterval(tick, 1000)
    return () => clearInterval(timer)
  }, [since])
  return <div className="jcq-working" role="status">
    <progress aria-label="正在检查视频" />
    <span>{trackName(track)}正在本机分析 · 已用 {elapsed} 秒</span>
  </div>
}

export default function QualityPanel({ active, projectId, clips, only, available, notes, notesReady, close, locate, annotate }: Props) {
  const [track, setTrack] = useState(only ?? 0)
  const [limits, setLimits] = useState(defaults)
  const [running, setRunning] = useState<{ track: number; since: number }>()
  const [reports, setReports] = useState<Record<number, { key: string; result: Result }>>({})
  const [failure, setFailure] = useState<{ track: number; reason: string }>()
  const [filter, setFilter] = useState<Kind>()
  const [position, setPosition] = useState<Finding>()
  const clip = clips[track]
  const valid = settings.every(k => Number(limits[k]) >= 0.1 && Number(limits[k]) <= 60)
  const key = settings.map(k => Number(limits[k])).join('/')
  const report = reports[track]
  const result = report?.key === key && failure?.track !== track ? report.result : undefined
  const tooLong = clip.duration > 1200
  const busy = running?.track === track
  const marked = useMemo(() => recorded(notes, clip), [notes, clip.id])
  const visible = useMemo(() => result?.findings.filter(item => !filter || item.kind === filter) ?? [], [result, filter])
  const isMarked = (item: Finding) => marked.has(noteLine(clip, item))
  const pending = useMemo(() => visible.filter(item => !isMarked(item)), [visible, marked, clip.name])

  useEffect(() => {
    if (only !== undefined) setTrack(only)
  }, [only])
  useEffect(() => { setFilter(undefined); setPosition(undefined) }, [track, key])

  async function scan() {
    if (running || !valid || tooLong) return
    setFailure(undefined)
    setFilter(undefined)
    setPosition(undefined)
    setRunning({ track, since: Date.now() })
    try {
      const data = await api<Result>('/p/' + projectId + '/quality', {
        asset: clip.id, black_seconds: +limits.black, freeze_seconds: +limits.freeze, silence_seconds: +limits.silence,
      })
      if (data.asset !== clip.id || !Array.isArray(data.findings) || !data.findings.every(item =>
        kinds.includes(item.kind) && Number.isFinite(item.start) && Number.isFinite(item.end) &&
        item.start >= 0 && item.end >= item.start && item.start < data.duration)) {
        throw new Error('结果与片源或时间范围不符，请重新检查')
      }
      setReports(old => ({ ...old, [track]: { key, result: data } }))
    } catch (error) {
      setFailure({ track, reason: error instanceof Error ? error.message : '检查失败，请重新选择片源' })
    } finally {
      setRunning(undefined)
    }
  }

  if (!active) return null
  return <aside className="jcq" aria-label="智能审片技术检查">
    <header>
      <ScanLine /><strong>智能审片</strong><span>本机技术检查</span>
      <button className="jcr-icon" aria-label="关闭智能审片" onClick={close}><X /></button>
    </header>
    <div className="jcq-scroll">
      <div className="jcq-input">
        <div className="jcq-clips" role="group" aria-label="检测片源">
          {clips.map((asset, i) => <button key={asset.id} aria-label={trackName(i)} aria-pressed={i === track}
            title={asset.name} onClick={() => setTrack(i)}>
            <b>{trackName(i)}</b><span>{asset.name}</span>
          </button>)}
        </div>
        <p>仅标出技术疑点，不判断剧情。转场、静帧和留白需人工复核。</p>
        <div className="jcq-duration"><strong>最短持续时间</strong><span>单位 · 秒</span></div>
        <div className="jcq-limits">
          {settings.map(k => <label key={k}>{names[k]}
            <input type="number" aria-label={names[k] + '阈值（秒）'} value={limits[k]} disabled={!!running}
              min={0.1} max={60} step="any" onChange={e => setLimits({ ...limits, [k]: e.target.value })} />
          </label>)}
        </div>
        <details>
          <summary>检测规则与削波阈值 <ChevronDown /></summary>
          <p>黑场按 98% 像素低于 10% 亮度判断，冻结阈值为 −60 dB。首条音轨静音阈值为 −50 dBFS。每 0.1 秒检查一次峰值，任一声道达到 −0.01 dBFS 即提示削波风险。单片最长 20 分钟。</p>
        </details>
        <button className="jcq-scan" disabled={!!running || !valid || tooLong} onClick={scan}>
          {busy ? <LoaderCircle className="jcr-loading" /> : <ScanLine />}
          {busy ? '正在检查' : result ? '重新检查' : '开始检查'}
        </button>
        {running && <Working {...running} />}
        {!valid && <p className="jcq-warning" role="alert">各项时长需在 0.1 至 60 秒之间。</p>}
        {tooLong && <p className="jcq-warning" role="alert">单片限 20 分钟，可先剪辑再检查。</p>}
        {failure?.track === track && <p className="jcq-warning" role="alert"><CircleAlert />{failure.reason}</p>}
        {valid && !busy && report && report.key !== key && <p>阈值已改变，请重新检查。</p>}
      </div>
      {!busy && result && <div className="jcq-results">
        <div role="status">
          <strong>{result.total ?? result.findings.length} 处疑点</strong>
          <span>{result.cached ? '已读缓存' : '检查完成'} · {seconds(result.duration)}</span>
        </div>
        <p>{!result.audio ? '无音轨，仅检查画面。' : result.peak_dbfs != null ? '音频峰值 ' + result.peak_dbfs.toFixed(2) + ' dBFS' : '已检查画面与声音'}</p>
        {result.truncated && <p className="jcq-warning">仅列出前 {result.findings.length} 处，转批注范围限下方列表。</p>}
        {result.findings.length === 0 ? <p className="jcq-clear"><Check />当前阈值下未发现技术疑点</p> : <>
          <div className="jcq-filters" role="group" aria-label="按疑点类型筛选">
            {kinds.map(k => {
              const count = result.summary?.[k]?.count ?? result.findings.filter(f => f.kind === k).length
              if (!count) return null
              return <button key={k} aria-pressed={filter === k} onClick={() => setFilter(filter === k ? undefined : k)}>
                {names[k]} <b>{count}</b>
              </button>
            })}
          </div>
          {!visible.length && <p>当前类型不在已列出的时间范围内，请切换筛选。</p>}
          {visible.map(item => <div key={item.kind + ':' + item.start + ':' + item.end} className="jcq-row">
            <button className="jcq-locate" aria-pressed={position === item} disabled={!available}
              title={'定位' + trackName(track) + '疑点起点'} onClick={() => { setPosition(item); locate(track, item.start) }}>
              <span><b>{names[item.kind]}</b>{seconds(item.end - item.start)}</span>
              <time>{stamp(item.start)} – {stamp(item.end)}</time>
            </button>
            <button className="jcr-icon" disabled={!notesReady || isMarked(item)} title={isMarked(item) ? '已在时间笔记' : '转为批注'}
              aria-label={isMarked(item) ? '已在时间笔记' : '转为批注'} onClick={() => annotate(track, [item])}>
              {isMarked(item) ? <Check /> : <Flag />}
            </button>
          </div>)}
        </>}
      </div>}
    </div>
    {!busy && result && !!visible.length && <footer>
      <button disabled={!notesReady || !pending.length} onClick={() => annotate(track, pending)}>
        <ListPlus />{!notesReady ? '正在读取笔记' : !pending.length ? '已全部写入时间笔记' : filter ? '所选类型转为批注' : '全部转为批注'}
        {notesReady && pending.length > 0 && <span>{pending.length}</span>}
      </button>
    </footer>}
  </aside>
}
