import type { Asset } from './types'
import type { ScriptShot } from './boardScript'

export const categories = { character: '角色', location: '场景', prop: '道具' } as const
export type Category = keyof typeof categories
export const kinds = Object.keys(categories) as Category[]
export type Reference = { kind: Category; assetId: string }
export type Card = {
  id: string
  kind: 'shot' | 'note'
  position: { x: number; y: number }
  title: string
  text: string
  seconds: number
  first?: string
  last?: string
  scene?: string
  dialogue?: string
  references?: Reference[]
}
export type Graph = { cards: Card[]; links: { id: string; source: string; target: string }[] }
export const isShot = (c: Card) => c.kind === 'shot'
export const makeLink = (source: string, target: string) => ({ id: source + '>' + target, source, target })

export const usesReference = (c: Card, kind: Category, assetId: string) =>
  !!c.references?.some(r => r.kind === kind && r.assetId === assetId)

// A batch is one immutable board edit. Images used in a different role or frame stay intact.
export function editReferences(graph: Graph, scope: ReadonlySet<string>, kind: Category, assetId: string,
  action: 'bind' | 'remove' | 'replace', replacement?: string): Graph {
  if (!assetId || !scope.size || (action === 'replace' && (!replacement || replacement === assetId))) return graph
  let changed = false
  const cards = graph.cards.map(c => {
    if (!isShot(c) || !scope.has(c.id)) return c
    const refs = c.references || []
    if (action === 'bind') {
      if (usesReference(c, kind, assetId)) return c
      changed = true
      return { ...c, references: [...refs, { kind, assetId }] }
    }
    if (!usesReference(c, kind, assetId)) return c
    let insert = action === 'replace' && replacement && !usesReference(c, kind, replacement)
    const references: Reference[] = []
    for (const ref of refs) {
      if (ref.kind !== kind || ref.assetId !== assetId) references.push(ref)
      else if (insert && replacement) {
        references.push({ kind, assetId: replacement })
        insert = false
      }
    }
    changed = true
    return { ...c, references }
  })
  return changed ? { ...graph, cards } : graph
}

// Keep the original pitch so opening a board never moves a hand-positioned card.
export const STEP_X = 350, STEP_Y = 296
export function slot(i: number) {
  const row = Math.floor(i / 3)
  return { x: (row % 2 ? 2 - i % 3 : i % 3) * STEP_X, y: row * STEP_Y }
}

export function appendScript(graph: Graph, script: ScriptShot[], id: () => string): Graph {
  if (!script.length) return graph
  const x = graph.cards.reduce((min, c) => Math.min(min, c.position.x), graph.cards[0]?.position.x ?? 0)
  const y = graph.cards.length ? graph.cards.reduce((max, c) => Math.max(max, c.position.y), -Infinity) + STEP_Y : 0
  const added = script.map((row, i): Card => {
    const point = slot(i)
    return { ...row, id: id(), kind: 'shot', position: { x: x + point.x, y: y + point.y } }
  })
  const links = added.slice(1).map((c, i) => makeLink(added[i].id, c.id))
  return { ...graph, cards: [...graph.cards, ...added], links: [...graph.links, ...links] }
}

// Shot numbering is a production order. The creative continuity graph can branch.
export function swapShots(graph: Graph, a: string, b: string): Graph {
  const cards = graph.cards.slice()
  const left = cards.findIndex(c => c.id === a && isShot(c))
  const right = cards.findIndex(c => c.id === b && isShot(c))
  if (left < 0 || right < 0 || left === right) return graph
  cards[left] = graph.cards[right]
  cards[right] = graph.cards[left]
  return { ...graph, cards }
}

export function shotText(c: Card) {
  const scene = c.scene?.trim(), dialogue = c.dialogue?.trim()
  if (!scene && !dialogue) return c.text
  return [scene && '场次  ' + scene, c.text.trim(), dialogue && '对白\n' + dialogue]
    .filter(Boolean).join('\n')
}

export function timecode(seconds: number) {
  const minutes = Math.floor(seconds / 60)
  return String(minutes).padStart(2, '0') + ':' + String(seconds % 60).padStart(2, '0')
}

export function shotPlan(graph: Graph, images: Map<string, Asset>) {
  const outgoing = new Map<string, string[]>()
  for (const link of graph.links) {
    if (!outgoing.has(link.source)) outgoing.set(link.source, [])
    outgoing.get(link.source)!.push(link.target)
  }
  const asset = (id: string) => ({ assetId: id, name: images.get(id)?.name ?? '素材已移除' })
  const shots = graph.cards.filter(isShot)
  const numbers = new Map(shots.map((shot, i) => [shot.id, i + 1]))
  let cursor = 0
  return shots.map((c, i) => {
    const start = cursor
    cursor += c.seconds
    return {
      id: c.id, order: i + 1, scene: c.scene || '', title: c.title, start, end: cursor, seconds: c.seconds,
      text: c.text, dialogue: c.dialogue || '', first: c.first ? asset(c.first) : null, last: c.last ? asset(c.last) : null,
      references: (c.references || []).map(ref => ({ kind: ref.kind, ...asset(ref.assetId) })),
      linksTo: (outgoing.get(c.id) || []).map(id => numbers.get(id)).filter(n => n !== undefined),
    }
  })
}

// Quote all fields and disarm formula prefixes even after Unicode spaces,
// control characters, a BOM or zero-width formatting marks.
function field(value: string | number) {
  let s = String(value).replace(/\0/g, '\uFFFD')
  if (/^[\s\p{Cf}\p{Cc}]*[=+\-@＝＋－＠]/u.test(s) || /^[\s\p{Cf}]*[\t\r\n]/u.test(s)) s = "'" + s
  return '"' + s.replace(/"/g, '""') + '"'
}

export function shotCsv(plan: ReturnType<typeof shotPlan>) {
  const header = ['镜号', '场次', '镜头名称', '开始秒', '结束秒', '计划秒数', '画面与运镜', '对白',
    '首帧', '首帧 ID', '尾帧', '尾帧 ID', ...kinds.flatMap(k => [categories[k] + '参考', categories[k] + '参考 ID']),
    '连接到镜号', '镜头 ID']
  const rows = plan.map(c => [c.order, c.scene, c.title, c.start, c.end, c.seconds, c.text, c.dialogue,
    c.first?.name || '', c.first?.assetId || '', c.last?.name || '', c.last?.assetId || '',
    ...kinds.flatMap(k => {
      const refs = c.references.filter(ref => ref.kind === k)
      return [refs.map(r => r.name).join('、'), refs.map(r => r.assetId).join('、')]
    }), c.linksTo.join('、'), c.id])
  return '\uFEFF' + [header, ...rows].map(row => row.map(field).join(',')).join('\r\n') + '\r\n'
}
