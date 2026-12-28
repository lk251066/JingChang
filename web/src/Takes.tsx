import { useEffect, useMemo, useRef, useState } from 'react'
import {
  ArrowDown, ArrowUp, Check, CircleAlert, Copy, History, Layers3,
  Link2, ListChecks, LoaderCircle, Plus, Radio, RefreshCw, ScanEye, Scissors, Trash2, X,
} from 'lucide-react'
import type { Asset } from './types'
import { api, flushDocuments } from './sync'
import { stamp } from './model'
import Vision, {
  AssetLibrary, EngineChoice, Metrics, Screen, SourceButton, Tray, engineName, number,
  type Catalog, type Engine, type Seed, type Shared, type VisionReport,
} from './Vision'
import './takes.css'

type Props = {
  path: string; assets: Asset[]; version: number; toast: (s: string) => void
  view: (asset: string, time?: number) => void; cut: () => void
}
type Page = 'vision' | 'selection'
type Intent = 'auto' | 'motion' | 'still'
type Group = {
  shot: string; title: string; intent: Intent; seconds: string; reference: string; assets: string[]
}
type Batch = {
  id: string; created: number; model: string; status: string; kind: string
  items: { shot: string; title: string; results: string[] }[]
}
type Candidate = {
  asset: string; score: number; duration: number; metrics: Record<string, number | null>
  reasons: string[]; warnings: string[]
}
type Evaluation = {
  shot: string; title: string; intent: Intent; seconds: number | null; kind: Asset['kind']
  reference: string; recommended: string; confidence: 'low' | 'medium' | 'high'; gap: number | null; engine: Engine
  candidates: Candidate[]
}
type Receipt = { rev: number; added: number; choices: Record<string, string> }
type Plan = {
  id: string; created: number; actor: string; cut_rev: number; rev: number; batches: string[]
  groups: Evaluation[]; choices: Record<string, string>; applied: Receipt | null
}
type Draft = { groups: Group[]; batches: string[]; engine: Engine }
type Task = (label: string, action: () => Promise<void>) => void
type Sequence = { rev: number; value: { asset: string; start: number; end: number }[] | null }
const intent = { auto: '自动判断', motion: '偏好运动', still: '偏好稳定' }
const confidence = { low: '低', medium: '中', high: '高' }
const no = (n: number) => String(n + 1).padStart(2, '0')
const duration = (n: number) => +n.toFixed(3) + ' 秒'
const emptyGroup = (index = 0): Group => ({
  shot: crypto.randomUUID(), title: '镜头 ' + no(index), intent: 'auto', seconds: '', reference: '', assets: [],
})
const chosen = (plan: Plan, group: Evaluation) => plan.applied?.choices[group.shot] || plan.choices[group.shot] || group.recommended
const title = (g: { title: string; shot: string }) => g.title || g.shot
const ids = (g: Evaluation) => g.candidates.map(c => c.asset)
function validate(draft: Draft, batches: Batch[], media: Shared['media']) {
  const groups = new Map<string, Set<string>>()
  for (const group of draft.groups) {
    if (!group.title.trim()) return '请填写镜头名称'
    if (group.seconds !== '' && !(+group.seconds >= 0.1 && +group.seconds <= 180)) return '目标时长需在 0.1 至 180 秒之间'
    if (!group.assets.length && !draft.batches.length) return '请为“' + group.title + '”选择候选素材'
    if (group.reference && media.get(group.reference)?.kind !== 'image') return '请选择可用的参考图片'
    if (group.assets.length) groups.set(group.shot, new Set(group.assets))
  }
  for (const batchId of draft.batches) {
    const batch = batches.find(b => b.id === batchId)
    if (!batch) return '选择的批次已不可用'
    for (const item of batch.items) {
      const all = groups.get(item.shot) ?? new Set<string>()
      item.results.forEach(id => all.add(id))
      groups.set(item.shot, all)
    }
  }
  if (!groups.size) return '请先选择候选素材或导入已完成批次'
  if (groups.size > 32) return '每次最多评估 32 个镜头'
  const seen = new Set<string>()
  let count = 0, seconds = 0
  for (const group of groups.values()) {
    const assets = [...group].map(id => media.get(id))
    if (assets.some(a => !a)) return '请移除不可用的素材'
    if (assets.length > 12 || !assets.length) return '每个镜头需要 1 至 12 份候选'
    if (new Set(assets.map(a => a?.kind)).size > 1) return '请将图片与视频放到不同镜头'
    if (assets.some(a => a && a.duration > 180)) return '单条候选视频最长 180 秒'
    count += group.size
    for (const asset of assets) if (asset?.kind === 'video' && !seen.has(asset.id)) {
      seconds += asset.duration
      seen.add(asset.id)
    }
  }
  return count > 48 ? '候选总计不能超过 48 份' : seconds > 600 ? '候选视频总时长不能超过 600 秒' : ''
}

function SelectionSetup({ assets, media, busy, catalog, active, touch, view, batches, seed, run }: Shared & {
  batches: Batch[]; seed?: Group[]; run: (draft: Draft) => void
}) {
  const [groups, setGroups] = useState(() => seed ?? [emptyGroup()])
  const [index, setIndex] = useState(0)
  const [picked, setPicked] = useState<string[]>([])
  const [engine, setEngine] = useState<Engine>('auto')
  const [picker, show] = useState<'reference' | 'assets' | 'batch' | ''>(seed ? '' : 'assets')
  const [choice, select] = useState('')
  if (!active) return null
  const group = groups[index]
  const current = group.assets.includes(choice) ? choice : group.assets[0]
  const draft = { groups, batches: picked, engine }
  const issue = catalog?.modelError && engine !== 'baseline' ? '请检查识别方式' : validate(draft, batches, media)
  function update(patch: Partial<Group>) {
    touch()
    setGroups(groups.map((g, i) => i === index ? { ...g, ...patch } : g))
  }
  function toggle(id: string) {
    update({ assets: group.assets.includes(id) ? group.assets.filter(i => i !== id) : [...group.assets, id] })
  }
  function move(delta: number) {
    touch()
    const next = [...groups]
    next.splice(index + delta, 0, ...next.splice(index, 1))
    setGroups(next)
    setIndex(index + delta)
  }
  function pick(i: number) {
    setIndex(i)
    select('')
    show(groups[i]?.assets.length ? '' : 'assets')
  }
  return <div className="tk-work">
    <aside className="tk-side">
      <fieldset disabled={!!busy}>
        <div className="tk-row"><h3>镜头分组</h3><div className="tk-fill"/>
          <button className="tk-link" onClick={() => show('batch')}><Layers3/>导入批次{picked.length > 0 && ' · ' + picked.length}</button>
        </div>
        <div className="tk-groups">
          {groups.map((g, i) => <button key={g.shot} aria-pressed={index === i} onClick={() => pick(i)}>
            <em>{no(i)}</em><b>{g.title || '未命名'}</b><small>{g.assets.length} 份</small>
          </button>)}
        </div>
        <div className="tk-row tk-ops">
          <button className="tk-link" disabled={groups.length >= 32} onClick={() => { touch(); setGroups([...groups, emptyGroup(groups.length)]); pick(groups.length) }}>
            <Plus/>添加镜头
          </button>
          <div className="tk-fill"/>
          <button className="tk-icon" disabled={!index} title="上移镜头" onClick={() => move(-1)}><ArrowUp/></button>
          <button className="tk-icon" disabled={index === groups.length - 1} title="下移镜头" onClick={() => move(1)}><ArrowDown/></button>
          <button className="tk-icon" disabled={groups.length === 1} title="移除此组" onClick={() => {
            touch(); setGroups(groups.filter((_, i) => i !== index)); pick(Math.max(0, index - 1))
          }}><Trash2/></button>
        </div>
        <div className="tk-rule"/>
        <label className="tk-field">镜头名称<input value={group.title} maxLength={200} onChange={e => update({ title: e.target.value })}/></label>
        <div className="tk-fields">
          <label className="tk-field">目标时长（秒）<input type="number" min={0.1} max={180} step="any"
            placeholder="不限" value={group.seconds} onChange={e => update({ seconds: e.target.value })}/></label>
          <label className="tk-field">运动偏好<select value={group.intent} onChange={e => update({ intent: e.target.value as Intent })}>
            {Object.entries(intent).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select></label>
        </div>
        <h3>参考图 <span>可选</span></h3>
        <SourceButton asset={media.get(group.reference)} pick={() => show('reference')} clear={() => update({ reference: '' })}/>
        <h3>候选素材 <span>{group.assets.length} / 12</span></h3>
        <Tray ids={group.assets} media={media} active={current} select={id => { select(id); show('') }} remove={toggle} add={() => show('assets')}/>
        <EngineChoice catalog={catalog} engine={engine} change={v => { touch(); setEngine(v) }}/>
        <p>单段视频最长 180 秒。合计 48 份以内，视频总时长最多 600 秒。</p>
      </fieldset>
      <div className="tk-submit">
        <button className="tk-primary" disabled={!!issue || !!busy} onClick={() => run(draft)}>
          {busy ? <LoaderCircle className="tk-spin"/> : <ListChecks/>}{busy || '开始选片'}
        </button>
        <small>{issue || '先生成推荐，确认追加后才会修改剪辑'}</small>
      </div>
    </aside>
    {picker === 'batch' ? <section className="tk-library">
      <div className="tk-row"><h2>从已完成批次导入</h2><div className="tk-fill"/><button className="tk-minor" onClick={() => show('')}>完成选择</button></div>
      <p>最多选择 12 个批次，同一分镜的不同版本会自动归组。手动组排在批次之前，空组不参与。</p>
      <div className="tk-batches">
        {batches.map(b => <button key={b.id} aria-pressed={picked.includes(b.id)} disabled={picked.length >= 12 && !picked.includes(b.id)}
          onClick={() => { touch(); setPicked(picked.includes(b.id) ? picked.filter(id => id !== b.id) : [...picked, b.id]) }}>
          <img alt="" src={media.get(b.items[0]?.results[0])?.thumb}/>
          <span><b>{b.items[0]?.title || b.model}</b><small>{stamp(b.created)} · {b.model} · {b.items.length} 镜</small></span>
          {picked.includes(b.id) && <Check/>}
        </button>)}
        {!batches.length && <p className="tk-empty"><Layers3/>没有已完成的批次，可从项目素材手动分组。</p>}
      </div>
    </section> : picker ? <AssetLibrary key={picker + group.shot} {...{ assets }} limit={12} reference={picker === 'reference'} seconds={180}
      kind={picker === 'assets' ? media.get(current)?.kind : undefined} selected={picker === 'reference' ? [group.reference] : group.assets}
      pick={id => { if (picker === 'reference') { update({ reference: id }); show(group.assets.length ? '' : 'assets') } else toggle(id) }}
      close={() => show('')}/> :
      <div className="tk-stage">
        <div className="tk-screens">
          {group.reference && <Screen label="参考" asset={media.get(group.reference)} view={view}/>}
          <Screen label="候选" asset={media.get(current)} view={view} play/>
        </div>
        <div className="tk-row"><b>{group.title}</b><span>{group.assets.length} 份候选{picked.length ? ' · 另有 ' + picked.length + ' 个批次' : ''}</span>
          <div className="tk-fill"/><button className="tk-minor" onClick={() => show('assets')}>增减候选</button>
        </div>
      </div>}
  </div>
}

function AppendDialog({ plan, sequence, close, confirm, busy, media }: {
  plan: Plan; sequence: Sequence; close: () => void; confirm: () => void; busy: string; media: Shared['media']
}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => { const dialog = ref.current!; dialog.showModal(); return () => dialog.close() }, [])
  const videos = plan.groups.filter(g => g.kind === 'video')
  const old = sequence.value ?? []
  const overflow = old.length + videos.length > 32
  return <dialog className="tk-dialog" aria-modal="true" role="dialog" ref={ref} aria-label="核对追加片段"
    onCancel={e => { e.preventDefault(); if (!busy) close() }}>
    <div className="tk-row"><h2>核对追加片段</h2><div className="tk-fill"/><button className="tk-icon" title="取消" disabled={!!busy} onClick={close}><X/></button></div>
    <p>保留当前 {old.length} 段，按镜头顺序追加 {videos.length} 段视频。图片不进入剪辑。追加后本次改选将锁定。</p>
    {sequence.rev !== plan.cut_rev && <p className="tk-warning">剪辑已从版本 {plan.cut_rev} 更新到 {sequence.rev}，请核对新序列末尾再确认。</p>}
    <div className="tk-inserts">
      {!!old.length && <div><small>已有末段</small><span>{media.get(old[old.length - 1].asset)?.name}</span></div>}
      {videos.map((g, i) => {
        const id = chosen(plan, g)
        const source = g.candidates.find(c => c.asset === id)!
        return <div key={g.shot}><em>{no(i + old.length)}</em><span>{title(g)} · {media.get(id)?.name}</span>
          <b>{duration(Math.min(source.duration, g.seconds || source.duration))}</b></div>
      })}
    </div>
    {overflow && <p className="tk-warning">追加后超过 32 段上限，请先调整剪辑序列。</p>}
    <div className="tk-row"><div className="tk-fill"/>
      <button className="tk-minor" disabled={!!busy} onClick={close}>返回核对</button>
      <button className="tk-primary" disabled={!!busy || overflow} onClick={confirm}>{busy || '确认追加'}</button>
    </div>
  </dialog>
}

function SelectionResult({ plan, media, view, busy, path, act, replace, cut, compare, fork, toast }: Shared & {
  path: string; plan: Plan; act: Task; replace: (report: Plan) => void; cut: () => void
  compare: (seed: Seed) => void; fork: (seed: Group[]) => void; toast: Props['toast']
}) {
  const [index, select] = useState(0)
  const [focus, setFocus] = useState('')
  const [sequence, check] = useState<Sequence>()
  useEffect(() => check(undefined), [plan.rev])
  const videos = plan.groups.filter(g => g.kind === 'video')
  const group = plan.groups[index]
  const choice = chosen(plan, group)
  const item = group.candidates.find(c => c.asset === (focus || choice)) ?? group.candidates[0]
  const modified = plan.groups.filter(g => chosen(plan, g) !== g.recommended).length
  const endpoint = path + '/selections/' + encodeURIComponent(plan.id)
  function override() {
    act('正在保存改选', async () => {
      const updated = await api<Plan>(endpoint + '/choices', { rev: plan.rev, choices: { [group.shot]: item.asset } })
      replace(updated)
      toast('已保存“' + title(group) + '”的选择')
    })
  }
  function prepare() {
    act('核对剪辑序列', async () => {
      await flushDocuments(path)
      check(await api<Sequence>(path + '/doc/cut'))
    })
  }
  function append() {
    if (!sequence) return
    act('正在追加', async () => {
      try {
        const receipt = await api<Receipt & { replayed: boolean }>(endpoint + '/append',
          { rev: sequence.rev, selection_rev: plan.rev, choices: plan.choices })
        replace({ ...plan, applied: receipt })
        toast(receipt.replayed ? '该方案已追加过，已保留原序列' : '已向剪辑台追加 ' + receipt.added + ' 段视频')
      } finally { check(undefined) }
    })
  }
  return <div className="tk-work">
    <aside className="tk-side">
      <div className="tk-plan-title"><h3>镜头选择 <span>{plan.groups.length} 镜 · {modified} 镜改选</span></h3>
        <p>{plan.actor || '手动'} · {stamp(plan.created)} · 版本 {plan.rev}</p>
      </div>
      <div className="tk-shots">
        {plan.groups.map((g, i) => {
          const id = chosen(plan, g)
          const candidate = g.candidates.find(c => c.asset === id)
          return <button key={g.shot} aria-pressed={index === i} onClick={() => { select(i); setFocus('') }}>
            <em>{no(i)}</em><img alt="" src={media.get(id)?.thumb}/>
            <span><b>{title(g)}</b><small>{g.kind === 'video' ? '视频' : '图片'} · {g.candidates.length} 份 · {id === g.recommended ? '推荐' : '已改选'}</small></span>
            <strong>{candidate && number(candidate.score)}</strong>
          </button>
        })}
      </div>
      <div className="tk-submit">
        <button className="tk-minor" disabled={!!busy} onClick={() => fork(plan.groups.map(g => ({
          shot: g.shot, title: title(g), assets: ids(g), reference: g.reference, intent: g.intent, seconds: String(g.seconds ?? ''),
        })))}><Copy/>复制为新方案</button>
        {plan.applied ? <button className="tk-primary" onClick={cut}><Scissors/>打开剪辑台</button> :
          <button className="tk-primary" disabled={!!busy || !videos.length} onClick={prepare}><Scissors/>追加到剪辑</button>}
        <small>{plan.applied ? '已追加 ' + plan.applied.added + ' 段 · 选择已锁定' :
          videos.length ? '仅追加 ' + videos.length + ' 段视频，保留原剪辑' : '图片选择已保存，不写入剪辑序列'}</small>
      </div>
    </aside>
    <div className="tk-eval">
      <div className="tk-screens">
        {group.reference && <Screen label="参考" asset={media.get(group.reference)} view={view}/>}
        <Screen label={item.asset === choice ? '已选' : '候选'} asset={media.get(item.asset)} play view={view}/>
      </div>
      <div className="tk-bottom">
        <section className="tk-ranking">
          <h3><b title={title(group)}>{title(group)}</b><span>{group.seconds ? duration(group.seconds) + ' · ' : ''}{intent[group.intent]}</span></h3>
          {group.candidates.map((row, i) => <button key={row.asset} className="tk-ranked" data-id={row.asset}
            data-score={row.score} aria-pressed={row.asset === item.asset} onClick={() => setFocus(row.asset)}>
            <em>{i + 1}</em><img alt="" src={media.get(row.asset)?.thumb}/>
            <span><b>{media.get(row.asset)?.name || '素材不可用'}</b>
              <small>{row.asset === group.recommended ? '系统推荐' : '备选'}{row.asset === choice && ' · 已选'}{row.duration > 0 && ' · ' + duration(row.duration)}</small>
            </span>
            {row.asset === choice && <Check/>}<strong>{number(row.score)}</strong>
          </button>)}
        </section>
        <section className="tk-details">
          <h3>评分依据<span>{group.gap == null ? '单一候选' : '前两名相差 ' + number(group.gap) + ' 分'} · 推荐把握{confidence[group.confidence]}{group.reference && ' · ' + engineName(group.engine)}</span></h3>
          <Metrics values={item.metrics}/>
          {item.reasons.map((r, i) => <p key={i}>{r}</p>)}
          {item.warnings.map((warning, i) => <p className="tk-warning" key={i}>{warning}</p>)}
          {!item.reasons.length && !item.warnings.length && <p>按可用指标排序。分数供比较，叙事与表演仍需人工判断。</p>}
          <div className="tk-row tk-decide">
            <button className="tk-link" disabled={!!busy} onClick={() => compare({ reference: group.reference, candidates: ids(group) })}>
              <ScanEye/>视觉复核
            </button>
            <div className="tk-fill"/>
            {!plan.applied && <button className="tk-primary" disabled={!!busy || choice === item.asset} onClick={override}>
              {choice === item.asset ? <><Check/>已选此条</> : item.asset === group.recommended ? '恢复推荐' : '改选此条'}
            </button>}
          </div>
        </section>
      </div>
    </div>
    {sequence && <AppendDialog {...{ plan, sequence, busy, media }} close={() => check(undefined)} confirm={append}/>}
  </div>
}

function link(page: Page, id: string) {
  const url = new URL(location.href)
  for (const key of ['asset', 'task', 'batch', 'direction', 't', 'vision', 'selection']) url.searchParams.delete(key)
  if (id) url.searchParams.set(page, id)
  return url
}

export default function Takes({ path, assets, version, toast, view, cut }: Props) {
  const query = new URLSearchParams(location.search)
  const [page, show] = useState<Page>(() => query.has('selection') ? 'selection' : 'vision')
  const deep = useRef(query.get(page) || '')
  const observed = useRef('')
  const watching = useRef(!deep.current)
  const [follow, setFollow] = useState(watching.current)
  const [catalog, setCatalog] = useState<Catalog>()
  const [plans, setPlans] = useState<Plan[]>([])
  const [batches, setBatches] = useState<Batch[]>([])
  const [vision, setVision] = useState<VisionReport>()
  const [plan, setPlan] = useState<Plan>()
  const [seed, setSeed] = useState<Seed>()
  const [groups, setGroups] = useState<Group[]>()
  const [key, reset] = useState(0)
  const [draftKey, resetDraft] = useState(0)
  const [busy, work] = useState('')
  const [error, report] = useState('')
  const [reload, refresh] = useState(0)
  const [elapsed, tick] = useState(0)
  const lock = useRef(false)
  const media = useMemo(() => new Map(assets.map(a => [a.id, a])), [assets])
  const current = page === 'vision' ? vision : plan
  const selected = current?.id || ''
  const list = page === 'vision' ? catalog?.reports || [] : plans
  const label = page === 'vision' ? '对比' : '选片'
  function track(on: boolean) {
    watching.current = on
    setFollow(on)
    deep.current = ''
  }
  function touch() {
    track(false)
    report('')
    if (page === 'vision') setVision(undefined)
  }
  function openVision(next?: VisionReport, nextSeed?: Seed) {
    setVision(next)
    setSeed(nextSeed)
    reset(n => n + 1)
  }
  function openDraft(next?: Group[]) {
    setPlan(undefined)
    setGroups(next)
    resetDraft(n => n + 1)
  }
  function fresh() {
    track(false)
    report('')
    if (page === 'vision') openVision()
    else openDraft()
  }
  function navigate(next: Page) {
    report('')
    deep.current = ''
    show(next)
  }
  async function act(message: string, action: () => Promise<void>) {
    if (lock.current) return
    lock.current = true
    track(false)
    work(message)
    tick(0)
    report('')
    try { await action() }
    catch (e) { report(e instanceof Error ? e.message : '本机分析未完成，请检查素材') }
    finally {
      lock.current = false
      work('')
      refresh(n => n + 1)
    }
  }
  function choose(id: string) {
    if (!id) return fresh()
    void act('读取报告', async () => {
      if (page === 'vision') openVision(await api<VisionReport>(path + '/vision/' + encodeURIComponent(id)))
      else setPlan(await api<Plan>(path + '/selections/' + encodeURIComponent(id)))
    })
  }
  function compare(source: Seed) {
    track(false)
    openVision(undefined, source)
    navigate('vision')
  }
  function rank(source: Seed) {
    track(false)
    const grouped = (['video', 'image'] as const).map(kind =>
      source.candidates.filter(id => media.get(id)?.kind === kind)).filter(items => items.length)
    openDraft(grouped.map((items, i) => ({ ...emptyGroup(i), reference: source.reference, assets: items })))
    navigate('selection')
  }
  useEffect(() => {
    if (!busy) return
    const start = Date.now()
    const timer = window.setInterval(() => tick(Math.floor((Date.now() - start) / 1000)), 1000)
    return () => clearInterval(timer)
  }, [busy])
  useEffect(() => {
    if (!deep.current) history.replaceState(null, '', link(page, selected))
  }, [page, selected])
  useEffect(() => {
    let live = true
    async function sync() {
      const [next, recent, sources] = await Promise.all([
        api<Catalog>(path + '/vision'), api<{ selections: Plan[] }>(path + '/selections'),
        api<{ batches: Batch[] }>(path + '/batches'),
      ])
      if (!live || lock.current) return
      setCatalog(next)
      setPlans(recent.selections)
      setBatches(sources.batches.filter(b => b.status === 'completed'))
      const pinned = deep.current
      const newest = [next.reports[0], recent.selections[0]].filter(Boolean).sort((a, b) => b.created - a.created)[0]
      if (newest && observed.current !== newest.id) {
        observed.current = newest.id
        const type = 'groups' in newest ? 'selection' : 'vision'
        if (watching.current && newest.actor === 'Codex' && type !== page) {
          show(type)
          return
        }
      }
      const target = pinned || (watching.current ? (page === 'vision' ? next.reports[0]?.id : recent.selections[0]?.id) : selected)
      if (!target) return
      if (!/^[a-zA-Z0-9_-]{1,128}$/.test(target)) throw Error('报告链接不正确，请从历史报告中选择')
      if (page === 'vision' && target !== selected) {
        const data = await api<VisionReport>(path + '/vision/' + encodeURIComponent(target))
        if (!live || lock.current || !(watching.current || pinned && pinned === deep.current)) return
        openVision(data)
      } else if (page === 'selection') {
        const fresh = recent.selections.find(p => p.id === target) ??
          await api<Plan>(path + '/selections/' + encodeURIComponent(target))
        if (!live || lock.current) return
        setPlan(old => !old || old.id !== fresh.id || fresh.rev >= old.rev ? fresh : old)
      }
      deep.current = ''
    }
    void sync().catch(e => { if (live && !lock.current) report(e.message || '读取报告失败') })
    return () => { live = false }
  }, [path, version, reload, page, selected])
  const shared: Shared = { catalog, assets, media, view, busy, touch, active: page === 'vision' }
  const selection = { ...shared, active: page === 'selection' }
  return <section className="jct" aria-label="智能选片">
    <header className="tk-header">
      <div className="tk-tabs">
        <button aria-pressed={page === 'vision'} disabled={!!busy} onClick={() => navigate('vision')}><ScanEye/>视觉对比</button>
        <button aria-pressed={page === 'selection'} disabled={!!busy} onClick={() => navigate('selection')}><ListChecks/>自动选片</button>
      </div>
      {busy ? <span className="tk-status" role="status"><LoaderCircle className="tk-spin"/>{busy} · 已用 {elapsed} 秒</span>
        : <span className="tk-status">{current ? (current.actor || '手动') + ' · ' + stamp(current.created) : '本机分析 · 不上传素材'}</span>}
      <div className="tk-fill"/>
      <button className="tk-follow" aria-pressed={follow} title="跟随本项目最新报告，编辑草稿时自动关闭" disabled={!!busy}
        onClick={() => { track(!follow); refresh(n => n + 1) }}><Radio/>跟随报告</button>
      <label className="tk-history"><History/>
        <select aria-label={label + '历史报告'} disabled={!!busy} value={selected} onChange={e => choose(e.target.value)}>
          <option value="">历史报告 · {list.length}</option>
          {selected && !list.some(entry => entry.id === selected) && <option value={selected}>当前{label}报告</option>}
          {list.map(entry => <option key={entry.id} value={entry.id}>{stamp(entry.created)} · {entry.actor} · {
            'groups' in entry ? entry.groups.length + ' 镜' + (entry.applied ? ' · 已追加' : '') : entry.count + ' 份 · ' + media.get(entry.reference)?.name
          }</option>)}
        </select>
      </label>
      <button className="tk-icon" title="复制报告链接" disabled={!selected || !!busy} onClick={async () => {
        try { await navigator.clipboard.writeText(link(page, selected).href); toast('已复制本机报告链接') }
        catch { toast('请从地址栏复制报告链接') }
      }}><Link2/></button>
      <button className="tk-icon" title="刷新报告" disabled={!!busy} onClick={() => { report(''); refresh(n => n + 1) }}><RefreshCw/></button>
      <button className="tk-minor" disabled={!!busy} onClick={fresh}><Plus/>新建{label}</button>
    </header>
    {error && <div className="tk-error" role="alert"><CircleAlert/>{error}<div className="tk-fill"/>
      <button className="tk-icon" title="关闭提示" onClick={() => report('')}><X/></button></div>}
    <Vision key={'vision-' + key} {...shared} report={vision} seed={seed} useTakes={rank}
      run={body => void act('正在抽帧对比', async () => { openVision(await api<VisionReport>(path + '/vision', body)) })}/>
    {plan ? page === 'selection' && <SelectionResult key={plan.id} {...selection} {...{ path, plan, act, cut, compare, toast }}
      replace={setPlan} fork={openDraft}/> :
      <SelectionSetup key={'draft-' + draftKey} {...selection} batches={batches} seed={groups}
        run={draft => void act('正在逐镜评分', async () => {
          await flushDocuments(path)
          const groups = draft.groups.filter(g => g.assets.length).map(g => ({ ...g, seconds: g.seconds ? +g.seconds : null }))
          setPlan(await api<Plan>(path + '/selections', { ...draft, groups }))
        })}/>}
  </section>
}
