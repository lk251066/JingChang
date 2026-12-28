import type { Prompt } from './types'

export const modes = ['文生视频', '图生视频', '首尾帧', '文生图'] as const
export const categories = ['角色', '场景', '道具', '造型', '运镜', '风格', '限制', '反向', '片段'] as const
export type Card = Prompt & { source: '示例' | '项目' | '导入' }
export type Shot = { positive: string; negative: string; values: Record<string, string> }
export type Setup = {
  mode: number
  shots: Shot[]
  picked: string[]
  snippetsOnly: boolean
  combine: boolean
}
export type Recipe = Shot & Omit<Setup, 'shots'> & { name: string }
export type Kit = { setup: Setup; recipes: Recipe[]; local: Card[] }
export type Exchange = Omit<Recipe, 'picked'> & {
  format: 'jingchang.prompt'
  version: 1
  elements: Omit<Prompt, 'id'>[]
}

export const examples: Card[] = [
  ['角色', '通勤者', '一位成年通勤者，黑色齐耳短发，穿浅灰风衣，右袖挽到手肘，左肩背深蓝布包。'],
  ['角色', '手艺人', '一位年长木工，银灰寸发，戴圆框眼镜，靛蓝围裙左胸缝着一块浅色补丁。'],
  ['场景', '雨后站台', '雨停后的露天站台，轨道在画面右侧，左侧是绿色长椅，地面映着天光。'],
  ['场景', '窗边工作台', '靠北窗的木质工作台，细长窗影斜落在桌面上，远处工具架保持轻微虚焦。'],
  ['场景', '产品影棚', '浅灰无缝背景，磨砂台面和弧形背板自然相接，主光固定在画面左上方。'],
  ['道具', '折叠伞', '一把收拢的墨绿色短柄折叠伞，银色尾帽，棕色腕带垂在握柄下。'],
  ['道具', '怀表', '一枚黄铜翻盖怀表，圆形白瓷表盘，表盖边缘有一道月牙形划痕。'],
  ['造型', '亚麻外套', '米白粗织亚麻外套，三枚深褐木扣，领口和袖口均有窄滚边。'],
  ['运镜', '横向跟拍', '摄影机与主体等速侧移，前景掠过时保持视线和运动方向稳定。'],
  ['运镜', '焦点转移', '机位固定，焦点从近处物件缓慢移至后方人物，景深自然过渡。'],
  ['风格', '自然光', '克制的低饱和色调，暗部保留纹理，高光柔和，细微胶片颗粒。'],
  ['风格', '手绘动画', '清晰的轮廓线配合平涂色块，阴影层次简洁，远景保留纸张笔触。'],
  ['限制', '连续动作', '前后镜头保持人物朝向、服装细节和左右手分工，动作从上一个落点继续。'],
  ['反向', '画面干扰', '随机字幕、浮动标志、边缘重影、光线闪烁'],
  ['反向', '形态漂移', '五官漂移、服饰突变、道具复制、材质跳变'],
].map(([category, title, text]) => ({ id: 'sample-' + category + '-' + title, category, title, text, source: '示例' }))

export function starter(mode: number): Shot {
  return [
    { positive: '{{景别}}。{{角色}}{{动作}}。动作起势时镜头轻推，停在动作完成后的视线方向。',
      negative: '突然切镜、运动方向反转、背景闪烁', values: { 景别: '平视中景', 动作: '向前走两步，停下回头' } },
    { positive: '沿用首帧的主体轮廓、空间和光线。{{动作}}，镜头{{运镜方式}}，末尾保持稳定。',
      negative: '构图跳变、主体变形、无关物体进入画面', values: { 动作: '视线移向画面右侧', 运镜方式: '缓慢靠近' } },
    { positive: '以首帧构图开始。{{过渡动作}}，动作和视差连续变化，最后对齐尾帧的姿态与机位。',
      negative: '生硬叠化、空间瞬移、尾帧抖动', values: { 过渡动作: '近景短暂遮住主体，镜头顺势移向另一侧' } },
    { positive: '{{景别}}，主体置于{{构图}}。保留清晰的主体轮廓，以前后景分出空间层次。',
      negative: '主体裁切、透视错位、过度锐化', values: { 景别: '中近景', 构图: '画面左侧三分线，右侧留白' } },
  ][mode] as Shot
}

export function starterKit(): Kit {
  return {
    setup: { mode: 0, shots: modes.map((_, i) => starter(i)),
      picked: [examples[0].id, examples[2].id, examples[5].id], snippetsOnly: false, combine: true },
    recipes: [], local: [],
  }
}

// Only an explicitly saved project element participates in other shots.
export function cardsFor(prompts: Prompt[], local: Card[]): Card[] {
  const saved = prompts.filter(p => categories.some(c => p.category === c))
    .map<Card>(p => ({ ...p, id: 'custom-' + p.id, source: '项目' }))
  return [...saved, ...local, ...examples]
}

const variable = /\{\{([^{}\r\n]{1,40})\}\}/gu
const validKey = (name: string) => /^[\p{L}\p{N}][\p{L}\p{N} _-]{0,39}$/u.test(name)
const valueOf = (values: Shot['values'], name: string) =>
  Object.hasOwn(values, name) ? values[name].trim() : ''

// Substitutions are literal, single pass and bounded. No expressions, nested tokens or HTML.
export function compile(setup: Setup, cards: Card[]) {
  const { positive, negative, values } = setup.shots[setup.mode]
  const byId = new Map(cards.map(c => [c.id, c]))
  const picked = setup.picked.map(id => byId.get(id)).filter((card): card is Card => !!card)
  const missingIds = setup.picked.filter(id => !byId.has(id))
  const variables = new Set<string>()
  const missing = new Set<string>()
  const errors: string[] = []
  if (missingIds.length) errors.push(missingIds.length + ' 项设定已移除或改分类，请重新选择')
  const ordered = categories.flatMap(cat => picked.filter(p => p.category === cat))
  const aliases = new Map<string, string>()
  for (const category of ['角色', '场景', '道具']) {
    const names = ordered.filter(p => p.category === category).map(p => p.title)
    if (names.length) aliases.set(category, names.join('、'))
  }
  const lines = (list: Card[]) => list.map(p => '【' + p.category + ' · ' + p.title + '】' + p.text.trim())
  const before = lines(ordered.filter(c => ['角色', '场景', '道具', '造型'].includes(c.category)))
  const after = lines(ordered.filter(c => !['角色', '场景', '道具', '造型', '反向'].includes(c.category)))
  const pos = [...before, setup.snippetsOnly ? '' : positive.trim(), ...after].filter(Boolean).join('\n\n')
  const neg = [setup.snippetsOnly ? '' : negative.trim(), ...ordered.filter(p => p.category === '反向')
    .map(p => p.text.trim())].filter(Boolean).join('、')

  let invalid = false, length = pos.length + neg.length
  function substitute(text: string) {
    const output = text.replace(variable, (token, raw: string) => {
      const key = raw.trim()
      if (!validKey(key)) { invalid = true; return '' }
      if (!aliases.has(key)) variables.add(key)
      const value = aliases.get(key) ?? valueOf(values, key)
      if (!value) missing.add(key)
      length += value.length - token.length
      return length <= 200000 ? value : ''
    })
    if (/\{\{|\}\}/.test(output)) invalid = true
    return output
  }
  const rendered = substitute(pos), excluded = substitute(neg)
  if (invalid) errors.push('请使用 {{变量名}}，名称以文字或数字开头，变量值不嵌套')
  if (variables.size > 40) errors.push('单个镜头最多使用 40 个变量')
  if (missing.size) errors.push('请填写' + [...missing].slice(0, 4).join('、') + (missing.size > 4 ? '等变量' : ''))
  if (!pos) errors.push('请填写正向提示或选用设定')
  const combined = rendered + (setup.combine && excluded ? '\n\n避免' + excluded : '')
  if (length > 200000 || Array.from(combined).length > 100000) errors.push('组合过长，请精简后再插入')
  return { picked, missingIds, variables: [...variables], missing, errors, rendered, excluded, combined }
}

export function uniqueName(name: string, recipes: Recipe[]) {
  const names = new Set(recipes.map(r => r.name))
  const base = name.trim().slice(0, 64) || '镜头模板'
  if (!names.has(base)) return base
  let i = 2
  while (names.has(base + ' (' + i + ')')) i++
  return base + ' (' + i + ')'
}

export function snapshot(setup: Setup, name: string, vars: string[]): Recipe {
  const shot = setup.shots[setup.mode]
  return { mode: setup.mode, picked: [...setup.picked], snippetsOnly: setup.snippetsOnly,
    combine: setup.combine, name, positive: shot.positive, negative: shot.negative,
    values: Object.fromEntries(vars.map(k => [k, valueOf(shot.values, k)])) }
}

export function loadRecipe(setup: Setup, recipe: Recipe): Setup {
  const { mode, picked, snippetsOnly, combine, positive, negative, values } = recipe
  return { mode, picked, snippetsOnly, combine,
    shots: setup.shots.map((s, i) => i === mode ? { positive, negative, values } : s) }
}

export const exchangeLimit = 1024 * 1024

export function serialize(recipe: Recipe, cards: Card[]) {
  const { picked, ...shot } = recipe
  const elements = picked.map(id => {
    const p = cards.find(c => c.id === id)
    if (!p) throw new Error('存在失效设定，请先重新选择')
    return { title: p.title, category: p.category, text: p.text }
  })
  // A snippets-only export must not leak the hidden shot prompt or any unrelated fields.
  const data: Exchange = { ...shot, format: 'jingchang.prompt', version: 1,
    positive: shot.snippetsOnly ? '' : shot.positive, negative: shot.snippetsOnly ? '' : shot.negative, elements }
  const json = JSON.stringify(data, null, 2)
  if (new Blob([json]).size > exchangeLimit) throw new Error('模板文件超过 1 MB，请减少设定内容')
  parseTemplate(json)
  return json
}

export function parseTemplate(json: string): Exchange {
  const fail = () => new Error('模板格式不正确，请使用镜场导出的 JSON 模板')
  let data
  try { data = JSON.parse(json.replace(/^\uFEFF/, '')) } catch { throw fail() }
  if (!data || data.format !== 'jingchang.prompt' || data.version !== 1 ||
    !Number.isInteger(data.mode) || !modes[data.mode] ||
    typeof data.combine !== 'boolean' || typeof data.snippetsOnly !== 'boolean' ||
    !data.values || typeof data.values !== 'object' || Array.isArray(data.values) ||
    !Array.isArray(data.elements) || data.elements.length > 100) throw fail()
  const str = (v: unknown, max: number, required = false): string => {
    if (typeof v !== 'string' || Array.from(v).length > max || (required && !v.trim())) throw fail()
    return v
  }
  const values = Object.entries(data.values)
  if (values.length > 40) throw fail()
  const elements: Exchange['elements'] = data.elements.map((c: Prompt) => {
    if (!c || !categories.some(group => group === c.category)) throw fail()
    return { category: c.category, title: str(c.title, 180, true), text: str(c.text, 100000, true) }
  })
  return { format: 'jingchang.prompt', version: 1, name: str(data.name, 80, true),
    mode: data.mode, positive: str(data.positive, 100000), negative: str(data.negative, 100000),
    snippetsOnly: data.snippetsOnly, combine: data.combine, elements,
    values: Object.fromEntries(values.map(([name, value]) => {
      if (!validKey(name)) throw fail()
      return [name, str(value, 2000)]
    })) }
}
