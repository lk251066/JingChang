import { useCallback, useEffect, useLayoutEffect, useRef, useState, type FormEvent } from 'react'
import {
  Aperture, ArrowUpRight, Check, ChevronDown, CircleAlert, CircleCheck, CircleX, Clock3, Copy,
  FileImage, Folder, Gpu, Image as Photo, KeyRound, ListChecks, LoaderCircle, LockKeyhole,
  Orbit, Pause, Play, RefreshCw, RotateCcw, Search, ShieldCheck, Terminal, Video, Wallet, X,
} from 'lucide-react'
import { Dialog } from './Parts'
import { providers, stamp, statusLabel, type Init, type Job, type Milestone, type Model, type Spec, type State } from './model'
import { api } from './sync'
import type { Asset } from './types'
import './controlroom.css'

type Props = {
  mode: 'settings' | 'queue'
  focusJob?: string
  init: Init
  state: State
  load: (id?: string) => Promise<void>
  refresh: () => Promise<void>
  close: () => void
  toast: (text: string) => void
  pause: () => Promise<void>
  result: (id: string) => void
  reuse: (value: Spec) => void
}

type Inventory = { ready: boolean; files: string[]; nodes: string[] }
type Remote = {
  ready: boolean
  version?: string
  device?: string
  vram?: number
  models?: Record<string, Inventory>
}
type Service = 'codex' | 'mxb' | 'grsai' | 'openai_image'
type Connection = Init['connections'][string]

const services = [
  { id: 'codex', name: '本机 Codex', icon: Terminal, usage: '通过 CLI 生图，使用账号额度' },
  { id: 'openai_image', name: 'OpenAI 兼容', icon: Photo, usage: '图片生成，费用以平台账单为准' },
  { id: 'mxb', name: '漫小白', icon: Aperture, usage: '图片与视频，按平台规则计费' },
  { id: 'grsai', name: 'GRSAI', icon: Orbit, usage: '图片生成，按平台规则计费' },
] as const

const envName = { openai_image: 'JINGCHANG_OPENAI_API_KEY', mxb: 'MXB_API_KEY', grsai: 'GRSAI_API_KEY' }

function canSave(id: Service, value?: Connection) {
  return (id === 'mxb' || id === 'grsai') && value?.can_save === true && !value.env
}

function deviceDescription(info: Remote) {
  const name = info.device?.replace(/^cuda:\d+\s*/i, '').replace(/\s*:\s*cudaMallocAsync.*$/i, '')
  const memory = info.vram && info.vram > 0 ? Math.round(info.vram / 1024 ** 3 * 10) / 10 + ' GB 显存' : ''
  return [name, memory, info.version && 'ComfyUI ' + info.version].filter(Boolean).join(' · ')
}

function Workflow({ model, info, checked }: { model: Model; info?: Inventory; checked: boolean }) {
  const files = info?.files ?? [], nodes = info?.nodes ?? []
  const count = files.length + nodes.length
  const [name, variant] = model.name.split(' · ')
  const label = <span className="cr-model-name">{name}{variant && <small>{variant}</small>}</span>
  if (count) return <details className="cr-missing">
    <summary tabIndex={0}>{label}<span><CircleAlert size={13}/>缺 {count} 项<ChevronDown size={13}/></span></summary>
    {files.length > 0 && <div><b>缺少文件</b>{files.map(f => <code key={f}>{f}</code>)}</div>}
    {nodes.length > 0 && <div><b>缺少节点</b>{nodes.map(n => <code key={n}>{n}</code>)}</div>}
  </details>
  return <div className="cr-model-row">
    {label}
    {info?.ready
      ? <span className="cr-detected" aria-label="就绪" title="模型文件和节点均已识别"><Check size={15}/></span>
      : <span className="cr-unchecked" data-checked={checked}>{info ? '未就绪' : checked ? '清单缺失' : '未检测'}</span>}
  </div>
}

function Workflows({ models, remote }: { models: Model[]; remote?: Remote }) {
  return <div className="cr-inventory">
    {(['image', 'video'] as const).map(kind => {
      const list = models.filter(m => m.provider === 'comfyui' && m.kind === kind)
      const ready = list.filter(m => remote?.models?.[m.id]?.ready).length
      return <section key={kind}>
        <div className="cr-group-title">
          {kind === 'image' ? <Photo size={15}/> : <Video size={16}/>}
          {kind === 'image' ? '图片工作流' : '视频工作流'}
          <span>{remote?.ready && list.length ? ready + ' / ' + list.length + ' 就绪' : list.length + ' 项'}</span>
        </div>
        {list.map(m => <Workflow key={m.id} model={m} info={remote?.models?.[m.id]} checked={!!remote?.ready}/>)}
        {!list.length && <span className="cr-no-models">未加载工作流目录</span>}
      </section>
    })}
  </div>
}

function connectionStatus(id: Service, value?: Connection) {
  if (!value) return '未检测'
  if (id === 'codex') return value.ready ? 'CLI 已登录' : '未检测到登录'
  if (value.env) return value.ready ? '环境变量' : '环境变量异常'
  return value.ready ? '密钥已配置' : '待配置'
}

function Connections({ init, load, close, toast }: Props) {
  const [remote, setRemote] = useState<Remote>()
  const [checking, setChecking] = useState(true)
  const [remoteError, setRemoteError] = useState('')
  const [editing, setEditing] = useState<Service>()
  const [busy, setBusy] = useState<Service | 'reload'>()
  const [authError, setAuthError] = useState('')
  const generation = useRef(0)
  const secret = useRef<HTMLInputElement>(null)
  const serviceBusy = useRef(false)

  const inspect = useCallback(async () => {
    const request = ++generation.current
    setChecking(true)
    setRemoteError('')
    try {
      const info = await api<Remote>('/remote')
      if (generation.current === request) setRemote(info)
    } catch {
      if (generation.current !== request) return
      setRemote(undefined)
      setRemoteError('检测失败，请检查工作台服务后重试。')
    } finally {
      if (generation.current === request) setChecking(false)
    }
  }, [])

  useEffect(() => {
    void inspect()
    return () => { generation.current++ }
  }, [inspect])

  function edit(id?: Service) {
    if (secret.current) secret.current.value = ''
    setAuthError('')
    setEditing(id)
  }

  async function reload() {
    if (checking || serviceBusy.current) return
    serviceBusy.current = true
    setBusy('reload')
    try {
      await Promise.all([inspect(), load()])
    } catch {
      toast('账号信息刷新失败，请检查本机服务')
    } finally {
      serviceBusy.current = false
      setBusy(undefined)
    }
  }

  async function save(e: FormEvent, id: Service) {
    e.preventDefault()
    if (!canSave(id, init.connections[id]) || serviceBusy.current || !secret.current) return
    const value = secret.current.value.trim()
    if (!/^[!-~]{10,512}$/.test(value)) {
      setAuthError('密钥需为 10 至 512 个半角字符，不能包含空格或换行。')
      return
    }
    serviceBusy.current = true
    secret.current.value = ''
    setAuthError('')
    setBusy(id)
    try {
      await api('/auth', { service: id, value })
      edit()
      try {
        await load()
        toast('密钥已为当前 Windows 用户加密保存')
      } catch {
        toast('密钥已保存，连接状态尚未刷新，请重新检测')
      }
    } catch {
      // 避免在凭据报错中回显原始响应。
      setAuthError('未能保存。请检查环境变量和 Windows 用户权限后重新输入。')
    } finally {
      serviceBusy.current = false
      setBusy(undefined)
    }
  }

  const online = !checking && remote?.ready
  const connection = checking ? '正在检测' : online ? '服务已连接' : remoteError ? '检测未完成' : '未检测到服务'
  const detail = checking ? '正在读取设备、模型文件与节点清单…'
    : remoteError || (online && remote ? deviceDescription(remote) || '已连接自托管服务'
      : '请先启动本机 ComfyUI 或建立本机隧道，再重新检测。')

  return <div className="control-room cr-settings">
    <div className="cr-scroll">
      <div className="cr-machine">
        <span className="cr-machine-icon"><Gpu size={23}/></span>
        <div className="cr-machine-text">
          <div className="cr-machine-name"><strong>ComfyUI</strong>
            <span className="cr-signal" role="status" data-tone={checking ? 'muted' : online ? 'ok' : 'warning'}>
              {checking ? <LoaderCircle className="cr-spin" size={14}/> : <i/>}{connection}
            </span>
          </div>
          <div className="cr-meta">{detail}</div>
        </div>
        <div className="cr-machine-actions">
          <button className="cr-icon" aria-label="重新检测 ComfyUI" title="重新检测 ComfyUI" disabled={checking}
            onClick={() => void inspect()}><RefreshCw size={16} className={checking ? 'cr-spin' : ''}/></button>
        </div>
      </div>
      <Workflows models={init.models} remote={online ? remote : undefined}/>
      <div className="cr-usage">默认检测 <code>http://127.0.0.1:8188</code>。使用其他本机端口或隧道时，请设置
        <code> JINGCHANG_COMFY_URL </code>后重启工作台。检测只核对文件与节点，自托管算力费用自理。</div>

      <div className="cr-services">
        <div className="cr-subtitle">账号与密钥</div>
        {services.map(({ id, name, usage, icon: Icon }) => {
          const value = init.connections[id]
          const needsLogin = id === 'codex' && !value?.ready
          const open = editing === id && (id !== 'codex' || needsLogin)
          const editable = canSave(id, value)
          const action = open ? '收起' : needsLogin ? '登录说明' : !editable ? '配置说明' : value?.ready ? '更换密钥' : '配置密钥'
          return <section key={id}>
            <div className="cr-account">
              <span className="cr-service-icon"><Icon size={19}/></span>
              <b>{name}</b>
              <span className="cr-meta">{usage}</span>
              <span className="cr-signal" data-tone={value?.ready ? 'ok' : 'warning'}>
                {value?.env ? <LockKeyhole size={13}/> : <i/>}{connectionStatus(id, value)}
              </span>
              <div className="cr-account-action">
                {id === 'codex' && !needsLogin ? <span className="cr-meta">账号授权</span>
                  : <button className="cr-btn" aria-label={name + action}
                    aria-expanded={open} disabled={!!busy} onClick={() => edit(open ? undefined : id)}>
                    {action}
                  </button>}
              </div>
            </div>
            {open && <div className="cr-credential">
              {id === 'codex' ? '请在本机安装并登录 Codex CLI，再点击下方的「重新检测」。'
                : !editable ? <>请在运行工作台的环境中{value?.env ? '修改' : '设置'} <code>{envName[id]}</code>，重启工作台后重新检测。
                  {id === 'openai_image' && '此接口没有预估单价，开启「拦截未报价任务」后无法提交。'}</>
                : <form onSubmit={e => void save(e, id)}>
                  <div className="cr-form-line">
                    <label className="cr-input">
                      <KeyRound size={15}/>
                      <input key={id} ref={secret} autoFocus type="password" autoComplete="new-password" spellCheck={false}
                        autoCorrect="off" autoCapitalize="none" placeholder={'输入' + name + ' API 密钥'} aria-label={name + ' API 密钥'}
                        required maxLength={512} disabled={!!busy} onChange={() => setAuthError('')}/>
                    </label>
                    <button type="submit" className="cr-btn cr-primary" disabled={!!busy}>
                      {busy === id && <LoaderCircle className="cr-spin" size={14}/>}加密保存
                    </button>
                  </div>
                  <div className="cr-hint">仅供当前 Windows 账号使用，密钥不回显。可优先配置环境变量 <code>{envName[id]}</code>。</div>
                  {authError && <div role="alert" className="cr-error">{authError}</div>}
                </form>}
            </div>}
          </section>
        })}
      </div>
    </div>
    <div className="cr-foot">
      <div className="cr-safety"><ShieldCheck size={16}/><span>本机只检查凭据配置，模型权限以平台为准。确认生成后，提示词和所选素材会发送至对应服务。</span></div>
      <div className="cr-actions">
        <button className="cr-btn" onClick={() => void reload()} disabled={!!busy || !!checking}>
          <RefreshCw size={15} className={busy === 'reload' ? 'cr-spin' : ''}/>重新检测
        </button>
        <button className="cr-btn cr-primary" onClick={close}>完成</button>
      </div>
    </div>
  </div>
}

const filters = { all: '全部', active: '进行中', unknown: '待核查', completed: '已完成', failed: '失败' }
type Filter = keyof typeof filters
function group(status: string): Exclude<Filter, 'all'> {
  if (status === 'completed' || status === 'failed') return status
  return ['checking', 'queued', 'submitting', 'running', 'downloading'].includes(status) ? 'active' : 'unknown'
}

function sourceOf(job: Job, model?: Model) {
  return job.provider ?? model?.provider ?? (job.spec.model === 'codex-image' ? 'codex_local' : '')
}

function cost(job: Job, source: string) {
  if (source === 'comfyui') return '自托管显卡'
  if (source === 'codex_local') return '账号额度'
  return job.price == null ? '按平台账单' : '预估 ¥' + job.price.toFixed(2)
}

function priority(job: Job, focusJob?: string) {
  if (job.id === focusJob) return 0
  const category = group(job.status)
  return category === 'active' ? 1 : category === 'unknown' ? 2 : 3
}

function JobState({ job }: { job: Job }) {
  const kind = group(job.status)
  const Icon = kind === 'completed' ? CircleCheck : kind === 'unknown' ? CircleAlert : kind === 'failed' ? CircleX
    : job.status === 'queued' ? Clock3 : LoaderCircle
  // running 也包括远端排队、轮询和恢复查单，具体反馈以任务消息为准。
  const label = job.status === 'running' ? '进行中' : job.status === 'submitting' ? '提交中' : statusLabel[job.status]
  return <span className="cr-job-status" data-status={kind}>
    <Icon size={14} className={Icon === LoaderCircle ? 'cr-spin' : ''}/>
    {label ?? '待核查'}
  </span>
}

const clock = new Intl.DateTimeFormat('zh-CN', { hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' })
const day = new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit' })
const validTime = (seconds?: number): seconds is number =>
  typeof seconds === 'number' && seconds > 0 && Number.isFinite(new Date(seconds * 1000).getTime())

function StageTime({ seconds, showDate }: { seconds: number; showDate: boolean }) {
  const date = new Date(seconds * 1000)
  return <time dateTime={date.toISOString()} title={date.toLocaleString('zh-CN')}>
    {showDate && <small>{day.format(date)}</small>}{clock.format(date)}
  </time>
}

function keyRecords(records: Milestone[]) {
  if (records.length <= 5) return records
  // 只选实际收到的采样消息。断线后可能直接从第一步跳到末步。
  const sample = (m: Milestone) => /采样\s*\d+\s*\/\s*\d+/.test(m.message)
  const stages = records.filter((m, i) => !sample(m) || !records[i + 1] || !sample(records[i + 1]))
  let lastSample = stages.length - 1
  while (lastSample >= 0 && !sample(stages[lastSample])) lastSample--
  const start = stages.length - (lastSample > 0 && lastSample < stages.length - 4 ? 3 : 4)
  return stages.filter((_, i) => i === 0 || i >= start || i === lastSample)
}

function Timeline({ milestones, status }: { milestones?: Milestone[]; status: string }) {
  const [collapsed, setCollapsed] = useState(false)
  const [all, setAll] = useState(false)
  const records = milestones?.filter(m => validTime(m.at) && m.message?.trim()) ?? []
  if (!records.length) return <div className="cr-timeline cr-no-records"><Clock3 size={13}/>暂无阶段记录</div>
  const showDate = new Date(records[0].at * 1000).toDateString() !== new Date(records.at(-1)!.at * 1000).toDateString()
  const brief = keyRecords(records)
  const visible = all ? records : brief
  return <div className="cr-timeline" data-status={group(status)}>
    <div className="cr-timeline-bar">
      <button onClick={() => setCollapsed(!collapsed)} aria-expanded={!collapsed}>
        <ChevronDown size={14}/>阶段记录<span>{!collapsed && visible.length < records.length
          ? visible.length + ' / ' + records.length : records.length + ' 条'}</span>
      </button>
      {!collapsed && records.length > brief.length &&
        <button className="cr-history" onClick={() => setAll(!all)} aria-expanded={all}>
          {all ? '只看关键记录' : '查看全部记录'}
        </button>}
    </div>
    {!collapsed && <ol aria-label="阶段时间线" tabIndex={all ? 0 : undefined} className="cr-stages" key={all ? 'all' : 'latest'}>
      {visible.map((m, i) => <li key={m.at + '-' + i}>
        <StageTime seconds={m.at} showDate={showDate}/>
        <span className="cr-stage-dot" aria-hidden="true"/>
        <span>{m.message}</span>
        {m.progress > 0 && m.progress <= 100 && <small>{m.progress}%</small>}
      </li>)}
    </ol>}
  </div>
}

type RowProps = Pick<Props, 'result' | 'reuse' | 'toast' | 'refresh'> & {
  job: Job
  model?: Model
  files: Map<string, Asset>
  focused: boolean
}

function Task({ job, model, files, result, reuse, toast, refresh, focused }: RowProps) {
  const [open, setOpen] = useState(focused)
  const [pending, setPending] = useState(false)
  const querying = useRef(false)
  const row = useRef<HTMLElement>(null)
  const { spec } = job
  const source = sourceOf(job, model)
  const state = group(job.status)
  const percent = job.progress > 0 && job.progress <= 100 ? Math.round(job.progress) : 0
  const prompt = spec.prompt.trim()
  const summary = state === 'completed' || !job.message ? prompt.slice(0, 240) : job.message
  const created = validTime(job.created) ? job.created : undefined
  const updated = validTime(job.updated) && job.updated !== created ? job.updated : undefined
  const outputs = job.results.map(id => files.get(id)).filter((a): a is Asset => !!a)
  const preview = outputs[0] ?? files.get(spec.inputs[0])
  const isVideo = model ? model.kind === 'video' : spec.duration > 0
  const ratio = source === 'mxb_video' && spec.model !== 'kling-v4.5-preview-line-b1080' && spec.inputs[0]
    ? '跟随首帧' : spec.ratio === 'auto' ? '自动画幅' : spec.ratio
  const params = [providers[source], spec.resolution, ratio, spec.duration > 0 && spec.duration + ' 秒'].filter(Boolean)
  const unavailable = !model ? '原型号已不在目录中'
    : spec.inputs.some(id => id && !files.has(id)) ? '原素材不在项目中' : ''

  // 只在打开时定位，后续状态推送不能打断用户阅读较早记录。
  useLayoutEffect(() => {
    const current = row.current
    if (!current || !open) return
    const view = current.parentElement
    if (!view) return
    const bounds = view.getBoundingClientRect()
    const rect = current.getBoundingClientRect()
    if (focused || rect.top < bounds.top || rect.bottom > bounds.bottom) {
      view.scrollTop += rect.top - bounds.top
    }
  }, [open, focused])

  async function recover() {
    if (querying.current || !job.recoverable) return
    querying.current = true
    setPending(true)
    try {
      await api('/jobs/' + encodeURIComponent(job.id) + '/recover', {})
      try {
        await refresh()
        toast('已开始查询原单，没有重新提交生成请求')
      } catch {
        toast('已请求查单，任务状态暂未刷新')
      }
    } catch {
      toast('暂时无法查单，请刷新队列后核对原任务')
    } finally {
      querying.current = false
      setPending(false)
    }
  }

  async function copyID() {
    try {
      await navigator.clipboard.writeText(job.id)
      toast('已复制任务号')
    } catch {
      toast('无法访问剪贴板，请选取任务号手动复制')
    }
  }

  return <article className="cr-task" ref={row} data-focused={focused} data-open={open} aria-label={job.label + ' ' + job.id.slice(0, 8)}>
    <div className="cr-task-grid">
      <button className="cr-preview" aria-label={outputs.length ? '查看结果 · ' + outputs[0].name : '查看任务参数'}
        onClick={() => outputs.length ? result(outputs[0].id) : setOpen(!open)}>
        {preview ? <img src={preview.thumb} alt="" loading="lazy"/> : isVideo ? <Video size={23}/> : <FileImage size={21}/>}
        {preview && !outputs.length && <small>输入</small>}
        {outputs.length > 0 && isVideo && <span><Play size={12} fill="currentColor"/></span>}
        {outputs.length > 1 && <small>{outputs.length} 份</small>}
      </button>
      <div className="cr-task-info">
        <div className="cr-task-name">
          <button onClick={() => setOpen(!open)} title={job.label} aria-expanded={open}><b>{job.label}</b></button>
          <JobState job={job}/>
        </div>
        <div className="cr-params"><span>{params.join(' · ')}</span><span>{cost(job, source)}</span></div>
        <div className="cr-task-message" data-status={state}>{summary}</div>
        {state === 'active' && percent > 0 && <div className="cr-progress" aria-label="工作台记录的流程进度"
          role="progressbar" aria-valuenow={percent}>
          <span><i style={{ width: percent + '%' }}/></span><small>{percent}%</small>
        </div>}
      </div>
      <div className="cr-task-tools">
        <div className="cr-row-time">
          <span title={job.id}>#{job.id.slice(0, 8)}</span>
          {created && <time dateTime={new Date(created * 1000).toISOString()} title="创建时间">{stamp(created)}</time>}
        </div>
        <div className="cr-actions">
          {job.recoverable && <button className="cr-btn cr-primary" onClick={() => void recover()} disabled={pending}
            title="仅查询或下载原任务，不会再次生成">
            {pending ? <LoaderCircle className="cr-spin" size={14}/> : <RefreshCw size={14}/>}只查原单
          </button>}
          {outputs.length > 0 && <button className="cr-btn" onClick={() => result(outputs[0].id)}>
            查看结果<ArrowUpRight size={14}/>
          </button>}
          <button className="cr-btn" disabled={!!unavailable} title={unavailable || '带到生成工坊，不会直接提交'}
            onClick={() => reuse({ ...spec, inputs: [...spec.inputs] })}><RotateCcw size={14}/>复用参数</button>
          <button className="cr-icon" aria-expanded={open} aria-label={open ? '收起任务详情' : '展开任务详情'}
            onClick={() => setOpen(!open)}><ChevronDown size={16}/></button>
        </div>
      </div>
    </div>
    {open && <section className="cr-task-extra">
      <div className="cr-order">
        <span>任务号</span><code>{job.id}</code>
        <button className="cr-icon" aria-label="复制任务号" title="复制任务号" onClick={() => void copyID()}><Copy size={14}/></button>
        {updated && <span className="cr-update">上次更新 <StageTime seconds={updated} showDate/></span>}
      </div>
      {state === 'unknown' && <p className="cr-attention">本次提交或交付尚未确认。请先核对原单，避免重复生成。</p>}
      {job.message && state === 'completed' && job.message !== job.milestones?.at(-1)?.message && <p className="cr-latest">
        任务反馈 · {job.message}
      </p>}
      {unavailable && <p className="cr-attention">{unavailable}，无法直接复用。</p>}
      <div className="cr-task-detail" data-recorded={!!job.milestones?.length}>
        <Timeline milestones={job.milestones} status={job.status}/>
        <div className="cr-inputs">
          <b className="cr-extra-label">提示词</b>
          <p className="cr-original" tabIndex={0}>{spec.prompt}</p>
          {spec.inputs.length > 0 && <div className="cr-refs">
            <span className="cr-extra-label">输入素材</span>
            {spec.inputs.map((id, i) => {
              const a = files.get(id)
              return <span key={id + i}>{a && <img src={a.thumb} alt="" loading="lazy"/>}<span title={a?.name}>{a?.name || '素材不可用'}</span></span>
            })}
          </div>}
          {job.results.length > 0 && <div className="cr-refs">
            <span className="cr-extra-label">生成结果</span>
            {job.results.map(id => {
              const a = files.get(id)
              return a ? <button key={id} onClick={() => result(id)} title={a.name}>
                <img src={a.thumb} alt="" loading="lazy"/><span>{a.name}</span><ArrowUpRight size={13}/>
              </button> : <span key={id}>结果暂不可用</span>
            })}
          </div>}
        </div>
      </div>
    </section>}
  </article>
}

type Budget = {
  limit_cents: number | null
  block_unpriced: boolean
  used_cents: number
  remaining_cents: number | null
  quoted_count: number
  unpriced_count: number
}

// 金额在表单与接口之间始终按整数分转换，避免浮点数舍入改变上限。
function yuan(cents: number) {
  const digits = String(cents).padStart(3, '0')
  return digits.slice(0, -2) + '.' + digits.slice(-2)
}

function ProjectBudget({ pid, revision, toast, refresh }: Pick<Props, 'toast' | 'refresh'> & { pid: string; revision: string }) {
  const path = '/p/' + encodeURIComponent(pid) + '/budget'
  const [snapshot, setSnapshot] = useState<Budget>()
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const [draft, setDraft] = useState<{ amount: string; block: boolean }>()
  const [saving, setSaving] = useState(false)
  const [warning, setWarning] = useState('')
  const savingNow = useRef(false)

  useEffect(() => {
    if (saving) return
    let stale = false
    api<Budget>(path).then(value => {
      if (stale || savingNow.current) return
      setSnapshot(value)
      setError('')
    }).catch(() => {
      if (!stale && !savingNow.current) setError('暂时无法读取预算，请重新检测。')
    })
    return () => { stale = true }
  }, [path, revision, retry, saving])

  async function save(e: FormEvent) {
    e.preventDefault()
    if (!draft || savingNow.current || error) return
    const input = draft.amount.trim()
    const match = /^(\d+)(?:\.(\d{1,2}))?$/.exec(input)
    const limit = match ? Number(match[1] + (match[2] ?? '').padEnd(2, '0')) : null
    if (input && (limit === null || !Number.isSafeInteger(limit) || limit > 10_000_000_000)) {
      setWarning('请输入 0 至 1 亿元的金额，最多保留两位小数。留空即可取消限额。')
      return
    }
    savingNow.current = true
    setSaving(true)
    setWarning('')
    try {
      const saved = await api<Budget>(path, { limit_cents: limit, block_unpriced: draft.block })
      setSnapshot(saved)
      setDraft(undefined)
      toast('已更新本项目预算')
      void refresh().catch(() => toast('预算已保存，制作记录暂未刷新'))
    } catch {
      setWarning('未能确认保存结果，请刷新核对预算后重试。')
    } finally {
      savingNow.current = false
      setSaving(false)
    }
  }

  if (error || !snapshot) return <section className="cr-budget cr-budget-line" role="status">
    <span className="cr-meta">{error || '正在读取项目预算…'}</span>
    {error && <button className="cr-btn" onClick={() => { setError(''); setSnapshot(undefined); setRetry(v => v + 1) }}>
      <RefreshCw size={14}/>重试
    </button>}
  </section>

  const { used_cents: used, limit_cents: ceiling, remaining_cents: left, block_unpriced: blocked } = snapshot
  const progress = ceiling ? Math.min(100, 100 * used / ceiling) : 0
  return <section className="cr-budget" aria-label="项目云端预算">
    <div className="cr-budget-line">
      <div className="cr-budget-summary">
        <div className="cr-total">
          <Wallet size={16}/>云端报价占用
          <b>¥{yuan(used)}</b><span>{ceiling === null ? '未设上限' : '/ ¥' + yuan(ceiling)}</span>
        </div>
        {left !== null && <div className="cr-balance" data-low={left <= 0}>
          {ceiling !== 0 && <span aria-hidden="true"><i style={{ width: progress + '%' }}/></span>}
          {left < 0 ? '超出' : '剩余'} ¥{yuan(Math.abs(left))}
        </div>}
        <span className="cr-meta">{blocked ? '拦截未报价任务' : '允许未报价任务'}</span>
      </div>
      {!draft && <button className="cr-btn" onClick={() => {
        setWarning('')
        setDraft({ amount: ceiling === null ? '' : yuan(ceiling), block: blocked })
      }}>{ceiling === null && !blocked ? '设置预算' : '编辑预算'}</button>}
    </div>
    {draft ? <form className="cr-budget-form" onSubmit={save}>
      <div className="cr-budget-line">
        <label className="cr-budget-amount">报价上限（元）
          <span className="cr-input"><input autoFocus inputMode="decimal" placeholder="留空不限额" value={draft.amount}
            aria-label="报价上限（元）" disabled={saving} onChange={e => {
              setWarning('')
              setDraft({ ...draft, amount: e.target.value })
            }}/></span>
        </label>
        <label className="cr-budget-check">
          <input type="checkbox" checked={draft.block} disabled={saving}
            onChange={e => setDraft({ ...draft, block: e.target.checked })}/>拦截未报价任务
        </label>
        <div className="cr-actions">
          <button type="button" className="cr-btn" disabled={saving} onClick={() => setDraft(undefined)}>取消</button>
          <button type="submit" className="cr-btn cr-primary" disabled={saving}>
            {saving && <LoaderCircle className="cr-spin" size={14}/>}保存预算
          </button>
        </div>
      </div>
      <div className="cr-hint">{draft.block ? '未报价的云端任务将被拦截。' : '未报价任务不占额度，即使上限为 0 也可能产生费用。'}
        已发出的任务无法撤回，提交后失败或待核查的任务仍占额度。ComfyUI 和 Codex 不计入预算。</div>
      {warning && <div role="alert" className="cr-error">{warning}</div>}
    </form> : <div className="cr-budget-note cr-meta">
      按本项目 {snapshot.quoted_count} 项已确认的云端报价累计，实扣以平台账单为准。
      {snapshot.unpriced_count > 0 && <strong>另有 {snapshot.unpriced_count} 项未报价，费用未计入。</strong>}
      ComfyUI 和 Codex 不占用额度。
    </div>}
  </section>
}

function Queue({ state, init, refresh, toast, pause, result, reuse, focusJob }: Props) {
  const [filter, setFilter] = useState<Filter>('all')
  const [query, setQuery] = useState('')
  const [busy, setBusy] = useState<'pause' | 'refresh'>()
  const [reload, setReload] = useState(0)
  const { jobs, paused } = state
  const models = new Map(init.models.map(m => [m.id, m]))
  const files = new Map(state.assets.map(a => [a.id, a]))
  const text = query.trim().toLowerCase()
  const counts = { all: jobs.length, active: 0, unknown: 0, completed: 0, failed: 0 }
  const list = jobs.filter(j => {
    const category = group(j.status)
    counts[category]++
    const source = sourceOf(j, models.get(j.spec.model))
    return (filter === 'all' || filter === category) && (!text ||
      [j.id, j.label, providers[source], j.spec.model, j.spec.prompt, j.message].join(' ').toLowerCase().includes(text))
  }).sort((a, b) => priority(a, focusJob) - priority(b, focusJob) || b.created - a.created)

  async function act(action: 'pause' | 'refresh') {
    if (busy) return
    setBusy(action)
    try {
      if (action === 'pause') await pause()
      else {
        setReload(v => v + 1)
        await refresh()
      }
    } catch {
      toast('队列状态未能更新，请刷新后核对')
    } finally {
      setBusy(undefined)
    }
  }

  return <div className="control-room cr-queue" data-empty={!jobs.length}>
    <div className="cr-queue-top">
      <div className="cr-project">
        <Folder size={17}/><b title={state.project.name}>{state.project.name}</b>
        <span className="cr-meta">{jobs.length} 项任务</span>
      </div>
      <div className="cr-actions">
        <button className="cr-icon" aria-label="刷新任务队列" title="刷新任务队列" disabled={!!busy}
          onClick={() => void act('refresh')}><RefreshCw size={16} className={busy === 'refresh' ? 'cr-spin' : ''}/></button>
        <button className={'cr-btn' + (paused ? ' cr-primary' : '')} disabled={!!busy}
          title="只影响本项目尚未提交的生成请求" onClick={() => void act('pause')}>
          {busy === 'pause' ? <LoaderCircle className="cr-spin" size={14}/> : paused ? <Play size={14}/> : <Pause size={14}/>}
          {paused ? '恢复新生成' : '暂停新生成'}
        </button>
      </div>
    </div>
    {paused && <div className="cr-paused" role="status"><Pause size={14}/>已暂停新生成，已受理的任务仍会继续查询和收片。</div>}
    {jobs.length > 0 && <div className="cr-filter">
      <div className="cr-tabs" role="group" aria-label="按任务状态筛选">
        {(Object.keys(filters) as Filter[]).map(k => <button key={k} aria-pressed={filter === k}
          onClick={() => setFilter(k)}>{filters[k]}<span>{counts[k]}</span></button>)}
      </div>
      <div className="cr-input">
        <Search size={15}/><input aria-label="搜索任务" placeholder="模型、提示词或任务号" value={query}
          onChange={e => setQuery(e.target.value)}/>
        {query && <button aria-label="清空搜索" className="cr-icon" onClick={() => setQuery('')}><X size={14}/></button>}
      </div>
    </div>}
    <div className="cr-scroll cr-task-list" key={filter}>
      {list.map(job => <Task key={job.id} {...{ job, files, result, reuse, toast, refresh }}
        focused={focusJob === job.id} model={models.get(job.spec.model)}/>)}
      {!list.length && <div className="cr-empty">
        {jobs.length ? <Search size={27}/> : <ListChecks size={30}/>}
        <b>{jobs.length ? '没有符合条件的任务' : '当前项目还没有生成任务'}</b>
        {jobs.length ? <button className="cr-btn" onClick={() => { setFilter('all'); setQuery('') }}>清除筛选</button>
          : <span>在生成工坊确认生成后，可在这里查看进度和结果。<br/>参数预检和历史归档请查看制作记录。</span>}
      </div>}
    </div>
    <ProjectBudget key={state.project.id} pid={state.project.id} toast={toast} refresh={refresh}
      revision={[state.events[0]?.seq, jobs.length, counts.failed, reload].join('-')}/>
  </div>
}

export function ControlRoom(props: Props) {
  const settings = props.mode === 'settings'
  return <Dialog title={settings ? '模型连接' : '任务队列'} close={props.close} wide>
    {settings ? <Connections {...props}/> : <Queue {...props} key={props.focusJob}/>}
  </Dialog>
}
