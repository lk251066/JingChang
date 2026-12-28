import { useEffect, useRef, useState } from 'react'
import type { KeyboardEvent, PointerEvent } from 'react'
import {
  AudioLines, Check, ChevronDown, Clapperboard, Copy, Film, Headphones, LoaderCircle, Minus, Music2,
  Pause, Play, Plus, Redo2, RotateCcw, Save, Search, SkipBack, SlidersHorizontal, Trash2, Undo2,
  Upload, Volume2, VolumeX, X
} from 'lucide-react'
import type { Asset } from './types'
import { api } from './sync'
import './mixer.css'

type Props = {
  projectId: string
  assets: Asset[]
  selected?: Asset
  toast: (message: string) => void
  onClose: () => void
  onResult: (asset: Asset) => void
}
type Source = { id: string; name: string; duration: number; url: string }
type Track = {
  id: string; asset: string; label: string
  start: number; end: number; offset: number
  gain_db: number; fade_in: number; fade_out: number; muted: boolean
}
type Mix = { video: string; original_db: number; muted: boolean; tracks: Track[] }
type Snapshot = { rev: number; value: Mix | null }
type Drag = { x: number; width: number; track: Track; mode: 'move' | 'left' | 'right' }
const initial: Mix = { video: '', original_db: 0, muted: false, tracks: [] }
const maxTracks = 16
const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v))
const ms = (v: number) => Math.round(v * 1000) / 1000
const pad = (v: number) => String(v).padStart(2, '0')
function clock(s: number) {
  const n = Math.max(0, Math.round(s * 1000))
  return pad(Math.floor(n / 60000)) + ':' + pad(Math.floor(n / 1000) % 60) + '.' + String(n % 1000).padStart(3, '0')
}
function level(db: number) { return (db > 0 ? '+' : '') + db + ' dB' }
function lengthOf(track: Track, duration: number) {
  return Math.max(0, Math.min(track.end - track.start, duration - track.offset))
}
function fit(track: Track, duration: number): Track {
  const offset = clamp(track.offset, 0, Math.max(0, duration - 0.001))
  const length = Math.max(0, Math.min(track.end - track.start, duration - offset))
  const fade_in = Math.min(track.fade_in, length)
  return { ...track, offset, fade_in, fade_out: Math.min(track.fade_out, length - fade_in) }
}
function errorText(e: unknown) { return e instanceof Error ? e.message : '操作失败，请稍后再试' }
function trackId() {
  if (crypto.randomUUID) return crypto.randomUUID()
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6] & 15) | 64
  bytes[8] = (bytes[8] & 63) | 128
  return [...bytes].map((b, i) => ([4, 6, 8, 10].includes(i) ? '-' : '') + b.toString(16).padStart(2, '0')).join('')
}

// The video is the transport clock. Each occurrence of a sound has its own streaming player.
// Only the gain is processed by Web Audio, so long takes never have to be decoded into memory.
class Monitor {
  private context?: AudioContext
  private bus?: AnalyserNode
  private samples = new Float32Array(2048)
  private meter?: HTMLElement
  private peak = 0
  private gains = new WeakMap<HTMLMediaElement, GainNode>()
  private failed = new WeakSet<HTMLAudioElement>()
  private active = new Map<string, HTMLAudioElement>()
  private fallback = false
  constructor(private warn: (message: string) => void) {}

  private gain(element: HTMLMediaElement, value: number) {
    let control = this.gains.get(element)
    if (!control && this.context) {
      try {
        control = this.context.createGain()
        control.gain.value = value
        this.context.createMediaElementSource(element).connect(control).connect(this.bus ?? this.context.destination)
        this.gains.set(element, control)
      } catch { control = undefined }
    }
    if (control) control.gain.setTargetAtTime(value, control.context.currentTime, 0.006)
    else {
      element.volume = clamp(value, 0, 1)
      if (value > 1 && !this.fallback) {
        this.fallback = true
        this.warn('此浏览器试听增益最高为 0 dB，渲染仍会使用已设增益。')
      }
    }
  }

  start(video: HTMLVideoElement, mix: Mix, root: HTMLElement) {
    try {
      this.context ??= new AudioContext()
      if (!this.bus) {
        this.bus = this.context.createAnalyser()
        this.bus.fftSize = this.samples.length
        this.bus.connect(this.context.destination)
      }
      this.meter = root.querySelector<HTMLElement>('.jcm-meter') ?? undefined
      if (this.context.state !== 'running') void this.context.resume().catch(() => this.warn('浏览器未允许声音播放，请重新试听。'))
    } catch { /* HTML media volume is available without Web Audio. */ }
    this.failed = new WeakSet()
    this.gain(video, mix.muted ? 0 : 10 ** (mix.original_db / 20))
    this.sync(video, mix, root)
  }

  sync(video: HTMLVideoElement, mix: Mix, root: HTMLElement) {
    if (video.paused || video.seeking || video.readyState < 3) { this.stop(); return }
    this.gain(video, mix.muted ? 0 : 10 ** (mix.original_db / 20))
    const time = video.currentTime
    const players = root.querySelectorAll<HTMLAudioElement>('audio[data-track]')
    const audible = new Set<string>()
    mix.tracks.forEach((track, i) => {
      const player = players[i]
      const relative = time - track.offset
      const length = lengthOf(track, video.duration)
      if (!player || !player.getAttribute('src') || this.failed.has(player) || track.muted || relative < 0 || relative >= length) return
      audible.add(track.id)
      this.active.set(track.id, player)
      const envelope = Math.min(1, track.fade_in ? relative / track.fade_in : 1, track.fade_out ? (length - relative) / track.fade_out : 1)
      this.gain(player, 10 ** (track.gain_db / 20) * envelope)
      const target = track.start + relative
      if (!player.seeking && (player.paused || Math.abs(player.currentTime - target) > 0.085)) player.currentTime = target
      if (player.paused && !player.ended) void player.play().catch(e => {
        if (e.name === 'AbortError') return
        this.failed.add(player)
        this.warn('无法试听「' + track.label + '」，请检查音频格式。')
      })
    })
    for (const [id, player] of this.active) {
      if (!audible.has(id)) { player.pause(); this.active.delete(id) }
    }
    if (this.bus && this.meter) {
      this.bus.getFloatTimeDomainData(this.samples)
      let peak = 0
      for (const sample of this.samples) peak = Math.max(peak, Math.abs(sample))
      this.peak = Math.max(peak, this.peak * 0.91)
      const db = 20 * Math.log10(Math.max(this.peak, 0.001))
      this.meter.style.setProperty('--signal', clamp((db + 60) / 60, 0, 1) * 100 + '%')
      this.meter.classList.toggle('is-hot', db >= 0)
    }
  }

  stop() {
    this.active.forEach(player => player.pause())
    this.active.clear()
    this.peak = 0
    this.meter?.style.setProperty('--signal', '0%')
    this.meter?.classList.remove('is-hot')
  }
  destroy() { this.stop(); void this.context?.close() }
}

export default function Mixer({ projectId, assets, selected, onClose, onResult, toast }: Props) {
  const path = '/p/' + encodeURIComponent(projectId) + '/mix'
  const videos = assets.filter(a => a.kind === 'video')
  const [mix, setMix] = useState<Mix>(initial)
  const [snapshot, setSnapshot] = useState<Snapshot>({ rev: -1, value: null })
  const [sources, setSources] = useState<Source[]>([])
  const [selectedId, select] = useState('')
  const [name, setName] = useState('混音版')
  const [query, setQuery] = useState('')
  const [time, setTime] = useState(0)
  const [playing, setPlaying] = useState(false)
  const [audition, setAudition] = useState('')
  const [busy, setBusy] = useState('正在读取工程')
  const [error, setError] = useState('')
  const [zoom, setZoom] = useState(1)
  const [dragging, setDragging] = useState(false)
  const dialog = useRef<HTMLDivElement>(null)
  const video = useRef<HTMLVideoElement>(null)
  const auditionRef = useRef<HTMLAudioElement>(null)
  const library = useRef<HTMLInputElement>(null)
  const scroller = useRef<HTMLDivElement>(null)
  const monitor = useRef<Monitor | null>(null)
  const drag = useRef<Drag | null>(null)
  const request = useRef(0)
  const history = useRef<{ past: Mix[]; future: Mix[]; group: string; at: number }>({ past: [], future: [], group: '', at: 0 })
  const source = videos.find(v => v.id === mix.video)
  const duration = source?.duration ?? 0
  const track = mix.tracks.find(t => t.id === selectedId)
  const byId = new Map(sources.map(s => [s.id, s]))
  const audio = track && byId.get(track.asset)
  const loaded = snapshot.rev >= 0
  const dirty = loaded && JSON.stringify(snapshot.value ?? initial) !== JSON.stringify(mix)
  const locked = !!busy || !loaded
  const wrongTrack = mix.tracks.findIndex(t => !byId.has(t.asset) || t.start < 0 || t.end > byId.get(t.asset)!.duration + 0.000001
    || lengthOf(t, duration) < 0.000999 || !t.label.trim())
  const issue = !loaded ? '' : !source ? (mix.video ? '原视频不可用，请更换片源。' : '请先选择一条视频。')
    : duration < 0.001 || duration > 7200 ? '请选择不超过 2 小时的有效视频。'
    : wrongTrack >= 0 ? '请核对第 ' + (wrongTrack + 1) + ' 轨的素材、名称和时长。' : ''
  const count = mix.tracks.length
  const matches = sources.filter(s => s.name.toLowerCase().includes(query.trim().toLowerCase()))
  const percent = (seconds: number) => (duration ? clamp(seconds / duration, 0, 1) * 100 : 0) + '%'

  useEffect(() => {
    const previous = document.activeElement
    dialog.current?.focus()
    monitor.current = new Monitor(toast)
    void load()
    return () => {
      request.current++
      monitor.current?.destroy()
      if (previous instanceof HTMLElement) previous.focus()
    }
  }, [projectId])

  useEffect(() => {
    if (!dirty) return
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = '' }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])

  useEffect(() => {
    // Chromium drops focus to the page when the active button is disabled during a save.
    if (!busy && !dialog.current?.contains(document.activeElement)) dialog.current?.focus()
  }, [busy])

  useEffect(() => {
    if (!playing) return
    let frame = 0
    let lastPaint = 0
    const tick = (now: number) => {
      const node = video.current
      if (!node || !dialog.current || node.paused) return
      monitor.current?.sync(node, mix, dialog.current)
      if (now - lastPaint < 30) { frame = requestAnimationFrame(tick); return }
      lastPaint = now
      setTime(node.currentTime)
      if (zoom > 1 && scroller.current) {
        const box = scroller.current
        const ruler = box.querySelector('.jcm-ruler')
        if (ruler) {
          const head = ruler.clientWidth * node.currentTime / duration
          if (head < box.scrollLeft || head > box.scrollLeft + box.clientWidth - 200) box.scrollLeft = Math.max(0, head - 20)
        }
      }
      frame = requestAnimationFrame(tick)
    }
    frame = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frame)
  }, [playing, mix, zoom, duration])

  useEffect(() => {
    if (selectedId) dialog.current?.querySelector('.jcm-row.is-selected')?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  }, [selectedId])

  function pause() {
    video.current?.pause()
    monitor.current?.stop()
    auditionRef.current?.pause()
    setAudition('')
    setPlaying(false)
  }
  function seek(value: number) {
    if (locked || !source) return
    const point = clamp(value, 0, duration)
    monitor.current?.stop()
    if (video.current) video.current.currentTime = point
    setTime(point)
  }
  function play() {
    const node = video.current
    if (!node || locked || !dialog.current) return
    if (!node.paused) { pause(); return }
    pause()
    if (node.ended || node.currentTime >= duration) seek(0)
    void node.play().catch(e => { if (e.name !== 'AbortError') setError('当前视频无法试听，请检查本机播放格式。') })
    monitor.current?.start(node, mix, dialog.current)
  }
  function listen(sound: Source) {
    pause()
    if (audition === sound.id || !auditionRef.current) return
    const node = auditionRef.current
    node.src = sound.url
    setAudition(sound.id)
    void node.play().catch(e => {
      if (e.name !== 'AbortError') { setAudition(''); toast('浏览器无法试听这份声音。') }
    })
  }
  function close() {
    if (busy && loaded) return
    pause()
    if (!dirty || window.confirm('混音工程还没有保存。放弃本次更改并关闭？')) onClose()
  }
  async function load() {
    if (dirty && !window.confirm('重新载入将放弃尚未保存的更改，继续吗？')) return
    const token = ++request.current
    pause()
    setBusy('正在读取工程')
    setError('')
    try {
      const [doc, list] = await Promise.all([api<Snapshot>(path), api<{ sources: Source[] }>(path + '/sources')])
      if (token !== request.current) return
      const fallback = videos.find(v => v.id === selected?.id) ?? videos[0]
      const value = doc.value ?? { ...initial, video: fallback?.id ?? '' }
      setMix(value)
      setSnapshot({ rev: doc.rev, value })
      setSources(list.sources)
      select('')
      setTime(0)
      if (video.current) video.current.currentTime = 0
      history.current = { past: [], future: [], group: '', at: 0 }
    } catch (e) { if (token === request.current) setError(errorText(e)) }
    finally { if (token === request.current) setBusy('') }
  }
  function change(value: Mix, group = '') {
    const h = history.current
    if (!group || h.group !== group || (!drag.current && Date.now() - h.at > 700)) {
      h.past = [...h.past.slice(-49), mix]
    }
    h.at = Date.now()
    h.group = group
    h.future = []
    setMix(value)
    setError('')
  }
  function undo(redo = false) {
    if (locked) return
    const h = history.current
    const value = (redo ? h.future : h.past).pop()
    if (!value) return
    pause()
    const opposite = redo ? h.past : h.future
    opposite.push(mix)
    h.group = ''
    if (mix.video !== value.video) setTime(0)
    setMix(value)
    if (!value.tracks.some(t => t.id === selectedId)) select('')
    setError('')
  }
  function choose(id: string) {
    const item = videos.find(v => v.id === id)
    if (!item || item.id === mix.video) return
    if (mix.tracks.some(t => t.offset >= item.duration - 0.001) &&
      !window.confirm('部分声音的起点超过新片尾。切换后这些声音将移至视频开头，可以撤销。继续吗？')) return
    pause()
    setTime(0)
    select('')
    change({ ...mix, video: id, tracks: mix.tracks.map(t => fit(t.offset >= item.duration - 0.001 ? { ...t, offset: 0 } : t, item.duration)) })
  }
  function update(t: Track, patch: Partial<Track>, group = '') {
    const value = fit({ ...t, ...patch }, duration)
    change({ ...mix, tracks: mix.tracks.map(row => row.id === t.id ? value : row) }, group && t.id + group)
  }
  function add(items: Source[], point = time) {
    if (!duration || count >= maxTracks) { toast('声音已在声音库中，请先选择视频或腾出一轨。'); return }
    const chosen = items.slice(0, maxTracks - count)
    if (chosen.length < items.length) toast('已达到 16 轨上限，其余文件保留在声音库。')
    const tracks = chosen.map(s => ({
      id: trackId(), asset: s.id, label: s.name.slice(0, 80), start: 0, end: s.duration,
      offset: point + 0.001 > duration ? 0 : ms(point), gain_db: 0, fade_in: 0, fade_out: 0, muted: false
    }))
    if (!tracks.length) return
    change({ ...mix, tracks: [...mix.tracks, ...tracks.map(t => fit(t, duration))] })
    select(tracks[0].id)
  }
  async function upload(files: File[]) {
    if (locked || !files.length) return
    pause()
    const added: Source[] = []
    const problems: string[] = []
    setError('')
    setQuery('')
    for (const [i, file] of files.entries()) {
      setBusy('正在导入 ' + (i + 1) + ' / ' + files.length)
      if (!/\.(wav|mp3|m4a|flac)$/i.test(file.name) || file.size > 256 * 1024 * 1024 || !file.size) {
        problems.push(file.name + ' 格式或大小不符合要求')
        continue
      }
      try {
        const form = new FormData()
        form.append('file', file)
        const item = await api<Source>(path + '/sources', form)
        added.push(item)
        setSources(list => [item, ...list.filter(s => s.id !== item.id)])
      } catch (e) { problems.push(file.name + ' · ' + errorText(e)) }
    }
    if (added.length) add(added)
    if (problems.length) setError(problems.length + ' 个文件未导入，' + problems[0])
    setBusy('')
  }
  async function save(render = false) {
    if (locked || issue || (render && !name.trim())) return
    pause()
    setBusy('正在保存')
    setError('')
    let result: Asset | undefined
    try {
      let rev = snapshot.rev
      if (dirty || !rev || !snapshot.value?.video) {
        const saved = await api<{ rev: number }>(path, { rev, value: mix })
        rev = saved.rev
        setSnapshot({ rev, value: mix })
      }
      if (render) {
        setBusy('正在渲染新版本')
        result = await api<Asset>(path + '/render', { rev, name: name.trim() })
      } else toast('混音工程已保存')
    } catch (e) { setError(errorText(e)) }
    finally { setBusy('') }
    if (result) { onClose(); onResult(result); toast('混音版已加入素材库，原视频已保留。') }
  }
  function beginDrag(event: PointerEvent<HTMLDivElement>, row: Track) {
    if (locked || !duration || event.button !== 0) return
    event.stopPropagation()
    event.preventDefault()
    pause()
    select(row.id)
    const node = event.currentTarget
    const handle = (event.target as HTMLElement).closest('[data-edge]')?.getAttribute('data-edge')
    drag.current = { track: row, x: event.clientX, width: node.parentElement!.clientWidth,
      mode: handle === 'left' || handle === 'right' ? handle : 'move' }
    history.current.group = ''
    node.setPointerCapture(event.pointerId)
    node.focus({ preventScroll: true })
  }
  function moveDrag(event: PointerEvent<HTMLDivElement>) {
    const gesture = drag.current
    if (!gesture || !event.currentTarget.hasPointerCapture(event.pointerId)) return
    const { x, width, mode, track: t } = gesture
    const delta = ms((event.clientX - x) * duration / width)
    const length = byId.get(t.asset)?.duration ?? t.end
    if (mode === 'move') update(t, { offset: ms(t.offset + delta) }, 'drag')
    else if (mode === 'left') {
      const diff = clamp(delta, -Math.min(t.offset, t.start), lengthOf(t, duration) - 0.001)
      update(t, { start: t.start + diff, offset: t.offset + diff }, 'drag')
    } else update(t, { end: clamp(t.start + lengthOf(t, duration) + delta, t.start + 0.001, length) }, 'drag')
  }
  function keydown(event: KeyboardEvent) {
    event.stopPropagation()
    if (event.nativeEvent.isComposing) return
    const target = event.target as HTMLElement
    if (event.key === 'Escape') { event.preventDefault(); close(); return }
    if (event.key === 'Tab') {
      const choices = dialog.current?.querySelectorAll<HTMLElement>('button:enabled, input:enabled:not([hidden]), select:enabled, [tabindex="0"]')
      if (!choices?.length) { event.preventDefault(); return }
      const first = choices[0], last = choices[choices.length - 1]
      if (event.shiftKey && (target === first || target === dialog.current)) { event.preventDefault(); last.focus() }
      else if (!event.shiftKey && target === last) { event.preventDefault(); first.focus() }
      return
    }
    if (locked) return
    if ((event.ctrlKey || event.metaKey) && event.code === 'KeyS') { event.preventDefault(); void save(); return }
    if (target.closest('input,select')) return
    if ((event.ctrlKey || event.metaKey) && event.code === 'KeyZ') { event.preventDefault(); undo(event.shiftKey); return }
    if (event.code === 'Space' && !target.closest('button')) { event.preventDefault(); play() }
    if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
      event.preventDefault()
      pause()
      seek(time + (event.key === 'ArrowLeft' ? -1 : 1) * (event.shiftKey ? 10 : 1) / (source?.fps || 25))
    }
  }
  const playhead = <i className="jcm-head" style={{ left: percent(time) }} />
  const ticks = 6 * zoom
  const gain = track?.gain_db ?? mix.original_db
  const muted = track?.muted ?? mix.muted
  const actual = track ? lengthOf(track, duration) : 0
  const mute = (row?: Track) => row ? update(row, { muted: !row.muted }) : change({ ...mix, muted: !mix.muted })
  const changeGain = (value: number) => track ? update(track, { gain_db: value }, 'gain') : change({ ...mix, original_db: value }, 'original')
  return <div className="jc-mixer" onDragOver={e => {
    e.preventDefault(); e.stopPropagation()
    if (e.dataTransfer.types.includes('Files') && !locked) setDragging(true)
  }} onDragLeave={e => {
    e.stopPropagation()
    if (!(e.relatedTarget instanceof Node) || !e.currentTarget.contains(e.relatedTarget)) setDragging(false)
  }} onDrop={e => {
    e.preventDefault(); e.stopPropagation(); setDragging(false)
    if (e.dataTransfer.files.length) void upload(Array.from(e.dataTransfer.files))
  }}>
    <div className="jcm-dialog" role="dialog" aria-modal="true" aria-label="多轨混音" tabIndex={-1} ref={dialog} onKeyDown={keydown}>
      <div className="jcm-top">
        <AudioLines/><strong>多轨混音</strong>
        <span className={'jcm-status' + (dirty ? ' is-dirty' : '')} role="status">
          {busy ? <LoaderCircle className="jcm-spin"/> : dirty ? <i/> : loaded && snapshot.rev > 0 ? <Check/> : null}
          {busy || (!loaded ? '读取失败' : dirty ? '未保存' : snapshot.rev > 0 ? '已保存 · v' + snapshot.rev : '新工程')}
        </span>
        <div className="jcm-space"/>
        <button title="撤销 Ctrl+Z" disabled={locked || !history.current.past.length} onClick={() => undo()}><Undo2/></button>
        <button title="重做 Ctrl+Shift+Z" disabled={locked || !history.current.future.length} onClick={() => undo(true)}><Redo2/></button>
        <span className="jcm-divider"/>
        <button disabled={!!busy} onClick={() => void load()} title="重新载入上次保存的工程"><RotateCcw/>重新载入</button>
        <button className="jcm-outline" disabled={locked || !!issue || (!dirty && snapshot.rev > 0)} onClick={() => void save()} title="保存工程 Ctrl+S"><Save/>保存工程</button>
        <button title="关闭混音" onClick={close} disabled={!!busy && loaded}><X/></button>
      </div>
      <audio hidden ref={auditionRef} onEnded={() => setAudition('')}/>
      {mix.tracks.map(t => <audio hidden key={t.id} data-track={t.id} src={byId.get(t.asset)?.url} preload="metadata"/>)}
      <div className="jcm-work">
        <section className="jcm-library" aria-label="声音库">
          <div className="jcm-title"><Music2/><strong>声音库</strong><span>{sources.length}</span>
            <button className="jcm-outline" disabled={locked} onClick={() => library.current?.click()}><Upload/>导入</button>
          </div>
          <input ref={library} type="file" hidden multiple accept=".wav,.mp3,.m4a,.flac" disabled={locked}
            onChange={e => { void upload(Array.from(e.target.files ?? [])); e.target.value = '' }}/>
          {!!sources.length && <label className="jcm-search"><Search/><input placeholder="搜索声音" aria-label="搜索声音" value={query} onChange={e => setQuery(e.target.value)}/></label>}
          <div className="jcm-sounds">
            {matches.map(s => <div className={'jcm-sound' + (audio?.id === s.id ? ' is-active' : '')} key={s.id}
              draggable={!locked} onDragStart={e => { e.dataTransfer.setData('application/x-jingchang-sound', s.id); e.dataTransfer.effectAllowed = 'copy' }}>
              <button disabled={locked} title={audition === s.id ? '暂停试听' : '单独试听 ' + s.name} onClick={() => listen(s)}>
                {audition === s.id ? <Pause/> : <Play/>}
              </button>
              <span><b title={s.name}>{s.name}</b><small>{clock(s.duration)}</small></span>
              <button title="在播放头处添加一轨" disabled={locked || !duration || count >= maxTracks} onClick={() => add([s])}><Plus/></button>
            </div>)}
            {!sources.length && <button className="jcm-empty" disabled={locked} onClick={() => library.current?.click()}>
              <Upload/><strong>拖入或选择声音</strong><span>支持同时导入多个文件</span>
            </button>}
            {!!sources.length && !matches.length && <div className="jcm-empty">没有匹配的声音</div>}
          </div>
          <small>WAV · MP3 · M4A · FLAC　≤ 256 MiB<br/>仅在本项目的声音库中保存</small>
        </section>
        <section className="jcm-monitor" aria-label="视频与混音试听">
          <label className="jcm-source">
            <Film/><strong>{source?.name || '选择视频素材'}</strong><ChevronDown/>
            <select value={source?.id ?? ''} aria-label="选择视频素材" disabled={locked || !videos.length} onChange={e => choose(e.target.value)}>
              {!source && <option value="">选择视频素材</option>}
              {videos.map(v => <option key={v.id} value={v.id}>{v.name} · {clock(v.duration)}</option>)}
            </select>
            {source && <small>{source.width} × {source.height}</small>}
          </label>
          <div className="jcm-screen">
            {source ? <video key={source.id} ref={video} src={source.url} playsInline preload="auto" poster={source.thumb} aria-label="混音视频预览"
              onClick={play} onPlaying={() => setPlaying(true)} onWaiting={() => monitor.current?.stop()}
              onPause={e => { setPlaying(false); monitor.current?.stop(); setTime(e.currentTarget.currentTime) }}
              onTimeUpdate={e => { if (playing) { setTime(e.currentTarget.currentTime); if (dialog.current) monitor.current?.sync(e.currentTarget, mix, dialog.current) } }}
              onError={() => { pause(); setError('本机暂时无法播放该视频，请检查片源。') }}/>
              : <div className="jcm-empty"><Film/>{!loaded ? busy || '请重新载入工程' : videos.length ? '请选择视频素材' : '请先将视频导入素材库'}</div>}
          </div>
          <div className="jcm-transport">
            <button title="回到开头" disabled={locked || !duration} onClick={() => seek(0)}><SkipBack/></button>
            <button className="jcm-play" title={playing ? '暂停试听' : '播放混音 · 空格'} disabled={locked || !duration} onClick={play}>{playing ? <Pause/> : <Play/>}</button>
            <span>{clock(time)}</span>
            <input aria-label="视频进度" type="range" min="0" max={duration} step="any" value={time} disabled={locked || !duration} onChange={e => seek(+e.target.value)}/>
            <small>{clock(duration)}</small>
          </div>
        </section>
        <section className="jcm-inspector" aria-label="轨道参数">
          <div className="jcm-title"><SlidersHorizontal/><strong>{track ? '音轨 ' + pad(mix.tracks.indexOf(track) + 1) : '视频原声'}</strong>
            {track && <><button title="复制到新轨" disabled={locked || count >= maxTracks} onClick={() => {
              const copy = { ...track, id: trackId() }
              change({ ...mix, tracks: [...mix.tracks, copy] }); select(copy.id)
            }}><Copy/></button><button title="移除音轨，保留声音文件" disabled={locked} onClick={() => {
              change({ ...mix, tracks: mix.tracks.filter(t => t !== track) }); select('')
            }}><Trash2/></button></>}
          </div>
          <div className="jcm-fields" key={track?.id || 'original'}>
            {track && <input aria-label="音轨名称" className="jcm-label" value={track.label} maxLength={80} disabled={locked} placeholder="音轨名称"
              onChange={e => update(track, { label: e.target.value }, 'name')}/>}
            <div className="jcm-level">
              <button title={muted ? '取消静音' : '静音'} aria-pressed={muted} onClick={() => mute(track)} disabled={locked}>{muted ? <VolumeX/> : <Volume2/>}</button>
              <input type="range" aria-label="增益" min="-60" max="12" step="0.5" value={gain} disabled={locked} onChange={e => changeGain(+e.target.value)}/>
              <button title="还原为 0 dB" disabled={locked} onClick={() => changeGain(0)}>{muted ? '静音' : level(gain)}</button>
            </div>
            {track ? <>
              <div className="jcm-subtitle">时间位置 <small>秒</small></div>
              <div className="jcm-pair">
                <Seconds label="视频起点" value={track.offset} max={duration - 0.001} disabled={locked} set={v => update(track, { offset: v }, 'position')}/>
                <button className="jcm-outline" disabled={locked || time + 0.001 > duration} onClick={() => update(track, { offset: ms(time) })}>对齐播放头</button>
                <Seconds label="素材入点" value={track.start} max={track.end - 0.001} disabled={locked} set={v => update(track, { start: v }, 'start')}/>
                <Seconds label="素材出点" value={track.end} min={track.start + 0.001} max={audio?.duration ?? track.end} disabled={locked} set={v => update(track, { end: v }, 'end')}/>
                <Seconds label="淡入" value={track.fade_in} max={actual - track.fade_out} disabled={locked} set={v => update(track, { fade_in: v }, 'in')}/>
                <Seconds label="淡出" value={track.fade_out} max={actual - track.fade_in} disabled={locked} set={v => update(track, { fade_out: v }, 'out')}/>
              </div>
              <div className="jcm-note">{audio ? '实际播放 ' + clock(actual) : '声音文件不可用，请移除音轨'}
                {track.end - track.start > actual + 0.00001 && <em>已截至片尾</em>}
              </div>
              <button className="jcm-outline" disabled={locked || !audio} onClick={() => { pause(); seek(track.offset); play() }}><Headphones/>从此轨起点试听混音</button>
            </> : <div className="jcm-help">
              <strong>保留或替换原声</strong>
              <p>用滑杆调整原声。需要重新配音时，点击扬声器静音，再添加声音。</p>
              <p>选中下方音轨即可调整裁切、位置和淡入淡出。</p>
            </div>}
          </div>
        </section>
      </div>
      <section className="jcm-timeline" aria-label="混音时间轴">
        <div className="jcm-timeline-top"><AudioLines/><strong>时间轴</strong><span>{count} / {maxTracks} 轨</span>
          <small>拖动片段调整位置 · 拖动两端裁切</small>
          <div className="jcm-space"/>
          <span className="jcm-meter" title="试听混合电平参考值。亮红时建议降低增益。">混合电平<i/></span>
          <span className="jcm-divider"/>
          <button title="缩小时间轴" disabled={zoom <= 1} onClick={() => setZoom(zoom / 2)}><Minus/></button>
          <button title="适合窗口" onClick={() => setZoom(1)}>{zoom}×</button>
          <button title="放大时间轴" disabled={zoom >= 16} onClick={() => setZoom(zoom * 2)}><Plus/></button>
        </div>
        <div className="jcm-scroll" ref={scroller}>
          <div className="jcm-grid" style={{ width: 'calc(' + zoom * 100 + '% - ' + (zoom - 1) + ' * var(--rail))' }}
            onDrop={e => {
              const sound = byId.get(e.dataTransfer.getData('application/x-jingchang-sound'))
              if (!sound || locked) return
              e.preventDefault(); e.stopPropagation()
              const ruler = e.currentTarget.querySelector('.jcm-ruler')!.getBoundingClientRect()
              add([sound], clamp((e.clientX - ruler.left) / ruler.width, 0, 1) * duration)
            }}>
            <div className="jcm-row jcm-scale">
              <span className="jcm-rail">{clock(time)}</span>
              <div className="jcm-ruler" onPointerDown={e => {
                e.currentTarget.setPointerCapture(e.pointerId)
                const rect = e.currentTarget.getBoundingClientRect()
                seek((e.clientX - rect.left) / rect.width * duration)
              }} onPointerMove={e => {
                if (!e.currentTarget.hasPointerCapture(e.pointerId)) return
                const rect = e.currentTarget.getBoundingClientRect()
                seek((e.clientX - rect.left) / rect.width * duration)
              }}>
                {Array.from({ length: ticks + 1 }, (_, i) => <small key={i} style={{ left: i / ticks * 100 + '%' }}>{clock(i / ticks * duration).slice(0, -1)}</small>)}
                {playhead}
              </div>
            </div>
            {[undefined, ...mix.tracks].map((row, i) => {
              const length = row ? lengthOf(row, duration) : duration
              const off = row ? row.muted : mix.muted
              const label = row ? row.label : '视频原声'
              const id = row?.id ?? ''
              const selectedRow = track ? track === row : !row
              return <div key={id} className={'jcm-row' + (selectedRow ? ' is-selected' : '') + (off ? ' is-muted' : '')}>
                <div className="jcm-rail">
                  <button title={label} aria-pressed={selectedRow} onClick={() => select(id)}>
                    <small>{i ? pad(i) : 'V'}</small><span>{label}</span>
                  </button>
                  <button title={(off ? '取消静音 ' : '静音 ') + label} aria-pressed={off} disabled={locked} onClick={() => mute(row)}>{off ? <VolumeX/> : <Volume2/>}</button>
                </div>
                <div className="jcm-lane" onPointerDown={e => {
                  const rect = e.currentTarget.getBoundingClientRect()
                  select(id)
                  seek((e.clientX - rect.left) / rect.width * duration)
                }}>
                  {row ? <div className={'jcm-clip jcm-color-' + (i % 3)} tabIndex={0} role="button" aria-label={'编辑音轨 ' + label}
                    style={{ left: percent(row.offset), width: percent(length) }} onPointerDown={e => beginDrag(e, row)}
                    onPointerMove={moveDrag} onLostPointerCapture={() => { drag.current = null; history.current.group = '' }}
                    onKeyDown={e => { if (e.key === 'Enter') select(id) }}
                    title={label + ' · ' + clock(row.offset) + ' – ' + clock(row.offset + length)}>
                    {length > 0 && <svg viewBox="0 0 100 30" preserveAspectRatio="none" aria-hidden="true">
                      <polygon points={'0,30 ' + 100 * row.fade_in / length + ',2 ' + (100 - 100 * row.fade_out / length) + ',2 100,30'}/>
                    </svg>}
                    <i data-edge="left"/><b>{label}</b><small>{level(row.gain_db)}</small><i data-edge="right"/>
                  </div> : source && <img key={source.id} alt="" draggable={false} src={'/strip/' + encodeURIComponent(source.id)} onError={e => { e.currentTarget.style.visibility = 'hidden' }}/>}
                  {playhead}
                </div>
              </div>
            })}
            {!count && <div className="jcm-row jcm-add"><span className="jcm-rail">01</span>
              <button disabled={locked} onClick={() => library.current?.click()}><Plus/>导入声音，或从声音库拖到这里</button>
            </div>}
          </div>
        </div>
      </section>
      <div className="jcm-bottom">
        <label>成片名称<input maxLength={120} value={name} disabled={locked} onChange={e => setName(e.target.value)}/></label>
        <span className={error || issue ? 'jcm-error' : ''} role={error || issue ? 'alert' : 'status'} title={error || issue}>
          {error || issue || '渲染前会保存工程，原视频保持不变'}
        </span>
        <button className="jcm-primary" disabled={locked || !!issue || !name.trim()} onClick={() => void save(true)}><Clapperboard/>渲染新版本</button>
      </div>
      {dragging && <div className="jcm-drop"><Upload/>松开导入声音库</div>}
    </div>
  </div>
}

function Seconds({ label, value, min = 0, max, disabled, set }: {
  label: string; value: number; min?: number; max: number; disabled: boolean; set: (n: number) => void
}) {
  const [draft, setDraft] = useState<string | null>(null)
  return <label>{label}
    <input type="number" aria-label={label + '秒数'} step="0.001" min={min} max={max} disabled={disabled} value={draft ?? ms(value)}
      onChange={e => {
        const next = e.target.value
        setDraft(next)
        if (next && Number.isFinite(+next)) set(clamp(ms(+next), min, max))
      }}
      onBlur={() => setDraft(null)} onKeyDown={e => { if (e.key === 'Enter') e.currentTarget.blur() }}/>
  </label>
}
