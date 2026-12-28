import { useEffect, useMemo, useRef, useState } from 'react'
import { ArrowRight, Check, ImageOff, Plus, RefreshCw, TableProperties, Undo2, X } from 'lucide-react'
import { categories, editReferences, isShot, kinds, usesReference,
  type Card, type Category, type Graph } from './boardData'
import { api, flushDocuments } from './sync'
import type { Asset } from './types'
import './continuity.css'

type Issue = {
  code: string; shotId: string; message: string; kind?: Category; assetId?: string; frame?: string
}
type Row = Pick<Card, 'id' | 'scene' | 'first' | 'last' | 'references'>
type Report = { rev: number; shots: Row[]; issues: Issue[]; unavailable: string[] }
type Props = {
  graph: Graph; images: Asset[]; projectId: string; apply: (next: Graph) => void
  close: () => void; openShot: (shot: Card, frames: boolean) => void
  undo: () => void; canUndo: boolean
}
const signature = (rows: Row[]) => JSON.stringify(rows.map(s =>
  [s.id, s.scene || '', s.first || '', s.last || '', s.references?.map(r => [r.kind, r.assetId]) || []]))

function useReport(projectId: string, shots: Card[]) {
  const [report, setReport] = useState<Report>()
  const [error, setError] = useState('')
  const [version, setVersion] = useState(0)
  useEffect(() => {
    let cancelled = false
    const path = '/p/' + projectId
    setReport(undefined)
    setError('')
    async function check() {
      await flushDocuments(path)
      if (cancelled) return
      const result = await api<Report>(path + '/continuity')
      if (cancelled) return
      if (signature(shots) !== signature(result.shots)) throw new Error('分镜已变化，请同步后重新检查')
      setReport(result)
    }
    check().catch(e => { if (!cancelled) setError(e.message || '检查未完成') })
    return () => { cancelled = true }
  }, [projectId, shots, version])
  return { report, error, refresh: () => setVersion(n => n + 1) }
}

export default function Continuity({ graph, images, projectId, apply, close, openShot, undo, canUndo }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const all = useRef<HTMLInputElement>(null)
  const [kind, setKind] = useState<Category>('character')
  const [source, setSource] = useState('')
  const [target, setTarget] = useState('')
  const [confirming, setConfirming] = useState(false)
  const [scene, setScene] = useState('')
  const [issuesOnly, setIssuesOnly] = useState(false)
  const [selected, setSelected] = useState(new Set<string>())
  const [notice, setNotice] = useState('')
  const [steps, setSteps] = useState(0)
  const shots = useMemo(() => graph.cards.filter(isShot), [graph])
  const scenes = useMemo(() => [...new Set(shots.map(c => c.scene?.trim() || ''))], [shots])
  const { report, error, refresh } = useReport(projectId, shots)
  const media = useMemo(() => new Map(images.map(a => [a.id, a])), [images])
  const unavailable = new Set(report?.unavailable)
  const issues = new Map<string, Issue[]>()
  for (const issue of report?.issues || []) {
    const list = issues.get(issue.shotId) || []
    list.push(issue)
    issues.set(issue.shotId, list)
  }
  const rows = shots.map((c, i) => ({ c, order: i + 1 })).filter(({ c }) =>
    (!scene || (c.scene?.trim() || '') === scenes[Number(scene) - 1]) && (!issuesOnly || issues.has(c.id)))
  const scope = new Set(rows.filter(({ c }) => selected.has(c.id)).map(({ c }) => c.id))
  const group = shots.filter(c => usesReference(c, kind, source))
  const inside = group.filter(c => scope.has(c.id)).length
  const lost = new Set(shots.flatMap(c => (c.references || [])
    .filter(r => r.kind === kind && !media.has(r.assetId)).map(r => r.assetId)))
  const valid = (id: string) => media.has(id) && !unavailable.has(id)
  const name = (id: string) => media.get(id)?.name || id
  const item = categories[kind] + '图'
  const busy = !report && !error

  useEffect(() => {
    const el = dialog.current!
    el.showModal()
    return () => el.close()
  }, [])
  useEffect(() => {
    if (all.current) all.current.indeterminate = scope.size > 0 && scope.size < rows.length
  }, [scope.size, rows.length])

  function choose(nextKind: Category, nextSource: string) {
    setKind(nextKind)
    setSource(nextSource)
    setTarget('')
    setConfirming(false)
    setNotice('')
  }
  function select(next: Set<string>) {
    setSelected(next)
    setConfirming(false)
    setNotice('')
  }
  function edit(action: 'bind' | 'remove' | 'replace') {
    const replace = action === 'replace'
    const ids = replace ? new Set(group.map(c => c.id)) : scope
    const next = editReferences(graph, ids, kind, source, action, target)
    if (next === graph) return
    const count = next.cards.filter((c, i) => c !== graph.cards[i]).length
    apply(next)
    setSteps(s => s + 1)
    setConfirming(false)
    if (replace) choose(kind, target)
    setNotice('已' + ({ bind: '关联', remove: '移除', replace: '替换' })[action] + ' ' + count + ' 镜的' + item)
    if (issuesOnly) setSelected(new Set())
  }
  function preview(id?: string) {
    if (!id) return <span className="jco-none">—</span>
    const asset = media.get(id)
    if (!asset || unavailable.has(id)) return <span className="jco-lost" title={name(id) + ' 不可用'}><ImageOff /></span>
    return <img src={asset.thumb || asset.url} alt={asset.name} title={asset.name} loading="lazy" />
  }

  return <dialog className="continuity" aria-label="连续性矩阵" ref={dialog} onCancel={close}>
    <header className="jco-header">
      <TableProperties /><h2>连续性矩阵</h2>
      <span>仅核对参考图和首尾帧的引用关系，不识别人脸或图像内容。</span>
      <button data-testid="continuity-undo" disabled={!canUndo || !steps} onClick={() => {
        undo(); setSteps(n => n - 1); setConfirming(false); setNotice('已撤销上一步')
      }}><Undo2 />撤销</button>
      <button data-testid="continuity-close" aria-label="关闭连续性矩阵" onClick={close}><X /></button>
    </header>
    <div className="jco-main">
      <div className="jco-matrix">
        <div className="jco-filters">
          <select aria-label="筛选场次" value={scene} onChange={e => { setScene(e.target.value); select(new Set()) }}>
            <option value="">全部场次 · {shots.length} 镜</option>
            {scenes.map((s, i) => <option key={s} value={i + 1}>{s || '未填场次'}</option>)}
          </select>
          <label><input type="checkbox" checked={issuesOnly} onChange={e => {
            setIssuesOnly(e.target.checked); select(new Set())
          }} />仅看疑点</label>
          <span role="status" className={error || report?.issues.length ? 'jco-warn' : ''}>
            {error || (report ? report.issues.length + ' 处疑点 · 版本 ' + report.rev : '正在检查…')}
          </span>
          <button title="重新检查" aria-label="重新检查" disabled={busy} onClick={refresh}><RefreshCw /></button>
        </div>
        <div className="jco-scroll">
          <table aria-label="镜头参考关系">
            <thead><tr>
              <th><input type="checkbox" ref={all} data-testid="continuity-all" aria-label="全选当前范围"
                checked={!!rows.length && scope.size === rows.length} disabled={!rows.length}
                onChange={e => select(new Set(e.target.checked ? rows.map(r => r.c.id) : []))} /></th>
              <th>镜头 / 场次</th>
              {kinds.map(k => <th key={k}>{categories[k]}</th>)}
              <th>首帧 → 尾帧</th><th>连续性疑点</th>
            </tr></thead>
            <tbody>{rows.map(({ c, order }) => <tr key={c.id} data-testid={'continuity-row-' + order}
              className={scope.has(c.id) ? 'jco-checked' : ''}>
              <td><input type="checkbox" checked={scope.has(c.id)} aria-label={'选择镜头 ' + order} onChange={e => {
                const next = new Set(scope)
                if (e.target.checked) next.add(c.id)
                else next.delete(c.id)
                select(next)
              }} /></td>
              <td><button className="jco-title" title={'定位镜头 · ' + c.title} onClick={() => openShot(c, false)}>
                <strong>{String(order).padStart(2, '0')}　{c.title || '未命名镜头'}</strong>
                <span>{c.scene || '未填场次'}</span>
              </button></td>
              {kinds.map(k => {
                const refs = c.references?.filter(r => r.kind === k) || []
                return <td key={k}><div className="jco-images">
                  {refs.length ? refs.map((r, i) => <button key={i} title={'选取' + categories[k] + '图 · ' + name(r.assetId)}
                    aria-pressed={k === kind && source === r.assetId} onClick={() => choose(k, r.assetId)}>
                    {preview(r.assetId)}
                  </button>) : <span className="jco-none">—</span>}
                </div></td>
              })}
              <td><button className="jco-frames" title="查看或编辑首尾帧" onClick={() => openShot(c, true)}>
                {preview(c.first)}<ArrowRight />{preview(c.last)}
              </button></td>
              <td>{issues.get(c.id)?.map((issue, i) => <button key={i} className="jco-issue"
                onClick={() => {
                  if (issue.kind && issue.assetId) { select(new Set([c.id])); choose(issue.kind, issue.assetId) }
                  else openShot(c, true)
                }}>{issue.message}{issue.kind && issue.assetId && <small>{name(issue.assetId)}</small>}</button>)
                || <span className="jco-none">{report ? <Check /> : '—'}</span>}</td>
            </tr>)}</tbody>
          </table>
          {!rows.length && <p>{busy ? '正在检查…' : error || '当前范围没有疑点'}</p>}
        </div>
      </div>
      <aside className="jco-actions">
        <h3>批量关联 <span>已选 {scope.size} 镜</span></h3>
        <div className="jco-tabs">{kinds.map(k => <button key={k} data-testid={'continuity-' + k}
          aria-pressed={kind === k} onClick={() => choose(k, '')}>{categories[k]}</button>)}</div>
        <label htmlFor="continuity-source">当前{item}</label>
        <div className="jco-select">
          {preview(source)}
          <select id="continuity-source" aria-label={'选择' + item} data-testid="continuity-asset" value={source} onChange={e => choose(kind, e.target.value)}>
            <option value="">选择项目图片</option>
            {images.map(a => <option key={a.id} value={a.id}>{!valid(a.id) && '不可用 · '}{a.name}</option>)}
            {[...lost].map(id => <option key={id} value={id}>缺失 · {id}</option>)}
          </select>
        </div>
        <div className="jco-pair">
          <button className="jb-action" data-testid="continuity-bind" disabled={!report || !valid(source) || scope.size === inside}
            onClick={() => edit('bind')}><Plus />绑定到所选</button>
          <button data-testid="continuity-remove" disabled={!report || !inside} onClick={() => edit('remove')}>从所选移除</button>
        </div>
        <p>{!images.length ? '请先在素材库添加图片。' : '点击矩阵中的参考图可直接选用。'}</p>
        <hr />
        <h3>全组替换</h3>
        <p>覆盖全部场次中使用这张{item}的 {group.length} 镜。保留其他引用和首尾帧。</p>
        <div className="jco-select">
          {preview(target)}
          <select aria-label="替换为" value={target} data-testid="continuity-replacement"
            onChange={e => { setTarget(e.target.value); setConfirming(false); setNotice('') }}>
            <option value="">替换为…</option>
            {images.filter(a => a.id !== source && valid(a.id)).map(a => <option key={a.id} value={a.id}>{a.name}</option>)}
          </select>
        </div>
        {confirming ? <div className="jco-pair">
          <button className="jb-action" data-testid="continuity-confirm" disabled={!report || !valid(target) || !group.length}
            onClick={() => edit('replace')}>确认替换 {group.length} 镜</button>
          <button onClick={() => setConfirming(false)}>取消</button>
        </div> : <button className="jco-replace" data-testid="continuity-replace" disabled={!report || !valid(target) || !group.length}
          onClick={() => { setConfirming(true); setNotice('') }}>全组替换</button>}
        <output>{notice}</output>
      </aside>
    </div>
  </dialog>
}
