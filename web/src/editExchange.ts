import type { Asset } from './types'

export type ReviewNote = {
  id: string
  time: number
  text: string
  shot?: string
  asset?: string
  status?: 'open' | 'resolved'
}

export type CutSegment = { asset: string; start: number; end: number }
type Rate = { base: number; ntsc: boolean; fps: number }
type Source = { asset: Asset; reel: string; rate: Rate; frames: number }
type Event = { source: Source; start: number; end: number; from: number; to: number }
type Timeline = { events: Event[]; rate: Rate; duration: number; width: number; height: number }

const pad = (n: number) => String(n).padStart(2, '0')
const line = (value: string) => value.replace(/[\x00-\x1f\x7f\u2028\u2029]/g, ' ').trim()
const basename = (name: string) => line(name.split(/[\\/]/).pop() || 'media') || 'media'
const labelStatus = (n: ReviewNote) => n.status === 'resolved' ? '已解决' : '待处理'
const labelTarget = (n: ReviewNote, sources: Asset[]) => {
  const index = sources.findIndex(v => v.id === n.asset)
  return index >= 0 ? (index === 0 ? 'A' : 'B') : sources.length === 2 ? 'A+B' : 'A'
}

function csv(rows: (string | number)[][]) {
  function cell(value: string | number) {
    const text = String(value).replaceAll('\0', '')
    // Quoting alone does not prevent a spreadsheet from evaluating a formula.
    const guard = /^[\s\uFEFF]*[=+\-@＝＋－＠]|^[\t\r\n]/.test(text) ? "'" : ''
    return '"' + guard + text.replaceAll('"', '""') + '"'
  }
  return '\uFEFF' + rows.map(row => row.map(cell).join(',')).join('\r\n') + '\r\n'
}

function tc(frame: number, base: number) {
  const seconds = Math.floor(frame / base)
  return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60, frame % base].map(pad).join(':')
}

export function reviewCsv(notes: ReviewNote[], sources: Asset[]) {
  const rows = [...notes].sort((a, b) => a.time - b.time).map(n => {
    const frames = sources.map(source => {
      const available = source.fps > 0 && n.time < source.duration
      const index = Math.floor(n.time * source.fps + 0.0001)
      return [basename(source.name), source.id, source.fps, available ? index : '',
        available ? tc(index, Math.max(1, Math.round(source.fps))) : '']
    })
    return [n.id, n.time, labelStatus(n), n.shot || '', labelTarget(n, sources), n.text, ...frames.flat()]
  })
  return csv([['标记 ID', '时间（秒）', '状态', '镜头', '对象', '批注', ...sources.flatMap((_, i) => {
    const track = i === 0 ? 'A' : 'B'
    return [track + ' 素材', track + ' ID', track + ' 帧率', track + ' 帧号（从 0 开始）', track + ' 时间码（NDF）']
  })], ...rows])
}

function subtitleTime(ms: number) {
  const seconds = Math.floor(ms / 1000)
  return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60].map(pad).join(':')
    + ',' + String(ms % 1000).padStart(3, '0')
}

export function reviewSrt(notes: ReviewNote[], sources: Asset[]) {
  const end = Math.round(Math.max(...sources.map(v => v.duration)) * 1000)
  const cues = new Map<number, string[]>()
  for (const note of [...notes].sort((a, b) => a.time - b.time)) {
    const start = Math.round(note.time * 1000)
    if (!Number.isFinite(start) || start < 0 || start >= end) throw Error('有标记超出片源时长，请检查时间或导出 CSV。')
    const tag = [labelTarget(note, sources), line(note.shot || ''), labelStatus(note)].filter(Boolean).join(' · ')
    const text = note.text.trim().replace(/\r\n?/g, '\n').replace(/\n\s*\n/g, '\n').replaceAll('\0', '')
    const cue = ('[' + tag + ']' + (text ? ' ' + text : '')).replaceAll('<', '＜').replaceAll('>', '＞')
    const entries = cues.get(start) ?? []
    entries.push(cue)
    cues.set(start, entries)
  }
  const times = [...cues.keys()]
  return times.map((start, i) => {
    const stop = Math.min(start + 3000, times[i + 1] ?? end, end)
    return [i + 1, subtitleTime(start) + ' --> ' + subtitleTime(stop), ...cues.get(start)!, ''].join('\n')
  }).join('\n') + '\n'
}

// FCP 7 represents NTSC rates as an integer timebase and an exact 1000/1001 flag.
function rateOf(value: number): Rate {
  const base = Math.round(value)
  const ntsc = base * 1000 / 1001
  if ([24, 30, 60, 120].includes(base) && (Math.abs(value - ntsc) < 1e-6 || value === +ntsc.toFixed(3) || value === +ntsc.toFixed(2))) {
    return { base, ntsc: true, fps: ntsc }
  }
  if (base >= 1 && base <= 240 && value === base) return { base, ntsc: false, fps: value }
  throw Error('片源帧率缺失或无法用固定时间基表示。请核对帧率，或使用素材清单。')
}

export function makeTimeline(clips: CutSegment[], assets: Map<string, Asset>): Timeline {
  if (!clips.length || clips.length > 32) throw Error('序列需要 1 至 32 个片段。')
  const sources = new Map<string, Source>()
  const items = clips.map((clip, i) => {
    const asset = assets.get(clip.asset)
    if (!asset || asset.kind !== 'video' || !Number.isFinite(asset.duration) || asset.duration <= 0 ||
        !Number.isFinite(clip.start) || !Number.isFinite(clip.end) || clip.start < 0 ||
        clip.start >= clip.end || clip.start >= asset.duration || clip.end > asset.duration + 0.000001) {
      throw Error(`第 ${i + 1} 段的素材或入出点无效。`)
    }
    let source = sources.get(asset.id)
    if (!source) {
      const rate = rateOf(asset.fps)
      const frames = Math.max(1, Math.round(asset.duration * rate.fps))
      source = { asset, rate, frames, reel: 'JC' + String(sources.size + 1).padStart(6, '0') }
      sources.set(asset.id, source)
    }
    return { source, clip }
  })
  const first = items[0].source.asset
  const rate = items.map(item => item.source.rate).reduce((a, b) => a.fps >= b.fps ? a : b)
  let elapsed = 0, duration = 0
  const events = items.map(({ source, clip }) => {
    const native = source.rate.fps
    const from = Math.min(source.frames - 1, Math.floor(clip.start * native + 1e-6))
    const start = duration
    elapsed += clip.end - clip.start
    // Round cumulative edit points rather than rounding each duration independently.
    const length = Math.max(1, Math.round(elapsed * rate.fps) - start)
    const to = Math.min(source.frames, from + Math.max(1, Math.round(length * native / rate.fps)))
    duration += source.rate.fps === rate.fps ? to - from : length
    return { source, start, end: duration, from, to }
  })
  return { events, rate, duration, width: Math.ceil(first.width / 2) * 2, height: Math.ceil(first.height / 2) * 2 }
}

export function edlIssue(timeline: Timeline) {
  const { events, rate, duration } = timeline
  if (events.some(e => e.source.rate.fps !== rate.fps)) return '混合帧率请用 FCP 7 XML。'
  if (![24, 25, 30].includes(rate.base)) return '高帧率或特殊时间基请用 FCP 7 XML。'
  if (Math.max(duration, ...events.map(e => e.to)) >= 86400 * rate.base) return '时间码达到 24 小时，请使用 XML。'
  return ''
}

export function cmxEdl(title: string, timeline: Timeline) {
  const issue = edlIssue(timeline)
  if (issue) throw Error(issue)
  const lines = ['TITLE: ' + line(title), 'FCM: NON-DROP FRAME', '']
  timeline.events.forEach(({ source, from, to, start, end }, i) => {
    const codes = [from, to, start, end].map(frame => tc(frame, timeline.rate.base)).join(' ')
    lines.push(String(i + 1).padStart(3, '0') + '  ' + source.reel + ' V     C        ' + codes,
      '* FROM CLIP NAME: ' + basename(source.asset.name), '* SOURCE ID: ' + line(source.asset.id), '')
  })
  return lines.join('\r\n')
}

function xml(value: string) {
  return line(value).replace(/[\uFFFE\uFFFF]/g, '').replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;')
}
function xmlRate(rate: Rate) {
  return `<rate><timebase>${rate.base}</timebase><ntsc>${rate.ntsc ? 'TRUE' : 'FALSE'}</ntsc></rate>`
}
function characteristics(rate: Rate, width: number, height: number) {
  return `<samplecharacteristics>${xmlRate(rate)}<width>${width}</width><height>${height}</height><pixelaspectratio>square</pixelaspectratio></samplecharacteristics>`
}

export function fcpXml(title: string, timeline: Timeline) {
  const { rate, duration, width, height } = timeline
  const seen = new Set<string>()
  const track = timeline.events.map(({ source, from, to, start, end }, i) => {
    const native = xmlRate(source.rate)
    const name = xml(basename(source.asset.name))
    const file = seen.has(source.reel) ? `<file id="${source.reel}"/>` :
      `<file id="${source.reel}">
          <name>${name}</name>${native}<duration>${source.frames}</duration>
          <timecode>${native}<string>00:00:00:00</string><frame>0</frame><displayformat>NDF</displayformat><reel><name>${source.reel}</name></reel></timecode>
          <media><video>${characteristics(source.rate, source.asset.width, source.asset.height)}</video></media>
        </file>`
    seen.add(source.reel)
    return `      <clipitem id="clip-${i + 1}">
        <name>${name}</name><duration>${source.frames}</duration>${native}
        <start>${start}</start><end>${end}</end><in>${from}</in><out>${to}</out>
        ${file}
        <sourcetrack><mediatype>video</mediatype><trackindex>1</trackindex></sourcetrack>
        <comments><mastercomment1>${xml(source.asset.id)}</mastercomment1></comments>
      </clipitem>`
  }).join('\n')
  return `<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE xmeml>
<xmeml version="5">
  <sequence id="sequence-1">
    <name>${xml(title)}</name><duration>${duration}</duration>${xmlRate(rate)}
    <timecode>${xmlRate(rate)}<string>00:00:00:00</string><frame>0</frame><displayformat>NDF</displayformat></timecode>
    <media><video><format>${characteristics(rate, width, height)}</format><track>
${track}
    </track></video></media>
  </sequence>
</xmeml>
`
}

export function mediaCsv(clips: CutSegment[], assets: Map<string, Asset>, timeline?: Timeline) {
  const ids = [...new Set(clips.map(c => c.asset))]
  return csv([['顺序', '卷号', '素材 ID', '素材名称', '宽', '高', '原始帧率', '入点秒', '出点秒', '原片入帧', '原片出帧', '序列帧率', '序列入帧', '序列出帧'],
    ...clips.map((clip, i) => {
      const asset = assets.get(clip.asset)!
      const event = timeline?.events[i]
      return [i + 1, 'JC' + String(ids.indexOf(clip.asset) + 1).padStart(6, '0'), clip.asset,
        basename(asset.name), asset.width, asset.height, asset.fps, clip.start, clip.end,
        event?.from ?? '', event?.to ?? '', timeline?.rate.fps ?? '', event?.start ?? '', event?.end ?? '']
    })])
}

export function downloadText(name: string, extension: 'xml' | 'edl' | 'csv' | 'srt', content: string) {
  const type = { xml: 'application/xml', edl: 'text/plain', csv: 'text/csv', srt: 'application/x-subrip' }[extension]
  const link = document.createElement('a')
  const url = URL.createObjectURL(new Blob([content], { type: type + ';charset=utf-8' }))
  link.href = url
  link.download = basename(name).replace(/[<>:"|?*]/g, '_').slice(0, 120) + '.' + extension
  try {
    document.body.appendChild(link)
    link.click()
  } finally {
    link.remove()
    window.setTimeout(() => URL.revokeObjectURL(url), 10000)
  }
}
