import { useEffect, useRef, useState } from 'react'
import type { CSSProperties, MutableRefObject } from 'react'
import {
  Camera, ChevronDown, ChevronsLeftRight, Columns2, Film, Flag, GalleryHorizontal,
  ImagePlus, Link2, Maximize, Minimize, NotebookPen, Pause, Play, SkipBack,
  SkipForward, SquareSplitHorizontal, StepBack, StepForward, Trash2, Volume2,
  VolumeX, X, Search, ArrowLeftRight, Check, Keyboard, Repeat, LoaderCircle, Undo2,
  ChevronLeft, ChevronRight, ImageDown, MonitorPlay, Download, CheckCircle2, ScanLine
} from 'lucide-react'
import type { Asset, FrameRole, ReviewProps } from './types'
import { useDocument } from './sync'
import { downloadText, reviewCsv, reviewSrt, type ReviewNote as Note } from './editExchange'
import './review.css'
import QualityPanel, { mergeQualityNotes, type Finding } from './QualityPanel'

type ViewerProps = Pick<ReviewProps, 'projectId' | 'capture' | 'toast'> & {
  videos: Asset[]
  clips: Asset[]
  choose: (track: number, id: string) => void
  cursor: MutableRefObject<number>
  mode: Mode
  setMode: (mode: Mode) => void
}
type Mode = 'pair' | 'wipe' | 'A' | 'B'

const emptyNotes: Note[] = []
const letters = ['A', 'B']
const pad = (n: number) => String(n).padStart(2, '0')
const clamp = (n: number, max: number) => Math.min(Math.max(n, 0), max)
const clipName = (clip: Asset) => clip.name.replace(/\.(mp4|mov|m4v|webm|mkv)$/i, '').replace(/_+/g, ' · ')
const clock = (seconds: number) => `${pad(Math.floor(seconds / 60))}:${pad(Math.floor(seconds % 60))}`
const frameIndex = (time: number, fps: number) => Math.floor(time * fps + 0.0001)
const lastFrame = (duration: number, fps: number) => Math.max(0, Math.ceil(duration * fps - 0.001) - 1) / fps
function timecode(time: number, fps: number) {
  const frame = frameIndex(time, fps)
  const base = Math.max(1, Math.round(fps))
  return `${clock(frame / base)}:${pad(frame % base)}`
}

// The same asset chooser is used for the two monitors and the source in the edit dialog.
export function VideoPicker({ source, videos, title, disabled, opposite, select, onOpen }: {
  source: Asset; videos: Asset[]; title: string; disabled?: boolean; opposite?: string
  select: (id: string) => void; onOpen: () => void
}) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const anchor = useRef<HTMLDivElement>(null)
  const matches = videos.filter(v => (clipName(v) + ' ' + v.category).toLowerCase().includes(query.trim().toLowerCase()))
  useEffect(() => {
    if (!open) return
    function close(e: PointerEvent) {
      if (!anchor.current?.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('pointerdown', close)
    return () => document.removeEventListener('pointerdown', close)
  }, [open])
  function pick(id: string) {
    setOpen(false)
    anchor.current?.querySelector('button')?.focus()
    select(id)
  }
  return <div className="jcv-picker" ref={anchor}
    onBlur={e => { if (e.relatedTarget && !e.currentTarget.contains(e.relatedTarget)) setOpen(false) }}
    onKeyDown={e => {
      if (open && e.key === 'Escape') {
        e.stopPropagation()
        setOpen(false)
        anchor.current?.querySelector('button')?.focus()
      }
    }}>
    <button className="jcv-current" aria-label={title} title={`${clipName(source)} · 更换视频`} disabled={disabled}
      aria-expanded={open} onClick={() => {
        if (!open) { onOpen(); setQuery('') }
        setOpen(!open)
      }}>
      <img alt="" src={source.thumb} />
      <span><strong>{clipName(source)}</strong><small>{source.width} × {source.height}　·　{+source.fps.toFixed(2)} fps　·　{clock(source.duration)}</small></span>
      <ChevronDown />
    </button>
    {open && <div className="jcv-menu">
      <div><Search /><input aria-label="搜索片源" placeholder="搜索视频名称或分类" value={query} autoFocus
        onChange={e => setQuery(e.target.value)}
        onKeyDown={e => {
          if (e.key === 'Enter' && !e.nativeEvent.isComposing && matches.length === 1) pick(matches[0].id)
          if (e.key === 'ArrowDown') { e.preventDefault(); anchor.current?.querySelector<HTMLButtonElement>('.jcv-list button')?.focus() }
        }} /></div>
      <section className="jcv-list" onKeyDown={e => {
        if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return
        e.stopPropagation()
        e.preventDefault()
        const target = e.target as HTMLElement
        const item = e.key === 'ArrowDown' ? target.nextElementSibling : target.previousElementSibling
        if (item instanceof HTMLElement) item.focus()
        else if (e.key === 'ArrowUp') anchor.current?.querySelector('input')?.focus()
      }}>
        {matches.map(v => <button key={v.id} aria-pressed={v.id === source.id} title={clipName(v)} onClick={() => pick(v.id)}>
          <img loading="lazy" alt="" src={v.thumb} />
          <span><strong>{clipName(v)}</strong><small>{v.category}　·　{v.width} × {v.height}　·　{clock(v.duration)}</small></span>
          {v.id === source.id ? <Check /> : v.id === opposite && <em>交换</em>}
        </button>)}
        {!matches.length && <p>没有匹配的视频</p>}
      </section>
    </div>}
  </div>
}

export default function Review(props: ReviewProps) {
  const videos = props.assets.filter(a => a.kind === 'video')
  if (!videos.length) return <div className="jc-review jc-review-empty">
    <MonitorPlay size={40} strokeWidth={1.35} />
    <strong>还没有可审看的视频</strong>
    <span>将视频拖入工作台，添加第二条后即可同步对比。</span>
  </div>
  const selected = videos.find(a => a.id === props.selected?.id)
  return <Comparison key={JSON.stringify([props.projectId, selected?.id, props.startTime])} {...props} videos={videos} selected={selected} />
}

function Comparison({ videos, selected, startTime, ...props }: ReviewProps & { videos: Asset[] }) {
  const [mode, setMode] = useState<Mode>('pair')
  const key = `jingchang.${props.projectId}.review.sources`
  const [ids, setIds] = useState<string[]>(() => {
    let saved: string[] = []
    try {
      const previous: unknown = JSON.parse(localStorage.getItem(key) || '[]')
      if (Array.isArray(previous)) saved = previous.filter(id => videos.some(v => v.id === id))
    } catch { /* Source selection is optional when browser storage is unavailable. */ }
    const first = selected?.id ?? saved[0] ?? videos[0].id
    const second = saved[1] === first ? saved[0] : saved[1]
    return second ? [first, second] : [first]
  })
  const first = videos.find(a => a.id === ids[0]) ?? videos[0]
  const rest = videos.filter(a => a.id !== first.id)
  const second = rest.find(a => a.id === ids[1]) ?? rest[0]
  const clips = second ? [first, second] : [first]
  const cursor = useRef(clamp(selected && startTime != null && Number.isFinite(startTime) ? startTime : first.focus || 0,
    lastFrame(first.duration, first.fps || 24)))
  const choose = (track: number, id: string) => {
    const next = clips.map(a => a.id)
    const other = next.indexOf(id)
    if (other >= 0) next[other] = next[track]
    next[track] = id
    setIds(next)
    try { localStorage.setItem(key, JSON.stringify(next)) }
    catch { props.toast('浏览器未允许记录本次片源选择') }
  }
  return <Viewer key={JSON.stringify(clips.map(a => a.id))} {...props} videos={videos} clips={clips} choose={choose}
    cursor={cursor} mode={second ? mode : 'A'} setMode={setMode} />
}

function Viewer({ projectId, capture, toast, videos, clips, choose, cursor, mode, setMode }: ViewerProps) {
  const root = useRef<HTMLDivElement>(null)
  const media = useRef<(HTMLVideoElement | null)[]>([])
  const [lengths, setLengths] = useState(() => clips.map(a => a.duration || 0))
  const [ready, setReady] = useState(() => clips.map(() => false))
  const [failed, setFailed] = useState(() => clips.map(() => false))
  const [playing, setPlaying] = useState(false)
  const [time, setTime] = useState(() => {
    const step = clips[0].fps || 24
    const upper = Math.max(...clips.map(v => v.duration))
    return Math.min(lastFrame(upper, step), frameIndex(cursor.current, step) / step)
  })
  const [hint, setHint] = useState<number | null>(null)
  const [keys, showKeys] = useState(false)
  const [loop, setLoop] = useState(false)
  const repeat = useRef(false)
  const [region, setRegion] = useState<{ start: number; end: number }>()
  const [deleted, setDeleted] = useState<Note>()
  const [rate, setRate] = useState(1)
  const [audio, setAudio] = useState(mode === 'B' ? 1 : 0)
  const wipe = mode === 'wipe'
  const [split, setSplit] = useState(50)
  const [fullscreen, setFullscreen] = useState(false)
  const [menu, setMenu] = useState(-1)
  const [saving, setSaving] = useState(false)
  const [drawer, setDrawer] = useState<'notes' | 'quality' | null>(null)
  const [editing, setEditing] = useState('')
  const noteKey = 'review-' + clips.map(a => a.id).sort().join('-')
  const [notes, setNotes, notesReady] = useDocument<Note[]>(projectId, noteKey, emptyNotes)
  const [pendingOnly, setPendingOnly] = useState(false)
  const pending = notes.filter(note => note.status !== 'resolved')
  const shown = pendingOnly ? pending : notes
  const frameLoop = useRef(0)
  const generation = useRef(0)
  const duration = Math.max(...lengths)
  const leader = lengths.indexOf(duration)
  const fps = clips[0].fps || 24
  const last = lastFrame(duration, fps)
  const dual = clips.length === 2
  const available = ready.every(Boolean) && !failed.some(Boolean) && duration > 0
  const ratio = (seconds: number) => duration ? clamp(seconds / duration * 100, 100) + '%' : '0%'
  const frameAt = (i: number, seconds: number) => {
    const sourceFps = clips[i].fps || fps
    return Math.min(frameIndex(seconds, sourceFps) / sourceFps, lastFrame(lengths[i], sourceFps))
  }

  useEffect(() => {
    cursor.current = time
  }, [time, cursor])
  useEffect(() => {
    const update = () => setFullscreen(document.fullscreenElement === root.current)
    const close = (event: PointerEvent) => {
      if (!(event.target as Element).closest('.jcr-capture')) setMenu(-1)
      if (!(event.target as Element).closest('.jcr-shortcuts')) showKeys(false)
    }
    document.addEventListener('fullscreenchange', update)
    document.addEventListener('pointerdown', close)
    return () => {
      document.removeEventListener('fullscreenchange', update)
      document.removeEventListener('pointerdown', close)
      generation.current++
      cancelAnimationFrame(frameLoop.current)
    }
  }, [])

  function pause() {
    generation.current++
    cancelAnimationFrame(frameLoop.current)
    media.current.forEach(v => v?.pause())
    setPlaying(false)
  }

  function seek(seconds: number, exact = false) {
    if (!available) return
    pause()
    const target = exact ? clamp(seconds, duration) : Math.min(frameIndex(clamp(seconds, duration), fps) / fps, last)
    media.current.forEach((v, i) => {
      if (v) v.currentTime = Math.min(target, lastFrame(lengths[i], clips[i].fps || fps))
    })
    setTime(target)
  }

  function togglePlayback() {
    if (!available) return
    if (playing) {
      seek(media.current[leader]?.currentTime ?? time)
      return
    }
    const start = loop && region
      ? (time < region.start || time >= region.end - 0.000001 ? region.start : time)
      : time >= last ? 0 : time
    if (start !== time || !start) seek(start)
    startPlayback(start)
  }

  function startPlayback(start: number, speed = rate) {
    const token = ++generation.current
    const master = media.current[leader]!
    setPlaying(true)
    const tick = () => {
      if (token !== generation.current) return
      const position = master.currentTime
      if (master.ended || position >= duration || (repeat.current && region && position >= region.end)) {
        if (repeat.current) {
          const from = region?.start ?? 0
          const currentRate = master.playbackRate
          seek(from)
          startPlayback(from, currentRate)
          return
        }
        seek(last)
        return
      }
      setTime(position)
      // A shorter clip holds its last frame while the longer clip keeps playing.
      media.current.forEach((v, i) => {
        if (!v || i === leader || v.seeking || position >= lengths[i]) return
        if (Math.abs(v.currentTime - position) > 1.5 / (clips[i].fps || fps)) {
          v.currentTime = Math.min(position, lastFrame(lengths[i], clips[i].fps || fps))
        }
      })
      frameLoop.current = requestAnimationFrame(tick)
    }
    Promise.all(media.current.map((v, i) => {
      if (!v || start >= lengths[i]) return
      v.playbackRate = speed
      return v.play()
    })).then(tick).catch(() => {
      if (token !== generation.current) return
      pause()
      toast('无法播放，请检查视频格式或重新选择片源')
    })
  }

  async function takeFrame(i: number, role: FrameRole) {
    setMenu(-1)
    if (saving || !available) return
    const current = media.current[leader]?.currentTime ?? time
    seek(current)
    setSaving(true)
    try {
      await capture(clips[i], frameAt(i, current), role)
    } catch (error) {
      toast(error instanceof Error ? error.message : '截帧失败')
    } finally {
      setSaving(false)
    }
  }

  function setBoundary(which: 'start' | 'end' | 'clear') {
    if (!available) return
    hold()
    if (which === 'clear') {
      setRegion(undefined)
      repeat.current = false
      setLoop(false)
      return
    }
    const frame = frameIndex(media.current[leader]?.currentTime ?? time, fps)
    const start = which === 'start' ? Math.min(last, frame / fps) : region?.start ?? 0
    const end = which === 'end' ? Math.min(duration, (frame + 1) / fps) : region?.end ?? duration
    if (end <= start) { toast('循环入点需要早于出点，请先调整另一端。'); return }
    setRegion({ start, end })
    repeat.current = true
    setLoop(true)
    if (which === 'end') seek(start)
  }

  function exportNotes(format: 'csv' | 'srt') {
    if (!notesReady || !shown.length) return
    try {
      const name = (clips[0].name || '审片') + (pendingOnly ? '-待处理' : '-时间笔记')
      downloadText(name, format, format === 'csv' ? reviewCsv(shown, clips) : reviewSrt(shown, clips))
      toast(`已请求下载 ${shown.length} 条笔记 · ${format.toUpperCase()}`)
    } catch (error) { toast(error instanceof Error ? error.message : '导出失败，请检查标记。') }
  }

  function patchNote(id: string, patch: Partial<Note>) {
    if (notesReady) setNotes(old => old.map(n => n.id === id ? { ...n, ...patch } : n))
  }

  function mark() {
    if (!available || !notesReady) return
    const now = media.current[leader]?.currentTime ?? time
    const point = Math.min(frameIndex(now, fps) / fps, last)
    seek(point)
    const sameFrame = notes.filter(n => frameIndex(n.time, fps) === frameIndex(point, fps))
    const asset = mode === 'A' ? clips[0].id : mode === 'B' ? clips[1].id : undefined
    const previous = sameFrame.find(n => n.asset === asset) ?? sameFrame[0]
    const id = previous?.id ?? crypto.randomUUID()
    if (!previous) {
      const next: Note = { id, time: point, text: '', asset, status: 'open' }
      setNotes(old => [...old, next].sort((a, b) => a.time - b.time))
    }
    if (previous?.status === 'resolved') setPendingOnly(false)
    setDrawer('notes')
    setEditing(id)
  }

  function jumpNote(note: Note) {
    const track = clips.findIndex(clip => clip.id === note.asset)
    if (track >= 0 && (mode === 'A' || mode === 'B')) locateFinding(track, note.time)
    else seek(note.time, true)
    setEditing(note.id)
    setDrawer('notes')
  }

  function locateFinding(track: number, seconds: number) {
    if (!available) return
    setMode(track === 0 ? 'A' : 'B')
    if (audio !== -1) setAudio(track)
    if (loop && region && (seconds < region.start || seconds >= region.end)) {
      repeat.current = false
      setLoop(false)
    }
    seek(seconds, true)
  }

  function annotate(track: number, findings: Finding[]) {
    if (!notesReady || !findings.length) return
    const result = mergeQualityNotes(notes, clips[track], findings, fps)
    if (!result.first) return
    setNotes(result.notes)
    setPendingOnly(false)
    setEditing(result.first.id)
    setDrawer('notes')
    locateFinding(track, result.first.time)
    toast(result.added ? '已将 ' + result.added + ' 处技术疑点写入时间笔记，同帧意见已合并' : '这些疑点已在时间笔记中')
  }
  function navigateNotes(next: boolean) {
    const sorted = [...shown].sort((a, b) => a.time - b.time)
    const sequence = next ? sorted : sorted.reverse()
    const marker = sequence.find(n => next ? n.time > time + 0.5 / fps : n.time < time - 0.5 / fps) ?? sequence[0]
    if (marker) jumpNote(marker)
  }

  function hold() {
    if (playing) seek(media.current[leader]?.currentTime ?? time)
  }

  useEffect(() => {
    if (drawer !== 'notes' || !editing) return
    const input = root.current?.querySelector<HTMLTextAreaElement>('.jcr-note.is-editing textarea')
    input?.scrollIntoView({ block: 'nearest' })
    input?.focus({ preventScroll: true })
  }, [editing, drawer])

  useEffect(() => {
    function keydown(e: KeyboardEvent) {
      if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || !root.current?.getClientRects().length ||
        document.querySelector('.jc-cut,.jc-veil,[role="dialog"][aria-modal="true"]')) return
      if (e.key === 'Escape') {
        if (menu >= 0) setMenu(-1)
        else if (keys) showKeys(false)
        else setDrawer(null)
        return
      }
      const target = e.target as HTMLElement
      if (target.closest('input:not([type="range"]),textarea,select,[contenteditable=true],.jcv-menu') ||
          target.closest('button') && e.code === 'Space') return
      if (e.code === 'Space') { if (!e.repeat) togglePlayback() }
      else if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
        if (target.closest('.jcr-wipe')) return
        seek(time + (e.key === 'ArrowLeft' ? -1 : 1) * (e.shiftKey ? 5 : 1) / fps)
      }
      else if (e.key === 'Home') seek(0)
      else if (e.key === 'End') seek(last)
      else if (e.key === '?') showKeys(v => !v)
      else if (e.code === 'KeyF' && !e.repeat) void toggleFullscreen()
      else if (e.code === 'KeyW' && !e.repeat && dual) setMode(wipe ? 'pair' : 'wipe')
      else if (e.code === 'KeyI' && !e.repeat) setBoundary('start')
      else if (e.code === 'KeyO' && !e.repeat) setBoundary('end')
      else if (e.code === 'BracketLeft' || e.code === 'BracketRight') navigateNotes(e.code === 'BracketRight')
      else if (e.code === 'KeyM') { if (!e.repeat) mark() }
      else return
      e.preventDefault()
    }
    window.addEventListener('keydown', keydown)
    return () => window.removeEventListener('keydown', keydown)
  })

  const rulerStep = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600].find(n => duration / n <= 10)
    ?? Math.ceil(duration / 600) * 60
  const ticks = Array.from({ length: Math.ceil(duration / rulerStep) }, (_, i) => i * rulerStep)
  const toggleFullscreen = async () => {
    try {
      if (fullscreen) await document.exitFullscreen()
      else await root.current?.requestFullscreen()
    } catch { toast('浏览器暂不支持全屏审看') }
  }

  return <div ref={root} className="jc-review">
    <section className="jcr-workspace" aria-label="审片播放器">
      <div className="jcr-tools">
        {dual ? <>
          <div className="jcr-switch" role="group" aria-label="对比方式">
            <button aria-pressed={mode === 'pair'} onClick={() => setMode('pair')}><Columns2 />并排</button>
            <button aria-pressed={wipe} title="拖动分割线对比两版 (W)" onClick={() => setMode('wipe')}><SquareSplitHorizontal />分屏</button>
            {(['A','B'] as const).map((which, i) => <button key={which} aria-pressed={mode === which}
              title={`仅显示 ${which}，同步切换声音`}
              onClick={() => { setMode(which); if (audio !== -1) setAudio(i) }}>仅 {which}</button>)}
          </div>
          <span className="jcr-sync"><Link2 />同步播放</span>
          <button className="jcr-exchange" title="交换 A、B 片源" onClick={() => choose(0, clips[1].id)}><ArrowLeftRight /><span>交换</span></button>
        </> : <span className="jcr-sync"><Film />单片审看</span>}
        <div className="jcr-shortcuts">
          <button className="jcr-icon" title="快捷键 (?)" aria-expanded={keys} onClick={() => showKeys(!keys)}><Keyboard /></button>
          {keys && <div className="jcr-popover">
            {[['播放 / 暂停', '空格'], ['逐帧移动', '←  →'], ['移动 5 帧', 'Shift + ← / →'], ['首帧 / 末帧', 'Home / End'],
              ['循环入点 / 出点', 'I / O'], ['添加标记', 'M'], ['上个 / 下个标记', '[  ]'], ['切换分屏', 'W'], ['全屏审看', 'F']].map(([name, key]) =>
              <span key={name}>{name}<kbd>{key}</kbd></span>)}
          </div>}
        </div>
        <button className="jcr-quality-toggle" aria-expanded={drawer === 'quality'} title="智能审片 · 本机技术检查"
          onClick={() => { hold(); setDrawer(drawer === 'quality' ? null : 'quality') }}>
          <ScanLine />智能审片
        </button>
        <button className="jcr-notes-toggle" aria-expanded={drawer === 'notes'} onClick={() => setDrawer(drawer === 'notes' ? null : 'notes')}>
          <NotebookPen />时间笔记 <span>{notes.length}</span>
        </button>
        <button className="jcr-icon" title={fullscreen ? '退出全屏' : '全屏审看'} onClick={toggleFullscreen}>
          {fullscreen ? <Minimize /> : <Maximize />}
        </button>
      </div>
      <div className="jcr-sources">
        {clips.map((clip, i) => <div className="jcr-source" key={clip.id}>
          <b className="jcr-track-letter">{letters[i]}</b>
          <VideoPicker source={clip} title={`${letters[i]} 片源`} videos={videos} opposite={clips[1 - i]?.id}
            select={id => choose(i, id)} onOpen={hold} />
          <button className="jcr-icon jcr-volume" aria-pressed={audio === i}
            title={audio === i ? `静音 ${letters[i]}` : `监听 ${letters[i]} 的声音`}
            onClick={() => setAudio(audio === i ? -1 : i)}>
            {audio === i ? <Volume2 /> : <VolumeX />}
          </button>
          <div className="jcr-capture">
            <button disabled={!available || saving} aria-expanded={menu === i} aria-label={`${letters[i]} 截帧`}
              onClick={() => { hold(); setMenu(menu === i ? -1 : i) }}>
              {saving ? <LoaderCircle className="jcr-loading" /> : <Camera />}<span>截帧</span><ChevronDown />
            </button>
            {menu === i && <div className="jcr-popover">
              <button onClick={() => takeFrame(i, 'first')}><GalleryHorizontal />设为首帧</button>
              <button onClick={() => takeFrame(i, 'last')}><ImageDown />设为尾帧</button>
              <button onClick={() => takeFrame(i, 'save')}><ImagePlus />存入素材库</button>
            </div>}
          </div>
        </div>)}
      </div>
      <div className={`jcr-stage${wipe ? ' is-wipe' : ''}`} style={{ '--split': split + '%' } as CSSProperties}>
        {clips.map((clip, i) => <div key={clip.id} className="jcr-screen" hidden={mode === letters[1 - i]}>
          <video ref={node => { media.current[i] = node }} src={clip.url}
            preload="auto" playsInline muted={audio !== i} aria-label={`${letters[i]} ${clipName(clip)}`}
            poster={'/poster/'+clip.id}
            onClick={togglePlayback}
            onLoadedMetadata={e => {
              const seconds = e.currentTarget.duration
              if (Number.isFinite(seconds)) {
                setLengths(old => old.map((v, j) => j === i ? seconds : v))
                e.currentTarget.currentTime = Math.min(time, lastFrame(seconds, clip.fps || fps))
              }
            }}
            onLoadedData={() => setReady(old => old.map((v, j) => j === i || v))}
            onError={() => {
              pause()
              setFailed(old => old.map((v, j) => j === i || v))
            }}
          />
          {!ready[i] && !failed[i] && <LoaderCircle className="jcr-loading jcr-buffer" />}
          {dual && mode !== 'pair' && !wipe && <span className="jcr-tag">仅 {letters[i]}</span>}
          {lengths[i] < duration - 1 / fps && time >= lengths[i] && <span className="jcr-tail">已到末帧</span>}
          {failed[i] && <span className="jcr-error">{letters[i]} 片源无法播放，请更换视频</span>}
        </div>)}
        {wipe && <>
          <div className="jcr-divider"><ChevronsLeftRight /></div>
          <input className="jcr-wipe" type="range" min={0} max={100} step={0.1} value={split}
            aria-label="分屏位置" aria-valuetext={`左侧 ${Math.round(split)}%`}
            onChange={e => setSplit(Number(e.target.value))} onDoubleClick={() => setSplit(50)} />
        </>}
      </div>
      <div className="jcr-transport">
        <div className="jcr-clock" title="分、秒、帧">
          <strong>{timecode(time, fps)}</strong><span> / {timecode(duration, fps)}</span>
          <div className="jcr-range">
            <button title="设循环入点 (I)" aria-label="设循环入点" disabled={!available} onClick={() => setBoundary('start')}>I</button>
            <button title="设循环出点，包含当前帧 (O)" aria-label="设循环出点" disabled={!available} onClick={() => setBoundary('end')}>O</button>
            {region && <button title="清除循环区间" onClick={() => setBoundary('clear')}><X /></button>}
          </div>
        </div>
        <div className="jcr-controls">
          <button className="jcr-icon" disabled={!available} title="跳至开头" onClick={() => seek(0)}><SkipBack /></button>
          <button className="jcr-icon" disabled={!available} title="上一帧 (←)" onClick={() => seek(time - 1 / fps)}><StepBack /></button>
          <button className="jcr-play" disabled={!available} title={playing ? '暂停 (空格)' : '播放 (空格)'} onClick={togglePlayback}>
            {playing ? <Pause /> : <Play />}
          </button>
          <button className="jcr-icon" disabled={!available} title="下一帧 (→)" onClick={() => seek(time + 1 / fps)}><StepForward /></button>
          <button className="jcr-icon" disabled={!available} title="跳至末帧" onClick={() => seek(last)}><SkipForward /></button>
        </div>
        <div className="jcr-actions">
          <button className="jcr-icon jcr-loop" aria-pressed={loop} title={region ? '区间循环' : '循环播放'}
            onClick={() => {
              if (region && playing) hold()
              repeat.current = !loop
              setLoop(!loop)
            }}><Repeat /></button>
          <label className="jcr-rate">{rate}×<ChevronDown />
            <select aria-label="播放速度" value={rate} onChange={e => {
              const speed = Number(e.target.value)
              setRate(speed)
              media.current.forEach(v => { if (v) v.playbackRate = speed })
            }}>
              {[0.25, 0.5, 0.75, 1, 1.25, 1.5, 2].map(n => <option key={n} value={n}>{n}×</option>)}
            </select>
          </label>
          <button className="jcr-mark" disabled={!available || !notesReady} onClick={mark} title="标记当前帧 (M)"><Flag />标记<kbd>M</kbd></button>
        </div>
      </div>
      <div className="jcr-timeline">
        <div className="jcr-axis" onPointerMove={e => {
          const rect = e.currentTarget.getBoundingClientRect()
          setHint(clamp((e.clientX - rect.left) / rect.width, 1) * duration)
        }} onPointerLeave={() => setHint(null)}>
          <div className="jcr-ruler" style={{ backgroundSize: ratio(rulerStep / 5) + ' 5px' }}>
            {ticks.map(n => n < duration * 0.94 && <span key={n} style={{ left: ratio(n) }}>{clock(n)}</span>)}
            <span>{clock(duration)}</span>
          </div>
          {clips.map((clip, i) => <div key={clip.id} className="jcr-track">
            <button className="jcr-track-sound" title={`${audio === i ? '静音' : '监听'} ${letters[i]} 轨`}
              aria-pressed={audio === i} onClick={() => setAudio(audio === i ? -1 : i)}>
              {letters[i]}{audio === i ? <Volume2 /> : <VolumeX />}</button>
            <div style={{ width: ratio(lengths[i]) }}>
              <span>{clipName(clip)}</span>
              <img alt="" draggable={false} src={`/strip/${encodeURIComponent(clip.id)}`} onError={e => { e.currentTarget.hidden = true }} />
            </div>
          </div>)}
          {region && <div className={`jcr-region${loop ? ' is-on' : ''}`}
            style={{ left: ratio(region.start), width: ratio(region.end - region.start) }} />}
          <div className="jcr-playhead" style={{ left: ratio(time) }} />
          {hint !== null && <output className="jcr-preview" style={{ left: ratio(hint) }}>{timecode(Math.min(hint, last), fps)}</output>}
          <input className="jcr-seek" type="range" min={0} max={duration} step="any" value={time}
            disabled={!available} aria-label="播放进度" aria-valuetext={timecode(time, fps)}
            onChange={e => seek(Number(e.target.value))}
            onKeyDown={e => {
              if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
                e.preventDefault()
                seek(time + (e.key === 'ArrowLeft' ? -1 : 1) * (e.shiftKey ? 5 : 1) / fps)
              }
            }} />
          {shown.map(note => <button key={note.id} className={`jcr-pin${note.status === 'resolved' ? ' is-resolved' : ''}`} style={{ left: ratio(note.time) }}
            title={timecode(note.time, fps) + ' ' + note.text}
            onClick={() => jumpNote(note)}><Flag /></button>)}
        </div>
      </div>
    </section>
    <QualityPanel active={drawer === 'quality'} projectId={projectId} clips={clips} only={mode === 'B' ? 1 : mode === 'A' ? 0 : undefined}
      available={available} notes={notes} notesReady={notesReady} locate={locateFinding} annotate={annotate}
      close={() => setDrawer(null)} />
    {drawer === 'notes' && <aside className="jcr-notes">
      <div className="jcr-notes-header">
        <strong>时间笔记　{notes.length}</strong>
        <button className="jcr-icon" disabled={!shown.length} title="上个标记" onClick={() => navigateNotes(false)}><ChevronLeft /></button>
        <button className="jcr-icon" disabled={!shown.length} title="下个标记" onClick={() => navigateNotes(true)}><ChevronRight /></button>
        <button className="jcr-icon" title="关闭时间笔记" onClick={() => setDrawer(null)}><X /></button>
      </div>
      <div className="jcr-export">
        <button aria-pressed={pendingOnly} title="只看待处理或显示全部" onClick={() => setPendingOnly(!pendingOnly)}>
          待处理 {pending.length}
        </button>
        <button disabled={!notesReady || !shown.length} title="导出当前列表 CSV" onClick={() => exportNotes('csv')}><Download />CSV</button>
        <button disabled={!notesReady || !shown.length} title="导出当前列表 SRT" onClick={() => exportNotes('srt')}><Download />SRT</button>
      </div>
      {deleted && notesReady && <button className="jcr-undo" onClick={() => {
        setNotes(old => old.some(n => n.id === deleted.id || (n.time === deleted.time && n.asset === deleted.asset))
          ? old : [...old, deleted].sort((a,b) => a.time - b.time))
        setDeleted(undefined)
      }}><Undo2 />撤销删除 {timecode(deleted.time, fps)}</button>}
      {!notesReady && <div className="jcr-no-notes" role="status"><LoaderCircle className="jcr-loading" />正在读取笔记…</div>}
      {notesReady && pendingOnly && notes.length > 0 && !shown.length && <div className="jcr-no-notes">
        <CheckCircle2 size={28} />全部标记已解决<button onClick={() => setPendingOnly(false)}>查看全部</button>
      </div>}
      {notesReady && !notes.length && <div className="jcr-no-notes">
        <NotebookPen size={28} /><strong>暂无标记</strong><span>按 M 标记当前帧并添加笔记</span>
        <button disabled={!available} onClick={mark}><Flag />标记当前帧</button>
      </div>}
      <div className="jcr-note-list">
        {notesReady && shown.map(note => <div key={note.id} className={`jcr-note${editing === note.id ? ' is-editing' : ''}`}>
          <div>
            <button title="跳转至标记" onClick={() => jumpNote(note)}>
              <Flag />{timecode(note.time, fps)}
            </button>
            <button className="jcr-resolve" aria-pressed={note.status === 'resolved'}
              title={note.status === 'resolved' ? '重新打开批注' : '标为已解决'}
              onClick={() => patchNote(note.id, { status: note.status === 'resolved' ? 'open' : 'resolved' })}>
              <CheckCircle2 />{note.status === 'resolved' ? '已解决' : '待处理'}
            </button>
            <button className="jcr-icon" title="删除标记" onClick={() => { setDeleted(note); setNotes(old => old.filter(n => n.id !== note.id)) }}>
              <Trash2 />
            </button>
          </div>
          <div className="jcr-note-meta">
            <input aria-label="镜头编号" placeholder="镜头编号（可选）" value={note.shot || ''} maxLength={80}
              onFocus={hold} onChange={e => patchNote(note.id, { shot: e.target.value })} />
            {dual && <select aria-label="批注对象" value={note.asset || ''} onChange={e => patchNote(note.id, { asset: e.target.value })}>
              <option value="">A + B</option>
              {clips.map((c, i) => <option key={c.id} value={c.id}>仅 {letters[i]}</option>)}
            </select>}
          </div>
          <textarea aria-label={`${timecode(note.time, fps)} 的笔记`} placeholder="添加审看意见…" value={note.text}
            onFocus={() => { hold(); setEditing(note.id) }}
            onChange={e => patchNote(note.id, { text: e.target.value })} />
        </div>)}
      </div>
    </aside>}
  </div>
}
