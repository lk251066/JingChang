/** Deterministic, local screenplay breakdown. Nothing here reads files or stores the draft. */
export type ScriptShot = {
  scene: string
  title: string
  text: string
  dialogue: string
  seconds: number
}

const episode = /^第\s*[0-9零〇一二三四五六七八九十百千两]+\s*集/
const sceneHeading = /^(?:第\s*[0-9零〇一二三四五六七八九十百千两]+\s*[场幕]|(?:场次|场景|场|SCENE)\s*(?:[0-9零〇一二三四五六七八九十百]+|[:：])|\d{1,3}[-－.]\d{1,3}(?=[\s.、:：]|$)|(?:内景|外景)(?=[\s.、:：])|(?:INT\.?\/EXT|INT|EXT|EST|I\/E)(?:\.|\s))/i
const shotHeading = /^(?:(?:分镜|镜头|镜号|SHOT)\s*(?:(?:[A-Z]?\d+(?:[.-]\d+)?[A-Z]?|[零〇一二三四五六七八九十百千两]+)|(?=[:：]))|第\s*[0-9零〇一二三四五六七八九十百千两]+\s*镜(?:头)?|镜\s*[0-9一二三四五六七八九十]+)[】\]]?\s*[.:：、|｜-]?\s*/i
const dialogueLine = /^(?:[\p{L}\p{N}·_. -]{1,24}(?:[（(][^()（）]{1,24}[）)])?|对白|台词|旁白|画外音)\s*[:：]/u
const sceneInfo = /^(?:人物|角色|道具|地点|时间|出场人物|场景说明)\s*[:：]/
const actionLine = /^(?:画面|动作|镜头|音效|音乐|环境音|字幕|人物|角色|道具|运镜|景别|地点|时间|提示词|时长|音频|转场|场景说明|ACTION|SFX|MUSIC)\s*[:：]/i
const speaker = /^(?:@[^\s:：]{1,30}|[A-Z][A-Z0-9 ._-]{0,30})(?:\s*\([^)]{1,30}\))?$/
const range = /((?:\d{1,4}:){0,2}\d{1,5}(?:[.,]\d{1,3})?)\s*(秒|s)?\s*(?:-->|[-–—~～至到])\s*((?:\d{1,4}:){0,2}\d{1,5}(?:[.,]\d{1,3})?)\s*(秒|s)?/i
const duration = /(?:[（(【[]\s*(?:时长\s*[:：]?\s*)?|(?:计划)?时长\s*[:：]?\s*|^)(\d{1,5}(?:\.\d{1,3})?)\s*(?:秒|s)(?:\s*[）)】\]]|(?=\s|$))/i
const trailing = /(?:\s|[|｜,，])(\d{1,5}(?:\.\d{1,3})?)\s*(?:秒|s)\s*$/i

function clock(raw: string) {
  const fields = raw.replace(',', '.').split(':').map(Number)
  if (fields.slice(1).some(t => t >= 60)) return NaN
  return fields.reduce((t, part) => t * 60 + part, 0)
}

function timing(source: string, heading: boolean) {
  const span = range.exec(source)
  const stamp = /^(?:(?:时间段?|时码|时间码|时长)\s*[:：]\s*)?[【[（(\s]*$/
  const timed = span && (span[1].includes(':') || span[3].includes(':') || span[2] || span[4]) &&
    (heading || stamp.test(source.slice(0, span.index)))
  const match = timed ? span : duration.exec(source) || (heading ? trailing.exec(source) : null)
  if (!match) return { rest: source, start: false }
  const seconds = timed && span ? clock(span[3]) - clock(span[1]) : Number(match[1])
  if (!Number.isFinite(seconds) || seconds <= 0) return { rest: source, start: false, invalid: true }
  const before = source.slice(0, match.index)
  const prefix = stamp.test(before) ? '' : before.replace(/[（(【[\s]+$/, '')
  const suffix = source.slice(match.index + match[0].length).replace(/^[）)】\]\s:：|｜]+/, '')
  return {
    rest: [prefix, suffix].filter(Boolean).join(' ').trim(),
    seconds: Math.max(1, Math.round(seconds)),
    rounded: !Number.isInteger(seconds),
    start: !!timed && !prefix,
  }
}

function cleanHeading(raw: string) {
  return raw.replace(/^#{1,6}\s+/, '').replace(/^\*\*(.*)\*\*$/, '$1')
    .replace(/^[【[]([^】\]]+)[】\]]\s*/, '$1 ').trim()
}

export function parseScript(source: string, fallback = 5) {
  const shots: ScriptShot[] = []
  const warnings: string[] = []
  const defaults = new Set<number>()
  const lines = source.replace(/^\uFEFF/, '').split(/\r\n?|\n/)
  let episodeName = '', scene = '', title = '', seconds: number | undefined
  let sceneStart = 0, sceneSeconds: number | undefined
  let explicit = false, scenePending = false, inDialogue = false
  let actions: string[] = [], dialogue: string[] = []
  const hasBody = () => actions.length > 0 || dialogue.length > 0
  function finish(endScene = false) {
    if (!title && !hasBody() && !seconds && !(endScene && scenePending)) return
    const clue = actions[0] || dialogue[0] || scene || '未命名镜头'
    const short = Array.from(clue.replace(/^[△▲◆•]\s*/, '').split(/[。！？\n]/)[0])
    shots.push({
      scene: [episodeName, scene].filter(Boolean).join(' · '),
      title: title || short.slice(0, 18).join('') || '未命名镜头',
      seconds: seconds ?? fallback,
      text: actions.join('\n') || title,
      dialogue: dialogue.join('\n'),
    })
    if (!seconds) defaults.add(shots.length - 1)
    title = ''
    seconds = undefined
    scenePending = inDialogue = false
    actions = []
    dialogue = []
  }
  function closeScene() {
    finish(true)
    if (sceneSeconds && shots.length === sceneStart + 1 && defaults.has(sceneStart)) {
      shots[sceneStart].seconds = sceneSeconds
      defaults.delete(sceneStart)
    } else if (sceneSeconds && shots.slice(sceneStart).reduce((n, shot) => n + shot.seconds, 0) !== sceneSeconds) {
      warnings.push(scene + ' 标注 ' + sceneSeconds + ' 秒，请核对各镜时长')
    }
    sceneSeconds = undefined
    sceneStart = shots.length
  }
  function timingWarnings(line: number, cue: ReturnType<typeof timing>) {
    if (cue.invalid) warnings.push('第 ' + line + ' 行的时长无效，原文已保留')
    if (cue.rounded) warnings.push('第 ' + line + ' 行的时长已折算为整秒')
  }

  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i].trim()
    const next = lines[i + 1]?.trim()
    if (!raw) {
      inDialogue = false
      if (!explicit && hasBody()) finish()
      continue
    }
    // Subtitle sequence numbers do not belong to the preceding shot.
    if (/^\d+$/.test(raw) && next?.includes('-->') && range.test(next)) continue
    const head = cleanHeading(raw)
    const shot = shotHeading.exec(head)
    const timedLine = /^(?:(?:时间段?|时码|时间码|时长)\s*[:：]\s*)?[【[（(]?\s*\d/.test(raw) && range.test(raw) &&
      /[:：]|(?:\d\s*(?:秒|s))/i.test(range.exec(raw)![0])
    if (!timedLine && (episode.test(head) || sceneHeading.test(head))) {
      closeScene()
      explicit = false
      if (episode.test(head)) {
        episodeName = head
        scene = ''
      } else {
        const sceneTiming = timing(head, true)
        timingWarnings(i + 1, sceneTiming)
        scene = sceneTiming.rest
        sceneSeconds = sceneTiming.seconds
        scenePending = true
      }
      continue
    }
    if (!timedLine && scenePending && !title && !hasBody() && sceneInfo.test(raw)) {
      scene += ' · ' + raw
      continue
    }
    // Spoken numbers such as “等 5 秒” are dialogue, not production timing.
    const isLine = dialogueLine.test(raw) && !actionLine.test(raw) && !timedLine
    const part = shot ? head.slice(shot[0].length) : raw
    const cue = isLine && !shot ? { rest: part, start: false } : timing(part, !!shot)
    timingWarnings(i + 1, cue)
    if (shot || (cue.start && (hasBody() || seconds))) {
      finish()
      explicit = !!shot
    }
    if (cue.seconds) {
      if (seconds && !shot && !cue.start && hasBody()) finish()
      seconds = cue.seconds
    }
    if (shot) {
      title = cue.rest
      inDialogue = false
      continue
    }
    if (!cue.rest) continue
    const text = cue.rest
    if (next && speaker.test(text) && !actionLine.test(text)) {
      dialogue.push(text)
      inDialogue = true
    } else if (!cue.invalid && (inDialogue || dialogueLine.test(text)) && !actionLine.test(text)) {
      dialogue.push(text)
    } else {
      inDialogue = false
      actions.push(text.replace(/^(?:画面|提示词)\s*[:：]\s*/, '') || text)
    }
  }
  closeScene()
  return { shots, defaultCount: defaults.size, warnings }
}
