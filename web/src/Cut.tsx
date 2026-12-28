import { useEffect, useRef, useState } from 'react'
import type { CSSProperties, KeyboardEvent } from 'react'
import {
  ArrowDown, ArrowUp, Check, GripVertical, Clapperboard, Film, ListVideo, LoaderCircle, Download,
  Pause, Play, Plus, RotateCcw, Scissors, StepBack, StepForward, Trash2, Volume2, VolumeX, X
} from 'lucide-react'
import { api, useDocument } from './sync'
import type { Asset } from './types'
import { VideoPicker } from './Review'
import { cmxEdl, downloadText, edlIssue, fcpXml, makeTimeline, mediaCsv, type CutSegment as Segment } from './editExchange'
import './cut.css'

type CutProps = {
  projectId: string
  assets: Asset[]
  selected?: Asset
  toast: (s: string) => void
  onClose: () => void
  onResult: (a: Asset) => void
}
type Edit = { index: number; original: Segment }
const empty: Segment[] = []
const maxClips = 32
const pad = (n: number) => String(n).padStart(2, '0')
const label = (asset: Asset) => asset.name.replace(/\.(mp4|mov|m4v|webm|mkv)$/i, '').replace(/_+/g, ' · ')
function clock(seconds: number) {
  const ms = Math.max(0, Math.round(seconds * 1000))
  return `${pad(Math.floor(ms / 60000))}:${pad(Math.floor(ms / 1000) % 60)}.${String(ms % 1000).padStart(3, '0')}`
}
function valid(clip: Segment, source?: Asset) {
  return source && source.id === clip.asset && Number.isFinite(clip.start) && Number.isFinite(clip.end)
    && clip.start >= 0 && clip.start < clip.end && clip.end <= source.duration + 0.000001
}
function same(a: Segment | undefined, b: Segment) {
  return !!a && a.asset === b.asset && a.start === b.start && a.end === b.end
}

export default function Cut({ projectId, assets, selected, toast, onClose, onResult }: CutProps) {
  const [clips, setClips, clipsReady] = useDocument(projectId, 'cut', empty)
  const [sourceId, setSourceId] = useState(selected?.kind === 'video' ? selected.id : '')
  const [edit, setEdit] = useState<Edit>()
  const [name, setName] = useState('片段合剪')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [preview, setPreview] = useState(-1)
  const [changed, setChanged] = useState(false)
  const [handoff, setHandoff] = useState(false)
  const [drag, setDrag] = useState(-1)
  const [over, setOver] = useState(-1)
  const [removed, setRemoved] = useState<{ segment: Segment; index: number }>()
  const dialog = useRef<HTMLDivElement>(null)
  const videos = assets.filter(a => a.kind === 'video')
  const byId = new Map(videos.map(a => [a.id, a]))
  const source = byId.get(sourceId) ?? byId.get(clips[0]?.asset) ?? videos[0]
  const first = byId.get(clips[0]?.asset)
  const invalid = clips.findIndex(c => !valid(c, byId.get(c.asset)))
  const duration = clips.reduce((sum, c) => sum + (c.end - c.start), 0)
  const stale = !!edit && !same(clips[edit.index], edit.original)
  const watching = !!clips[preview] && invalid < 0
  const locked = !clipsReady || busy
  const canExport = !locked && !changed && !!name.trim() && clips.length > 0 && clips.length <= maxClips && invalid < 0

  useEffect(() => {
    const previous = document.activeElement
    dialog.current?.focus()
    return () => { if (previous instanceof HTMLElement) previous.focus() }
  }, [])

  useEffect(() => {
    const close = (event: PointerEvent) => {
      if (!(event.target as Element).closest('.jcc-handoff')) setHandoff(false)
    }
    if (handoff) document.addEventListener('pointerdown', close)
    return () => document.removeEventListener('pointerdown', close)
  }, [handoff])

  function choose(id: string, position?: number) {
    setPreview(-1)
    setChanged(false)
    setError('')
    setSourceId(id)
    setEdit(position == null ? undefined : { index: position, original: clips[position] })
  }

  function save(clip: Segment) {
    if (locked || !valid(clip, source) || stale || (!edit && clips.length >= maxClips)) return
    setError('')
    setSourceId(clip.asset)
    setChanged(false)
    toast(edit ? `已更新第 ${edit.index + 1} 段` : `已添加第 ${clips.length + 1} 段`)
    if (edit) {
      setClips(old => old.map((c, i) => i === edit.index && same(c, edit.original) ? clip : c))
      setEdit(undefined)
    } else {
      setClips(old => [...old, clip])
      requestAnimationFrame(() => dialog.current?.querySelector('.jcc-item:last-child')?.scrollIntoView({ block: 'nearest' }))
    }
  }

  function move(index: number, offset: number) {
    const target = index + offset
    if (locked || target < 0 || target >= clips.length || index < 0 || !offset) return
    setPreview(-1)
    setError('')
    const next = [...clips]
    next.splice(target, 0, ...next.splice(index, 1))
    setClips(next)
    if (edit && !stale) setEdit({ ...edit, index: next.indexOf(clips[edit.index]) })
  }

  function remove(index: number) {
    if (locked) return
    setError('')
    setPreview(-1)
    setRemoved({ segment: clips[index], index })
    setClips(old => old.filter((_, i) => i !== index))
    if (edit && index === edit.index) { setEdit(undefined); setChanged(false) }
    else if (edit && index < edit.index) setEdit({ ...edit, index: edit.index - 1 })
  }

  async function renderCut() {
    if (!canExport) return
    dialog.current?.querySelectorAll('video').forEach(node => node.pause())
    setError('')
    setBusy(true)
    let result: Asset
    try {
      result = await api<Asset>(`/p/${projectId}/concat`, { name: name.trim(), clips })
    } catch (e) {
      setError(e instanceof Error ? e.message : '导出失败，请检查片段后再试')
      setBusy(false)
      return
    }
    onClose()
    onResult(result)
    toast('已导出到素材库')
  }

  function handleKeys(e: KeyboardEvent) {
    e.stopPropagation()
    if (e.key === 'Escape' && !busy) {
      if (handoff) setHandoff(false)
      else if (watching) setPreview(-1)
      else onClose()
    }
    const target = e.target as HTMLElement
    if (!busy && !e.ctrlKey && !e.altKey && !e.metaKey && !target.closest('input:not([type=range]),select,.jcv-menu')) {
      const key = e.code
      const action = key === 'Space' && !target.closest('button') ? 'play'
        : watching ? '' : key === 'KeyI' ? 'in' : key === 'KeyO' ? 'out'
        : key === 'ArrowLeft' ? 'prev' : key === 'ArrowRight' ? 'next' : ''
      if (action) {
        e.preventDefault()
        if (!e.repeat || action === 'prev' || action === 'next')
          dialog.current?.querySelector<HTMLButtonElement>(`[data-cmd="${action}"]`)?.click()
      }
    }
    if (e.key !== 'Tab') return
    const items = dialog.current?.querySelectorAll<HTMLElement>('button:enabled, input:enabled, select:enabled')
    if (!items?.length) { e.preventDefault(); return }
    const first = items[0], last = items[items.length - 1]
    if (e.shiftKey && (e.target === first || e.target === dialog.current)) { e.preventDefault(); last.focus() }
    else if (!e.shiftKey && e.target === last) { e.preventDefault(); first.focus() }
  }

  return <div className="jc-cut">
    <div className="jcc-dialog" role="dialog" aria-modal="true" aria-label="片段编排"
      tabIndex={-1} ref={dialog} onKeyDown={handleKeys}>
      <header className="jcc-header">
        <Scissors /><strong>片段编排</strong>
        <span className="jcc-keys"><kbd>I</kbd>入点　<kbd>O</kbd>出点　<kbd>←</kbd><kbd>→</kbd>逐帧</span>
        <button type="button" className="jcc-icon" title="关闭编排" onClick={onClose} disabled={busy}><X /></button>
      </header>
      <div className="jcc-content">
        {watching ? <Sequence key={JSON.stringify(clips)} index={preview} clips={clips} assets={byId} setIndex={setPreview} busy={busy}/>
          : source ? <Editor key={JSON.stringify([source.id, edit?.original])} source={source} videos={videos}
          setChanged={setChanged} edit={edit} stale={stale} full={clips.length >= maxClips} busy={locked} save={save} choose={choose} />
          : <div className="jcc-empty"><Film /><strong>暂无视频素材</strong>请先将视频导入素材库，再打开剪辑台。</div>}
        <section className="jcc-sequence" aria-label="导出顺序">
          <div className="jcc-heading"><ListVideo /><strong>导出顺序</strong><span>{clips.length} / {maxClips}</span>
            {!!clips.length && <button className="jcc-outline" disabled={busy || invalid >= 0 || changed}
              onClick={() => setPreview(watching ? -1 : 0)}>
              {watching ? '返回选段' : <><Play />预览序列</>}
            </button>}
          </div>
          {!clipsReady ? <div className="jcc-empty" role="status"><LoaderCircle className="jcc-spinner" />正在读取剪辑序列…</div>
          : clips.length === 0 ? <div className="jcc-empty">
            <div className="jcc-empty-reel"><Clapperboard /></div><strong>添加第一段视频</strong>
            {source ? <>拖动时间线两端，再点「添加片段」。<button className="jcc-outline" disabled={busy}
              onClick={() => save({ asset: source.id, start: 0, end: source.duration })}><Plus />直接添加整条视频</button></> : '序列中还没有片段。'}
          </div> : <ol className="jcc-list">
            {clips.map((c, i) => {
              const video = byId.get(c.asset)
              const ok = valid(c, video)
              return <li className={`jcc-item${(watching ? i === preview : edit?.index === i && !stale) ? ' is-current' : ''}${over === i ? ' is-over' : ''}`} key={i}
                draggable={!busy && clips.length > 1}
                onDragStart={e => { e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', String(i)); setDrag(i) }}
                onDragOver={e => { if (drag >= 0) { e.preventDefault(); e.stopPropagation(); setOver(i) } }}
                onDragEnd={() => { setDrag(-1); setOver(-1) }}
                onDrop={e => {
                  if (drag < 0) return
                  e.preventDefault()
                  e.stopPropagation()
                  move(drag, i - drag)
                  setDrag(-1)
                  setOver(-1)
                }}>
                <GripVertical className="jcc-grip" />
                <button disabled={busy || !video} className="jcc-load" title={video ? `编辑第 ${i + 1} 段 · ${label(video)}` : '素材已不可用'}
                  onClick={() => watching ? setPreview(i) : choose(c.asset, i)}>
                  <span className="jcc-index">{pad(i + 1)}</span>
                  {video?.thumb && <img src={video.thumb} draggable={false} alt="" />}
                  <span className="jcc-item-text">
                    <strong>{video ? label(video) : '素材已不可用'}</strong>
                    {ok ? <small>{clock(c.start)} – {clock(c.end)}</small> : <small className="jcc-error">请修改或移除此段</small>}
                  </span>
                </button>
                <div className="jcc-order">
                  <button className="jcc-icon" title={`上移第 ${i + 1} 段`} disabled={busy || !i} onClick={() => move(i, -1)}><ArrowUp /></button>
                  <button className="jcc-icon" title={`下移第 ${i + 1} 段`} disabled={busy || i === clips.length - 1} onClick={() => move(i, 1)}><ArrowDown /></button>
                  <button className="jcc-icon" title={`移除第 ${i + 1} 段`} disabled={busy} onClick={() => remove(i)}><Trash2 /></button>
                </div>
              </li>
            })}
          </ol>}
          {removed && !locked && clips.length < maxClips && <button className="jcc-restore" onClick={() => {
            const next = [...clips]
            next.splice(removed.index, 0, removed.segment)
            setClips(next)
            if (edit && edit.index >= removed.index) setEdit({ ...edit, index: edit.index + 1 })
            setRemoved(undefined)
            setPreview(-1)
          }}><RotateCcw />撤销移除第 {removed.index + 1} 段</button>}
          <div className="jcc-summary">
            <span>{invalid >= 0 ? `第 ${invalid + 1} 段无效` : `共 ${clips.length} 段`}</span>
            <strong>{invalid >= 0 ? '—' : clock(duration)}</strong>
          </div>
        </section>
      </div>
      <footer className="jcc-footer">
        <label>成片名称<input value={name} disabled={busy} maxLength={120} onChange={e => setName(e.target.value)} /></label>
        {changed ? <span className="jcc-error">请先更新选段或取消编辑</span> : error ? <span role="alert" className="jcc-error">{error}</span> : <span className="jcc-format" title="画面尺寸按首段，声音采用 AAC 编码">
          {first && `${Math.ceil(first.width / 2) * 2} × ${Math.ceil(first.height / 2) * 2}  ·  `}MP4 · H.264
        </span>}
        <div className="jcc-handoff">
          <button className="jcc-outline" aria-expanded={handoff && canExport} disabled={!canExport}
            title="下载离线剪辑序列和素材清单" onClick={() => setHandoff(!handoff)}><Download />交接文件</button>
          {handoff && canExport && <Handoff clips={clips} assets={byId} title={name.trim()} toast={toast} />}
        </div>
        <button className="jcc-primary" disabled={!canExport} onClick={renderCut}>
          {busy ? <><LoaderCircle className="jcc-spinner" />正在导出</> : <><Clapperboard />导出到素材库</>}
        </button>
      </footer>
    </div>
  </div>
}

function Handoff({ clips, assets, title, toast }: {
  clips: Segment[]; assets: Map<string, Asset>; title: string; toast: (message: string) => void
}) {
  let timeline: ReturnType<typeof makeTimeline> | undefined
  let message = ''
  try {
    timeline = makeTimeline(clips, assets)
    message = edlIssue(timeline)
  } catch (error) {
    message = error instanceof Error ? error.message : '无法解析片源帧率。'
  }

  function send(format: 'xml' | 'edl' | 'csv') {
    try {
      if (format === 'csv') downloadText(title + '-素材清单', 'csv', mediaCsv(clips, assets, timeline))
      else {
        if (!timeline) return
        downloadText(title, format, format === 'edl' ? cmxEdl(title, timeline) : fcpXml(title, timeline))
      }
      toast(`已请求下载 ${format.toUpperCase()} 文件`)
    } catch (error) { toast(error instanceof Error ? error.message : '导出失败，请检查剪辑序列。') }
  }

  return <section className="jcc-package" aria-label="剪辑交接文件">
    <strong>剪辑交接{timeline && <small>{+timeline.rate.fps.toFixed(3)} fps · NDF</small>}</strong>
    <p>仅含视频剪点。导入剪辑软件后，按卷号和素材清单手动重连原片。起始时间码为零。</p>
    <button disabled={!timeline} onClick={() => send('xml')}>FCP 7 XML<small>支持混合帧率</small></button>
    <button disabled={!timeline || !!message} onClick={() => send('edl')}>CMX 3600 EDL<small>相同帧率</small></button>
    <button onClick={() => send('csv')}>素材清单 CSV<small>卷号、原片与帧号</small></button>
    {message && <p className="jcc-error">{message}</p>}
  </section>
}

type EditorProps = {
  setChanged: (changed: boolean) => void
  source: Asset
  videos: Asset[]
  edit?: Edit
  stale: boolean
  full: boolean
  busy: boolean
  save: (segment: Segment) => void
  choose: (id: string) => void
}

function Editor({ source, videos, edit, stale, full, busy, save, choose, setChanged }: EditorProps) {
  const video = useRef<HTMLVideoElement>(null)
  const limit = useRef<number | null>(null)
  const [start, setStart] = useState(String(edit?.original.start ?? 0))
  const [end, setEnd] = useState(String(edit?.original.end ?? source.duration))
  const [time, setTime] = useState(edit?.original.start ?? source.focus ?? 0)
  const [playing, setPlaying] = useState(false)
  const [muted, setMuted] = useState(false)
  const [error, setError] = useState('')
  const segment = { asset: source.id, start: Number(start), end: Number(end) }
  const ok = !!start && !!end && valid(segment, source)
  const issue = error || (stale ? '此片段已在别处修改，请重新选择。'
    : !ok ? `请将入点与出点依次设置在 0 到 ${source.duration} 秒之间。`
    : full && !edit ? '序列已满，最多可添加 32 段。' : '')
  const dirty = !!edit && (!ok || !same(segment, edit.original))
  useEffect(() => { setChanged(dirty) }, [dirty, setChanged])
  const fps = source.fps || 24
  const clamp = (n: number) => Math.min(Math.max(0, n), source.duration)
  const percent = (seconds: number) => clamp(seconds) / source.duration * 100 + '%'

  useEffect(() => {
    if (!playing) return
    let timer: number
    const update = () => {
      const node = video.current
      if (!node || node.paused) return
      if (limit.current != null && node.currentTime >= limit.current) {
        node.pause()
        node.currentTime = limit.current
        limit.current = null
      } else timer = requestAnimationFrame(update)
      setTime(node.currentTime)
    }
    timer = requestAnimationFrame(update)
    return () => cancelAnimationFrame(timer)
  }, [playing])

  function seek(at: number) {
    const node = video.current
    if (!node) return
    node.pause()
    limit.current = null
    node.currentTime = clamp(at)
    setTime(node.currentTime)
  }

  function play(selection = false) {
    const node = video.current
    if (!node) return
    if (!selection && !node.paused) { node.pause(); return }
    limit.current = selection ? segment.end : null
    if (selection) node.currentTime = segment.start
    node.play().catch(e => { if (e.name !== 'AbortError') setError('暂时无法预览，请检查视频格式。') })
  }

  function mark(which: 'in' | 'out') {
    const current = video.current?.currentTime ?? time
    const point = current >= source.duration - 1e-6 ? source.duration : Math.floor(current * fps + 0.0001) / fps
    seek(point)
    if (which === 'in') setStart(String(+point.toFixed(9)))
    else setEnd(String(+point.toFixed(9)))
  }

  return <section className="jcc-editor" aria-label="预览和选段">
    <div className="jcc-source">
      <VideoPicker source={source} title="视频素材" videos={videos} disabled={busy} onOpen={() => video.current?.pause()} select={choose} />
      <span>{edit ? `编辑第 ${edit.index + 1} 段` : '素材预览'}</span>
    </div>
    <div className="jcc-view">
      <video src={source.url} poster={'/poster/'+source.id} ref={video} playsInline preload="auto" muted={muted} aria-label="片源预览"
        onLoadedMetadata={() => seek(time)} onPlay={() => setPlaying(true)}
        onPause={e => { setPlaying(false); setTime(e.currentTarget.currentTime) }}
        onClick={() => !busy && play()} onError={() => setError('无法预览该片源，请检查本地视频。')} />
    </div>
    <div className="jcc-scrub" style={{
      '--at': percent(time), '--start': percent(segment.start), '--end': percent(segment.end)
    } as CSSProperties}>
      <img alt="" draggable={false} src={`/strip/${encodeURIComponent(source.id)}`} onError={e => { e.currentTarget.hidden = true }} />
      {ok && <span />}<i />
      <input type="range" min={0} max={source.duration} step="any" value={time} disabled={busy}
        aria-label="素材进度" aria-valuetext={clock(time)} onChange={e => seek(+e.target.value)} />
      {(['in','out'] as const).map(which => <button key={which} className={`jcc-trim is-${which}`}
        aria-label={which === 'in' ? '拖动入点' : '拖动出点'} title={which === 'in' ? '拖动入点' : '拖动出点'}
        disabled={busy}
        onPointerDown={e => { e.currentTarget.setPointerCapture(e.pointerId); video.current?.pause() }}
        onPointerMove={e => {
          if (!e.currentTarget.hasPointerCapture(e.pointerId)) return
          const { left, width } = e.currentTarget.parentElement!.getBoundingClientRect()
          const point = clamp(Math.round((e.clientX - left) / width * source.duration * fps) / fps)
          const value = clamp(which === 'in' ? Math.min(point, segment.end - 1 / fps) : Math.max(point, segment.start + 1 / fps))
          if (which === 'in') setStart(String(+value.toFixed(9)))
          else setEnd(String(+value.toFixed(9)))
          seek(value)
        }} onClick={e => { if (!e.detail) seek(which === 'in' ? segment.start : segment.end) }}><GripVertical /></button>)}
    </div>
    <div className="jcc-controls">
      <button className="jcc-icon" data-cmd="play" title={playing ? '暂停预览' : '播放素材'} onClick={() => play()} disabled={busy}>
        {playing ? <Pause /> : <Play />}
      </button>
      <button className="jcc-icon" data-cmd="prev" title="上一帧" disabled={busy} onClick={() => seek(time - 1 / fps)}><StepBack /></button>
      <button className="jcc-icon" data-cmd="next" title="下一帧" disabled={busy} onClick={() => seek(time + 1 / fps)}><StepForward /></button>
      <span className="jcc-clock">{clock(time)}<span> / {clock(source.duration)}</span></span>
      <button className="jcc-icon" disabled={busy} title={muted ? '开启声音' : '静音'} onClick={() => setMuted(!muted)}>
        {muted ? <VolumeX /> : <Volume2 />}
      </button>
      <button className="jcc-outline" disabled={busy || !ok} onClick={() => play(true)}>预览选段</button>
    </div>
    <div className="jcc-range">
      <div>
        <button data-cmd="in" title="用当前播放位置设置入点 (I)" disabled={busy} onClick={() => mark('in')}>设入点</button>
        <input type="number" min="0" max={source.duration} step="any" value={start} aria-label="入点秒数"
          disabled={busy} onChange={e => setStart(e.target.value)} />秒
      </div>
      <div>
        <button data-cmd="out" title="用当前播放位置设置出点 (O)" disabled={busy} onClick={() => mark('out')}>设出点</button>
        <input type="number" min="0" max={source.duration} step="any" value={end} aria-label="出点秒数"
          disabled={busy} onChange={e => setEnd(e.target.value)} />秒
      </div>
      <button className="jcc-icon" title="重置为整段" disabled={busy}
        onClick={() => { setStart('0'); setEnd(String(source.duration)); seek(0) }}><RotateCcw /></button>
    </div>
    <div className="jcc-apply">
      {issue ? <span className="jcc-error" role="alert">{issue}</span> : <span>选段时长　{clock(segment.end - segment.start)}</span>}
      {edit && <button disabled={busy} onClick={() => choose(source.id)}>取消编辑</button>}
      <button className="jcc-add" disabled={busy || !!issue} onClick={() => {
        video.current?.pause()
        save(segment)
      }}>{edit ? <><Check />更新第 {edit.index + 1} 段</> : <><Plus />添加片段</>}</button>
    </div>
  </section>
}

function Sequence({ clips, assets, index, setIndex, busy }: {
  clips: Segment[]
  assets: Map<string, Asset>
  index: number
  setIndex: (index: number) => void
  busy: boolean
}) {
  const video = useRef<HTMLVideoElement>(null)
  const pending = useRef<number | null>(null)
  const [playing, setPlaying] = useState(true)
  const [time, setTime] = useState(0)
  const [error, setError] = useState('')
  const clip = clips[index]
  const source = assets.get(clip.asset)!
  const head = clips.slice(0, index).reduce((sum, c) => sum + c.end - c.start, 0)
  const total = clips.reduce((sum, c) => sum + c.end - c.start, 0)

  useEffect(() => {
    const node = video.current!
    setError('')
    const offset = pending.current ?? clip.start
    pending.current = null
    node.currentTime = offset
    setTime(head + offset - clip.start)
  }, [index, clip.start, head])
  useEffect(() => {
    const node = video.current!
    if (!playing || busy) { node.pause(); return }
    let stopped = false
    let timer = 0
    const tick = () => {
      if (stopped) return
      if (!node.seeking && (node.ended || node.currentTime >= clip.end)) {
        node.pause()
        if (index + 1 < clips.length) setIndex(index + 1)
        else { setPlaying(false); setTime(total) }
        return
      }
      if (!node.seeking) setTime(head + Math.max(0, node.currentTime - clip.start))
      timer = requestAnimationFrame(tick)
    }
    void node.play().then(tick).catch(e => {
      if (stopped || e.name === 'AbortError') return
      setPlaying(false)
      setError('序列预览已暂停，请点击播放重试。')
    })
    return () => { stopped = true; cancelAnimationFrame(timer); node.pause() }
  }, [index, playing, busy, total, clip.start, clip.end, clips.length, head, setIndex])

  function locate(seconds: number) {
    let offset = seconds
    for (let i = 0; i < clips.length; i++) {
      const current = clips[i]
      const length = current.end - current.start
      if (offset < length || i === clips.length - 1) {
        const position = Math.min(current.end, current.start + offset)
        if (i !== index) { pending.current = position; setIndex(i) }
        else if (video.current) video.current.currentTime = position
        setTime(seconds)
        break
      }
      offset -= length
    }
  }
  function toggle() {
    if (busy) return
    if (time >= total - 1e-6) locate(0)
    setError('')
    setPlaying(!playing)
  }
  return <section className="jcc-editor jcc-program">
    <div className="jcc-source"><Clapperboard /><strong>序列预览</strong><span>第 {index + 1} 段　{label(source)}</span></div>
    <div className="jcc-view">
      <video key={index} ref={video} src={source.url} playsInline preload="auto" aria-label="序列预览"
        onClick={toggle} onError={() => { setPlaying(false); setError('当前视频无法播放，请返回检查片段。') }} />
    </div>
    <div className="jcc-joined">
      {clips.map((item, i) => <div key={i} className={index === i ? 'is-playing' : ''}
        style={{ width: (item.end - item.start) / total * 100 + '%' }}>
        <img alt="" draggable={false} src={assets.get(item.asset)?.thumb} /><b>{pad(i + 1)}</b></div>)}
      <i style={{ left: (time / total) * 100 + '%' }} />
      <input type="range" min={0} max={total} step="any" aria-label="序列进度" value={time}
        disabled={busy} onChange={e => { setPlaying(false); locate(Number(e.target.value)) }} />
    </div>
    <div className="jcc-controls">
      <button className="jcc-icon" data-cmd="play" disabled={busy} title={playing ? '暂停序列' : '播放序列'} onClick={toggle}>
        {playing ? <Pause /> : <Play />}
      </button>
      <span className="jcc-clock">{clock(time)}<span> / {clock(total)}</span></span>
      {error && <span className="jcc-error" role="alert">{error}</span>}
      <button className="jcc-outline" disabled={busy} onClick={() => setIndex(-1)}>返回选段</button>
    </div>
  </section>
}
