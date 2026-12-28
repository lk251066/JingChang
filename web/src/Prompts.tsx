import { useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import {
  ArrowDownToLine, ArrowRight, ArrowUpRight, BetweenHorizontalEnd, Blocks, Braces, Check, ChevronDown,
  ChevronUp, CircleAlert, CircleCheck, Columns2, Copy, CopyPlus, Ellipsis, FilePenLine,
  FilePlus2, FileText, Film, History, Image, ImagePlay, Library, ListOrdered,
  Maximize2, Minimize2, PanelRightOpen, Plus, Save, Scissors, Search, Star, Trash2,
  Type, Undo2, Upload, Download, X,
} from 'lucide-react'
import type { Prompt, PromptsProps } from './types'
import {
  cardsFor, categories as fragmentGroups, compile, exchangeLimit, modes, parseTemplate,
  serialize, snapshot, starter, starterKit, uniqueName, loadRecipe,
} from './promptTemplates'
import type { Card, Exchange, Kit, Recipe, Setup, Shot } from './promptTemplates'
import './prompts.css'

const modeIcons = [Film, ImagePlay, BetweenHorizontalEnd, Image]
const defaultCategory = '我的提示词'

type Revision = { prompt: Prompt; at: number }
type LibraryState = {
  active: string
  drafts: Record<string, Prompt>
  bases: Record<string, Prompt>
  stars: string[]
  versions: Record<string, Revision[]>
  fontSize?: number
  kit?: Kit
}
type Popup = 'delete' | 'preview' | 'snippet' | 'reset' | 'conflict' | 'paragraphs' | 'cards' | 'kit' | 'element' | 'fields' | 'import' | Revision
type Drawer = 'library' | 'tools' | null

function newPrompt(text = '', title = '', category = defaultCategory): Prompt {
  // A LAN HTTP origin may not expose randomUUID.
  const id = crypto.randomUUID?.() ?? Array.from(crypto.getRandomValues(new Uint8Array(16)),
    n => n.toString(16).padStart(2, '0')).join('')
  return { id, title, category, text }
}
function equal(a: Prompt | undefined, b: Prompt) {
  return !!a && a.title === b.title && a.text === b.text && a.category === b.category
}
function readLibrary(key: string): LibraryState {
  const empty: LibraryState = { active: '', drafts: {}, bases: {}, stars: [], versions: {} }
  try {
    return { ...empty, ...JSON.parse(localStorage.getItem(key) || '{}') }
  } catch {
    return empty
  }
}
function revisionsOf(saved: Prompt | undefined, log: Revision[] = []) {
  if (!saved || equal(log.at(-1)?.prompt, saved)) return log
  return [...log, { prompt: saved, at: 0 }].slice(-30)
}
function versionTime(at: number) {
  if (at < 0) return '项目最新内容'
  return at ? new Date(at).toLocaleString('zh-CN', { hour12: false }) : '项目稿'
}

const count = (s: string) => Array.from(s).length
const number = (n: number) => n.toLocaleString('zh-CN')
const labelOf = (p: Prompt) => p.title.trim() || '未命名提示词'
const duplicate = (p: Prompt) =>
  newPrompt(p.text, Array.from(labelOf(p)).slice(0, 174).join('') + ' · 副本', p.category)

function preview(text: string, needle: string, length: number) {
  const found = needle ? text.toLowerCase().indexOf(needle) : -1
  if (found < 0) return text.trim().slice(0, length)
  const start = Math.max(0, found - 12)
  return <>{start > 0 && '…'}{text.slice(start, found)}
    <mark>{text.slice(found, found + Math.min(needle.length, length))}</mark>
    {text.slice(found + needle.length, found + needle.length + length)}</>
}

// A textarea has no per-paragraph offsets. Measure the prefix in the same layout
// only on explicit jumps, without moving the caret or wrapping each keystroke.
function reveal(field: HTMLTextAreaElement, start: number, end: number) {
  field.focus({ preventScroll: true })
  field.setSelectionRange(start, end)
  const probe = document.createElement('div')
  probe.className = 'pm-body pm-probe'
  probe.style.width = field.clientWidth + 'px'
  probe.textContent = field.value.slice(0, start) + '\u200b'
  field.parentElement!.appendChild(probe)
  field.scrollTop = Math.max(0, probe.offsetHeight - field.clientHeight * .28)
  probe.remove()
}

// Short drafts compare character by character. Group long scripts by clause to bound memory.
function diffText(before: string, after: string) {
  const char = before.length * after.length <= 1_000_000
  const split = (s: string) => char ? Array.from(s) : s.split(/(?<=[，。！？；、,.;!?\n])/u)
  const a = split(before), b = split(after)
  if ((a.length + 1) * (b.length + 1) > 1_000_000 || a.length > 8000 || b.length > 8000
      || (!char && Math.max(a.length, b.length) < 3)) {
    // Even a 100,000-character script with a single changed line has a useful diff.
    let from = 0, tail = 0
    const limit = Math.min(before.length, after.length)
    while (from < limit && before[from] === after[from]) from++
    while (tail < limit - from && before.at(-tail - 1) === after.at(-tail - 1)) tail++
    return [before, after].map(s => <>{s.slice(0, from)}
      {from < s.length - tail && <mark>{s.slice(from, s.length - tail)}</mark>}{s.slice(s.length - tail)}</>)
  }
  const grid = Array.from({ length: a.length + 1 }, () => new Uint32Array(b.length + 1))
  for (let i = a.length - 1; i >= 0; i--) {
    for (let j = b.length - 1; j >= 0; j--) {
      grid[i][j] = a[i] === b[j] ? grid[i + 1][j + 1] + 1 : Math.max(grid[i + 1][j], grid[i][j + 1])
    }
  }
  const old: ReactNode[] = [], next: ReactNode[] = []
  let i = 0, j = 0
  while (i < a.length || j < b.length) {
    const x = i, y = j
    while (i < a.length && j < b.length && a[i] === b[j]) { i++; j++ }
    if (x !== i) {
      const same = a.slice(x, i).join('')
      old.push(same)
      next.push(same)
      continue
    }
    while ((i < a.length || j < b.length) && a[i] !== b[j]) {
      if (j === b.length || (i < a.length && grid[i + 1][j] >= grid[i][j + 1])) i++
      else j++
    }
    if (x !== i) old.push(<mark key={x}>{a.slice(x, i).join('')}</mark>)
    if (y !== j) next.push(<mark key={y}>{b.slice(y, j).join('')}</mark>)
  }
  return [old, next]
}
function Comparison({ older, newer }: { older: Revision; newer: Prompt }) {
  const parts = useMemo(() => diffText(older.prompt.text, newer.text), [older.prompt.text, newer.text])
  const panels = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const frame = requestAnimationFrame(() => {
      panels.current?.querySelectorAll<HTMLElement>('section > div').forEach(panel => {
        const mark = panel.querySelector('mark')
        if (mark) panel.scrollTop = mark.offsetTop - 48
      })
    })
    return () => cancelAnimationFrame(frame)
  }, [parts])
  return <div ref={panels} className="pm-diff">
    {[older.prompt, newer].map((p, i) => <section key={i}>
      <small>{i ? '当前编辑稿' : versionTime(older.at)}</small>
      <strong>{p.title || '未命名提示词'} · {p.category}</strong>
      <div>{parts[i]}</div>
    </section>)}
  </div>
}
function Modal({ title, children, close, wide }: {
  title: string; children: ReactNode; close: () => void; wide?: boolean
}) {
  const element = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const dialog = element.current!
    dialog.showModal()
    dialog.querySelector<HTMLInputElement>('input')?.focus()
    return () => dialog.close()
  }, [])
  return <dialog ref={element} role="dialog" aria-label={title} className={wide ? 'pm-wide' : ''}
    onCancel={e => { e.preventDefault(); close() }}>
    <header><strong>{title}</strong><button className="pm-icon" aria-label="关闭" onClick={close}><X /></button></header>
    {children}
  </dialog>
}

export default function Prompts(props: PromptsProps) {
  return <Workspace key={props.projectId} {...props} />
}

function Workspace({ projectId, prompts, currentPrompt, toast, onSave, onDelete, onUse }: PromptsProps) {
  const key = 'jingchang.' + projectId + '.prompts'
  const [library, setLibrary] = useState(() => readLibrary(key))
  const [blank] = useState(() => newPrompt())
  const [storageError, setStorageError] = useState(false)
  const [busy, setBusy] = useState(false)
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState('')
  const [scope, setScope] = useState<'all' | 'star' | 'draft'>('all')
  const [more, setMore] = useState(false)
  const [finding, setFinding] = useState(false)
  const [find, setFind] = useState('')
  const [kit, setKit] = useState<Kit>(() => library.kit ?? starterKit())
  const [previous, setPrevious] = useState<Setup | null>(null)
  const [cardSearch, setCardSearch] = useState('')
  const [cardGroup, setCardGroup] = useState('')
  const [recipeName, setRecipeName] = useState('')
  const [kitError, setKitError] = useState('')
  const [removeRecipe, setRemoveRecipe] = useState('')
  const [incoming, setIncoming] = useState<Exchange | null>(null)
  const [replaceCard, setReplaceCard] = useState('')
  const uploadTemplate = useRef<HTMLInputElement>(null)
  const [failure, setFailure] = useState('')
  const [undoInsert, setUndoInsert] = useState<Prompt | null>(null)
  const root = useRef<HTMLDivElement>(null)
  const tools = useRef<HTMLDivElement>(null)
  const search = useRef<HTMLInputElement>(null)
  const finder = useRef<HTMLInputElement>(null)
  const menu = useRef<HTMLDivElement>(null)
  const [history, setHistory] = useState(false)
  const [focus, setFocus] = useState(false)
  const [drawer, setDrawer] = useState<Drawer>(null)
  const [popup, setPopup] = useState<Popup | null>(null)
  const [snippet, setSnippet] = useState<Prompt | null>(null)
  const [selection, setSelection] = useState<{ id: string; start: number; end: number }>()
  const body = useRef<HTMLTextAreaElement>(null)
  const title = useRef<HTMLInputElement>(null)
  const list = useRef<HTMLDivElement>(null)
  const { drafts, active, stars, versions, bases } = library
  useEffect(() => {
    try {
      localStorage.setItem(key, JSON.stringify({ ...library, kit }))
      setStorageError(false)
    } catch {
      setStorageError(true)
    }
  }, [key, library, kit])

  const saved = useMemo(() => new Map(prompts.map(p => [p.id, p])), [prompts])
  const items = useMemo(() => [
    ...Object.values(drafts).filter(p => !saved.has(p.id)).reverse(),
    ...prompts.map(p => drafts[p.id] || p),
  ], [saved, prompts, drafts])
  // Creating the very first project element must not turn the blank editor into that element.
  const current = items.find(p => p.id === active) || (active === blank.id ? blank : items[0]) || blank
  const original = saved.get(current.id)
  const dirty = !equal(original, current)
  const base = bases[current.id]
  const conflict = dirty && base && !equal(original, base)
  const revisions = revisionsOf(original, versions[current.id])
  const categories = [...new Set([defaultCategory, '镜头', '分镜', ...modes,
    ...fragmentGroups, ...items.map(p => p.category)])]
  const needle = query.trim().toLowerCase()
  const filtering = scope !== 'all' || !!filter || !!needle
  const filtered = useMemo(() => items.filter(p =>
    (scope === 'all' || (scope === 'star' ? stars.includes(p.id) : !equal(saved.get(p.id), p)))
    && (!filter || p.category === filter)
    && (!needle || p.title.toLowerCase().includes(needle) || p.text.toLowerCase().includes(needle))),
  [items, saved, scope, stars, filter, needle])
  const selected = selection?.id === current.id ? current.text.slice(selection.start, selection.end).trim() : ''
  const activeText = selected || current.text
  const characters = useMemo(() => count(current.text), [current.text])
  const paragraphs = useMemo(() => Array.from(current.text.matchAll(/[^\n]+/gu))
    .filter(m => m[0].trim()).map(m => ({ start: m.index!, end: m.index! + m[0].length,
      label: m[0].trim().slice(0, 115) })), [current.text])
  const matches = useMemo(() => {
    const q = find.trim().toLowerCase()
    const found: number[] = []
    if (q) {
      const text = current.text.toLowerCase()
      for (let i = text.indexOf(q); i >= 0; i = text.indexOf(q, i + q.length)) found.push(i)
    }
    return found
  }, [current.text, find])
  const hit = selection && selected.toLowerCase() === find.trim().toLowerCase()
    ? matches.indexOf(selection.start) : -1
  const lengthError = count(current.title.trim()) > 180 ? '标题不能超过 180 字'
    : characters > 100000 ? '正文超过 10 万字，请拆分保存' : ''
  const fontSize = library.fontSize ?? 16
  const { setup, recipes, local } = kit
  const { mode, picked, snippetsOnly: only } = setup
  const shot = setup.shots[mode]
  const cards = useMemo(() => cardsFor(prompts, local), [prompts, local])
  const output = useMemo(() => compile(setup, cards), [setup, cards])
  const { combined: composed, variables, errors, missingIds } = output
  const problem = errors.length > 0
  const matchingCards = cards.filter(c => {
    if (cardGroup && c.category !== cardGroup) return false
    const q = cardSearch.trim().toLowerCase()
    return !q || c.title.toLowerCase().includes(q) || c.text.toLowerCase().includes(q)
  })
  const recipe = snapshot(setup, uniqueName(recipeName || modes[mode], recipes), variables)
  const defaultShot = starter(mode)
  const selectedCard = cards.find(c => c.id === replaceCard)

  useEffect(() => {
    setPopup(null)
    setMore(false)
    setSelection(undefined)
    setFinding(false)
    setFind('')
    setFailure('')
    setUndoInsert(null)
    if (current !== blank && current.id !== active) setLibrary(prev => ({ ...prev, active: current.id }))
  }, [current.id, active, blank])

  useEffect(() => { list.current?.scrollTo(0, 0) }, [scope, filter, needle])
  useEffect(() => { tools.current?.scrollTo(0, 0) }, [history])
  useEffect(() => {
    if (!more) return
    function outside(e: Event) {
      if (!menu.current?.contains(e.target as Node)) setMore(false)
    }
    document.addEventListener('pointerdown', outside)
    document.addEventListener('focusin', outside)
    return () => {
      document.removeEventListener('pointerdown', outside)
      document.removeEventListener('focusin', outside)
    }
  }, [more])

  function showLibrary() {
    setFocus(false)
    setMore(false)
    setDrawer((root.current?.clientWidth ?? 0) <= 720 ? 'library' : null)
    requestAnimationFrame(() => { search.current?.focus(); search.current?.select() })
  }
  function showFind(initial = '') {
    setDrawer(null)
    setMore(false)
    setFinding(true)
    setFind(initial)
    requestAnimationFrame(() => { finder.current?.focus(); finder.current?.select() })
  }
  function closeFind() {
    setFinding(false)
    setFind('')
    body.current?.focus()
  }
  useEffect(() => {
    // Let the browser handle shortcuts in other dialogs, including the app's global settings.
    function shortcuts(e: KeyboardEvent) {
      if (e.defaultPrevented || e.isComposing || popup || document.querySelector('dialog[open], [role="dialog"]')) return
      const key = e.key.toLowerCase()
      const command = e.metaKey || e.ctrlKey
      if (command && key === 'f') {
        e.preventDefault()
        showFind(selected.length < 200 && !selected.includes('\n') ? selected || find : find)
      } else if (key === '/' && (command ||
        !(e.target as HTMLElement)?.closest('input, textarea, select, [contenteditable]'))) {
        e.preventDefault()
        showLibrary()
      }
    }
    window.addEventListener('keydown', shortcuts)
    return () => window.removeEventListener('keydown', shortcuts)
  }, [popup, selected, find])

  function jump(start: number, end: number) {
    setDrawer(null)
    setPopup(null)
    setSelection({ id: current.id, start, end })
    requestAnimationFrame(() => {
      if (body.current?.dataset.id === current.id) reveal(body.current, start, end)
    })
  }
  function nextMatch(backwards = false) {
    if (!matches.length) return
    const n = hit < 0 ? (backwards ? matches.length - 1 : 0) : (hit + matches.length + (backwards ? -1 : 1)) % matches.length
    jump(matches[n], matches[n] + find.trim().length)
  }
  function toggleFocus() {
    setDrawer(null)
    setFocus(!focus)
  }

  function edit(changes: Partial<Prompt>) {
    const p = { ...current, ...changes, id: current.id }
    setFailure('')
    setUndoInsert(null)
    setLibrary(prev => {
      const next = { ...prev.drafts, [p.id]: p }
      const bases = { ...prev.bases }
      if (equal(original, p)) {
        delete next[p.id]
        delete bases[p.id]
      } else if (original && (!prev.drafts[p.id] || !dirty)) {
        bases[p.id] = original
      }
      return { ...prev, active: p.id, drafts: next, bases }
    })
  }
  function clearFilters() {
    setQuery(''); setFilter(''); setScope('all')
  }
  function openPrompt(p: Prompt, create = false) {
    if (busy) return
    setLibrary(prev => ({ ...prev, active: p.id,
      drafts: create ? { ...prev.drafts, [p.id]: p } : prev.drafts }))
    setSelection(undefined)
    setPopup(null)
    setMore(false)
    setDrawer(null)
    setFailure('')
    if (!create && needle) {
      const index = p.text.toLowerCase().indexOf(needle)
      if (index >= 0) requestAnimationFrame(() => {
        if (body.current?.dataset.id === p.id) reveal(body.current, index, index)
      })
    }
    if (create) {
      clearFilters()
      list.current?.scrollTo(0, 0)
      requestAnimationFrame(() => title.current?.select())
    }
  }
  function toggleStar(id: string) {
    setLibrary(prev => ({ ...prev, stars: prev.stars.includes(id)
      ? prev.stars.filter(s => s !== id) : [...prev.stars, id] }))
  }
  async function save(p: Prompt, isSnippet = false, confirmed = false) {
    if (busy || !p.text.trim()) return
    if (conflict && !confirmed && !isSnippet) {
      setPopup('conflict')
      return
    }
    const doc = { ...p, title: p.title.trim() || Array.from(p.text.trim().split('\n')[0]).slice(0, 22).join('') }
    if (Array.from(doc.title).length > 180 || Array.from(doc.text).length > 100000) {
      const limit = '标题最多 180 字，正文最多 100000 字'
      if (isSnippet) setKitError(limit)
      toast(limit)
      return
    }
    setBusy(true)
    setFailure('')
    setKitError('')
    try {
      await onSave(doc)
      setLibrary(prev => {
        const log = revisionsOf(saved.get(doc.id), revisionsOf(prev.bases[doc.id], prev.versions[doc.id]))
        const next = { ...prev.drafts }
        const bases = { ...prev.bases }
        delete next[doc.id]
        delete bases[doc.id]
        return { ...prev, drafts: next, bases, active: isSnippet ? current.id : doc.id,
          versions: { ...prev.versions, [doc.id]: [...log, { prompt: doc, at: Date.now() }].slice(-30) } }
      })
      if (isSnippet) {
        const id = 'custom-' + doc.id
        if (popup === 'element') {
          // A preset or imported element is immutable. Only the live shot gets the new copy.
          setKit(prev => {
            const setup = prev.setup
            const picked = setup.picked.includes(replaceCard)
              ? setup.picked.map(key => key === replaceCard ? id : key)
              : [...setup.picked, id]
            return { ...prev, setup: { ...setup, picked } }
          })
        }
        setReplaceCard('')
      }
      setPopup(null)
      toast(isSnippet ? (popup === 'element' ? '设定已保存并加入当前镜头' : '已存入项目设定库') : '提示词已保存到项目')
    } catch (err) {
      const message = err instanceof Error ? err.message : '保存失败，请重试'
      if (isSnippet) setKitError(message)
      else setFailure(message)
      toast(message)
    } finally { setBusy(false) }
  }
  async function remove(reset: boolean) {
    if (busy) return
    setBusy(true)
    try {
      const id = current.id
      if (original && !reset) await onDelete(id)
      setLibrary(prev => {
        const next = { ...prev.drafts }, log = { ...prev.versions }, bases = { ...prev.bases }
        delete next[id]
        delete bases[id]
        if (reset) return { ...prev, drafts: next, bases }
        delete log[id]
        return { ...prev, active: '', stars: prev.stars.filter(s => s !== id), drafts: next, bases, versions: log }
      })
      setPopup(null)
      setSelection(undefined)
      toast(reset ? '已恢复保存的内容' : '已移除提示词')
    } catch (err) {
      toast(err instanceof Error ? err.message : '删除失败')
    } finally { setBusy(false) }
  }
  function insert() {
    if (!composed || busy || problem) return
    const pos = selection?.id === current.id ? selection.end : current.text.length
    const left = current.text.slice(0, pos), right = current.text.slice(pos)
    const leading = left && !left.endsWith('\n') ? '\n\n' : ''
    const ending = right && !right.startsWith('\n') ? '\n\n' : ''
    const addition = leading + composed + ending
    if (count(current.text) + count(addition) > 100000) {
      setKitError('插入后正文超过 10 万字，请新建提示词')
      setPopup('preview')
      return
    }
    edit({ text: left + addition + right })
    setUndoInsert(current)
    jump(pos + addition.length, pos + addition.length)
  }
  async function copy(text: string, region?: string) {
    try {
      await navigator.clipboard.writeText(text)
      toast('已复制到剪贴板')
    } catch {
      const historical = root.current?.querySelector<HTMLElement>(region ?? '.pm-diff section:first-child > div')
      if (historical) {
        const range = document.createRange()
        range.selectNodeContents(historical)
        const selected = window.getSelection()
        selected?.removeAllRanges()
        selected?.addRange(range)
      } else if (selection && selected && text === selected) jump(selection.start, selection.end)
      else body.current?.select()
      toast('已选中文字，请按 Ctrl+C 复制')
    }
  }
  function apply(text: string) {
    if (!text.trim() || busy) return
    if (count(text) > 60000) {
      toast('生成工坊最多接收 6 万字，请选中需要的段落再套用')
      return
    }
    onUse(text)
  }
  function updateSetup(changes: Partial<Setup>) {
    setKit(prev => ({ ...prev, setup: { ...prev.setup, ...changes } }))
    setKitError('')
  }
  function updateShot(changes: Partial<Shot>) {
    updateSetup({ shots: setup.shots.map((s, i) => i === mode ? { ...s, ...changes } : s) })
  }
  function toggleCard(id: string) {
    updateSetup({ picked: picked.includes(id) ? picked.filter(key => key !== id) : [...picked, id] })
  }
  function openCards() {
    setCardGroup('')
    setCardSearch('')
    setKitError('')
    setPopup('cards')
  }
  function openKit() {
    setRecipeName('')
    setKitError('')
    setRemoveRecipe('')
    setPopup('kit')
  }
  function openElement(card?: Card) {
    setReplaceCard(card?.id ?? '')
    setSnippet(newPrompt(card?.text ?? '', card?.title ?? '', card?.category ?? (cardGroup || '角色')))
    setKitError('')
    setPopup('element')
  }
  function commitKit(next: Kit, message: string) {
    // Keep the dialog open on quota failure. An import must never replace the live composition.
    try {
      localStorage.setItem(key, JSON.stringify({ ...library, kit: next }))
    } catch {
      setKitError('本机存储不足，未写入。请导出模板后再整理本机数据。')
      return
    }
    setKit(next)
    setPopup(null)
    setIncoming(null)
    setKitError('')
    setRemoveRecipe('')
    toast(message)
  }
  function loadTemplate(item: Recipe) {
    setPrevious(setup)
    setKit({ ...kit, setup: loadRecipe(setup, item) })
    setKitError('')
    setPopup(null)
    tools.current?.scrollTo(0, 0)
  }
  function downloadTemplate() {
    try {
      const data = serialize(recipe, cards)
      const url = URL.createObjectURL(new Blob([data], { type: 'application/json' }))
      const anchor = document.createElement('a')
      anchor.href = url
      anchor.download = recipe.name.replace(/[^\p{L}\p{N} _-]/gu, '_') + '.prompt.json'
      anchor.click()
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
      setKitError('')
    } catch (e) {
      setKitError(e instanceof Error ? e.message : '导出失败，请检查模板内容')
    }
  }
  async function inspectTemplate(file: File) {
    try {
      if (file.size > exchangeLimit) throw new Error('文件超过 1 MB，请导入单个 JSON 模板')
      const data = parseTemplate(await file.text())
      setIncoming(data)
      setKitError('')
      setPopup(prev => prev === 'kit' ? 'import' : prev)
    } catch (e) {
      setKitError(e instanceof Error ? e.message : '无法打开模板文件')
    }
  }
  function importCopy(data: Exchange) {
    const { mode, positive, negative, values, combine, snippetsOnly, elements } = data
    const imported = elements.map<Card>(c => ({
      ...newPrompt(c.text, c.title, c.category), source: '导入',
    }))
    const name = uniqueName(data.name, recipes)
    const next = { mode, name, positive, negative, values, combine, snippetsOnly, picked: imported.map(c => c.id) }
    commitKit({ ...kit, recipes: [next, ...recipes], local: [...local, ...imported] }, '已在本机添加「' + name + '」，从模板库载入即可使用')
  }
  function fields(names: string[]) {
    return names.map(name => <label className="pm-field" key={name}>
      <span title={name}>{name}</span>
      <input aria-label={'变量 ' + name} aria-invalid={output.missing.has(name)}
        maxLength={2000} placeholder="待填写" value={Object.hasOwn(shot.values, name) ? shot.values[name] : ''}
        onChange={e => updateShot({ values: { ...shot.values, [name]: e.target.value } })} />
    </label>)
  }
  function selectResult(index: number) {
    const results = list.current?.querySelectorAll<HTMLButtonElement>('.pm-pick')
    if (!results?.length) return
    if (index < 0) search.current?.focus()
    else results[Math.min(index, results.length - 1)].focus()
  }
  const insertName = selection?.id !== current.id ? '追加到正文' : selected ? '插入选区后' : '插入光标处'

  return <div ref={root} className={'jc-pm' + (focus ? ' pm-focus' : '')} onKeyDown={e => {
    if (e.nativeEvent.isComposing || popup) return
    const control = e.ctrlKey || e.metaKey
    if (e.key === 'Escape') {
      if (more) setMore(false)
      else if (drawer) setDrawer(null)
      else if (finding) closeFind()
      else setFocus(false)
    }
    if (control && e.key.toLowerCase() === 's') {
      e.preventDefault()
      if (dirty && !busy) {
        if (!current.text.trim()) toast('填写正文后才能保存')
        else void save(current)
      }
    } else if (control && e.key === 'Enter' && (e.target === body.current || e.target === title.current)) {
      e.preventDefault()
      apply(activeText)
    } else if (finding && (e.key === 'F3' || (e.key === 'Enter' && e.target === body.current && hit >= 0))) {
      e.preventDefault()
      nextMatch(e.shiftKey)
    }
  }}>
    <div className="pm-frame">
    {drawer && <button className={'pm-shade pm-shade-' + drawer} aria-label="收起侧栏" onClick={() => setDrawer(null)} />}
    <aside className={'pm-library' + (drawer === 'library' ? ' pm-open' : '')} aria-label="项目提示词库">
      <div className="pm-head">
        <h2><Library />提示词库<small aria-live="polite">{filtering ? filtered.length + '/' : ''}{items.length}</small></h2>
        <button className="pm-btn pm-new" disabled={busy} onClick={() => openPrompt(newPrompt(), true)}>
          <Plus />新建
        </button>
        <button className="pm-icon pm-close" aria-label="收起项目库" onClick={() => setDrawer(null)}><X /></button>
      </div>
      <div className="pm-filters">
        <div className="pm-search">
          <Search />
          <input type="search" ref={search} aria-label="搜索项目提示词" placeholder="搜索标题或正文"
            aria-keyshortcuts="Control+/ Meta+/ /" value={query} onChange={e => setQuery(e.target.value)}
            onKeyDown={e => {
              if (e.nativeEvent.isComposing) return
              if (e.key === 'ArrowDown') { e.preventDefault(); selectResult(0) }
              if (e.key === 'Enter' && filtered.length) {
                e.preventDefault()
                if (e.ctrlKey || e.metaKey) apply(filtered[0].text)
                else openPrompt(filtered[0])
              }
              if (e.key === 'Escape' && query) { e.stopPropagation(); e.preventDefault(); setQuery('') }
            }} />
          {query ? <button className="pm-icon" aria-label="清除搜索" onClick={() => {
            setQuery(''); search.current?.focus()
          }}><X /></button> : <kbd title="Ctrl + /">/</kbd>}
        </div>
        <div className="pm-filter-row">
          <label className="pm-dropdown"><select aria-label="按分类筛选" value={filter} onChange={e => setFilter(e.target.value)}>
            <option value="">全部分类</option>
            {[...new Set([filter, ...items.map(p => p.category)].filter(Boolean))].map(c => <option key={c}>{c}</option>)}
          </select><ChevronDown /></label>
          <button aria-pressed={scope === 'star'} title="只看收藏"
            onClick={() => setScope(scope === 'star' ? 'all' : 'star')}><Star />收藏</button>
          <button aria-pressed={scope === 'draft'} title="只看本机草稿"
            onClick={() => setScope(scope === 'draft' ? 'all' : 'draft')}><FilePenLine />草稿</button>
        </div>
      </div>
      <div ref={list} className="pm-list">
        {!filtered.length && <div className="pm-empty">
          {items.length ? <Search /> : <FileText />}
          <strong>{!items.length ? '还没有提示词' : scope === 'star' && !filter && !needle
            ? '还没有收藏' : scope === 'draft' && !filter && !needle ? '没有未保存的草稿' : '没有匹配的提示词'}</strong>
          {items.length ? <button className="pm-btn" onClick={clearFilters}>清除筛选</button>
            : <small>直接在编辑区写下第一条提示词</small>}
        </div>}
        {filtered.map((p, i) => {
          const favorite = stars.includes(p.id)
          const isDraft = !equal(saved.get(p.id), p)
          return <div className={'pm-item' + (current.id === p.id ? ' pm-current' : '')} key={p.id}>
            <button className="pm-pick" onClick={() => openPrompt(p)} title={labelOf(p)} disabled={busy}
              onKeyDown={e => {
                if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
                  e.preventDefault(); selectResult(i + (e.key === 'ArrowDown' ? 1 : -1))
                } else if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
                  e.stopPropagation(); e.preventDefault(); apply(p.text)
                }
              }} aria-current={current.id === p.id ? 'true' : undefined}>
              <strong>{preview(labelOf(p), needle, 180)}</strong>
              <span>{preview(p.text, needle, 100) || '空白草稿'}</span>
              <small><b>{p.category}</b>{isDraft && <em>草稿</em>}
                <span>{number(count(p.text))} 字</span></small>
            </button>
            <button className="pm-icon pm-star" aria-pressed={favorite}
              title={favorite ? '取消收藏' : '收藏提示词'} aria-label={favorite ? '取消收藏' : '收藏提示词'}
              onClick={() => toggleStar(p.id)}><Star /></button>
            <button className="pm-icon pm-quick" onClick={() => apply(p.text)} disabled={busy || !p.text.trim()}
              title="直接套用到生成工坊" aria-label={'套用' + labelOf(p)}><ArrowUpRight /></button>
          </div>
        })}
      </div>
      <div className="pm-bottom">
        <button className="pm-btn pm-import" disabled={!currentPrompt.trim() || busy}
          title={currentPrompt.trim() ? '以生成工坊中的提示词新建草稿' : '生成工坊中还没有提示词'}
          onClick={() => openPrompt(newPrompt(currentPrompt, '生成工坊草稿'), true)}><ArrowDownToLine />从生成工坊导入</button>
      </div>
    </aside>
    <section className="pm-editor" aria-label="提示词编辑器">
      <div className="pm-head">
        <button className="pm-icon pm-show-library" aria-label="打开项目库" onClick={showLibrary}><Library /></button>
        <label className="pm-dropdown"><select aria-label="提示词分类" value={current.category} disabled={busy}
          onChange={e => edit({ category: e.target.value })}>
          {categories.map(c => <option key={c}>{c}</option>)}
        </select><ChevronDown /></label>
        <span className={'pm-saved' + (dirty ? ' pm-dirty' : '')} role="status">{busy ? '处理中…' : dirty
          ? <><i />{storageError ? '未保存' : current === blank ? '新草稿' : '本机草稿'}</>
          : <><CircleCheck />已保存</>}</span>
        <div className="pm-controls">
          <button className="pm-icon" title="查找正文 (Ctrl+F)" aria-label="查找正文" aria-pressed={finding}
            onClick={() => finding ? closeFind() : showFind(selected.length < 200 && !selected.includes('\n') ? selected : '')}>
            <Search /></button>
          <button className="pm-icon" title={'调整字号 · 当前 ' + fontSize + 'px'} aria-label="调整正文字号"
            onClick={() => setLibrary(prev => ({ ...prev, fontSize: fontSize === 16 ? 18 : fontSize === 18 ? 14 : 16 }))}>
            <Type /></button>
          <button className="pm-icon" title={focus ? '退出专注编辑' : '专注编辑'} aria-label={focus ? '退出专注编辑' : '专注编辑'}
            aria-pressed={focus} onClick={toggleFocus}>{focus ? <Minimize2 /> : <Maximize2 />}</button>
          <div className="pm-overflow" ref={menu}>
            <button className="pm-icon" aria-label="更多操作" aria-expanded={more} title="更多操作" onClick={() => setMore(!more)}>
              <Ellipsis /></button>
            {more && <div className="pm-menu">
              <button disabled={busy || !current.text.trim()} onClick={() => openPrompt(duplicate(current), true)}>
                <CopyPlus />新建副本</button>
              <button disabled={busy || !activeText.trim() || !currentPrompt.trim()}
                onClick={() => apply(currentPrompt.trimEnd() + '\n\n' + activeText)}><Plus />追加到生成工坊</button>
              <button disabled={!dirty || !original || busy} onClick={() => { setMore(false); setPopup('reset') }}>
                <Undo2 />放弃草稿</button>
              <button className="pm-trash" disabled={busy || current === blank} onClick={() => { setMore(false); setPopup('delete') }}>
                <Trash2 />删除提示词</button>
            </div>}
          </div>
          <button className="pm-icon pm-show-tools" aria-label="打开模板和历史版本" onClick={() => setDrawer('tools')}><PanelRightOpen /></button>
        </div>
      </div>
      {storageError && <p className="pm-warning" role="alert"><CircleAlert />本机无法保存草稿与历史，请及时保存到项目。</p>}
      {conflict && <p role="status" className="pm-warning"><CircleAlert />
        {original ? '项目内容已更新，正在编辑本机草稿。' : '项目稿已删除，本机草稿仍保留。'}
        <button onClick={() => setPopup('conflict')}>{original ? '对比内容' : '处理草稿'}</button>
      </p>}
      {(failure || lengthError) && <p role="alert" className="pm-warning pm-failure"><CircleAlert />
        {lengthError || failure}{!lengthError && <button onClick={() => save(current)}>重新保存</button>}
      </p>}
      {finding && <div className="pm-find" onKeyDown={e => {
        if (e.key === 'Enter' && e.target === finder.current && !e.nativeEvent.isComposing) {
          e.preventDefault(); e.stopPropagation(); nextMatch(e.shiftKey)
        }
      }}>
        <Search />
        <input ref={finder} value={find} aria-label="在正文中查找" placeholder="查找正文，按回车定位" onChange={e => setFind(e.target.value)} />
        {find.trim() && <small role="status">{!matches.length ? '未找到' : hit < 0 ? matches.length + ' 处' : (hit + 1) + ' / ' + matches.length}</small>}
        <button className="pm-icon" disabled={!matches.length} title="上一处" aria-label="上一处" onClick={() => nextMatch(true)}><ChevronUp /></button>
        <button className="pm-icon" disabled={!matches.length} title="下一处" aria-label="下一处" onClick={() => nextMatch()}><ChevronDown /></button>
        <button className="pm-icon" aria-label="关闭查找" onClick={closeFind}><X /></button>
      </div>}
      <div className={'pm-paper pm-font-' + fontSize}>
        <input key={'title-' + current.id} ref={title} className="pm-title" aria-label="提示词标题" placeholder="未命名提示词"
          value={current.title} readOnly={busy} onChange={e => edit({ title: e.target.value })} />
        <div className="pm-stats">
          <span>{number(characters)} 字</span><i />
          <button disabled={!paragraphs.length} title="跳转并选中段落" aria-label="段落导航" onClick={() => setPopup('paragraphs')}>
            <ListOrdered />{paragraphs.length} 段<ChevronDown />
          </button>
          {selected ? <button className="pm-snippet-action" disabled={busy}
            onClick={() => { setKitError(''); setSnippet(newPrompt(selected, '', '片段')); setPopup('snippet') }}>
            <Scissors />选中 {number(count(selected))} 字 · 存为片段
          </button> : undoInsert && dirty ? <button className="pm-snippet-action" disabled={busy}
            onClick={() => { edit(undoInsert); setSelection(undefined) }}><Undo2 />撤销插入</button>
            : <small>选中文字可存为片段</small>}
        </div>
        <textarea key={current.id} data-id={current.id} ref={body} className="pm-body" aria-label="提示词正文" readOnly={busy}
          spellCheck={false} value={current.text} placeholder="写下主体、动作和画面，或从模板组合开始…"
          onChange={e => edit({ text: e.target.value })}
          onSelect={e => {
            const start = e.currentTarget.selectionStart, end = e.currentTarget.selectionEnd
            setSelection(prev => prev?.id === current.id && prev.start === start && prev.end === end
              ? prev : { id: current.id, start, end })
          }} />
      </div>
      <div className="pm-footer">
        <button className="pm-btn pm-copy" onClick={() => copy(activeText)} disabled={!activeText.trim()}
          aria-label={selected ? '复制选区' : '复制正文'} title={selected ? '复制选区' : '复制正文'}>
          <Copy /><span>{selected ? '复制选区' : '复制'}</span></button>
        <button className="pm-btn pm-save" onClick={() => save(current)} disabled={busy || !dirty || !current.text.trim() || !!lengthError}
          title="保存到当前项目 (Ctrl+S)"><Save />保存<kbd>Ctrl S</kbd></button>
        <button className="pm-btn pm-action" disabled={busy || !activeText.trim()} onClick={() => apply(activeText)}
          title="将提示词填入生成工坊 (Ctrl+Enter)">
          {selected ? '套用选区' : '带到生成工坊'}<ArrowRight /></button>
      </div>
    </section>
    <aside className={'pm-tools' + (drawer === 'tools' ? ' pm-open' : '')} aria-label="模板与版本">
      <div className="pm-head">
        <button className={history ? '' : 'pm-active'} aria-pressed={!history} onClick={() => setHistory(false)}><Blocks />镜头模板</button>
        <button className={history ? 'pm-active' : ''} aria-pressed={history} onClick={() => setHistory(true)}><History />版本历史</button>
        <button className="pm-icon pm-close" aria-label="收起工具" onClick={() => setDrawer(null)}><X /></button>
      </div>
      {history ? <div ref={tools} className="pm-scroll pm-log">
        <small>本机保留最近 30 个版本</small>
        {!revisions.length && <div className="pm-empty"><History />保存到项目后，可在这里对比版本</div>}
        {[...revisions].reverse().map((v, i) => <article key={v.at + '-' + i}>
          <div className="pm-row"><strong>{versionTime(v.at)}</strong>
            {i === 0 && <small>最近保存</small>}
          </div>
          <span>{v.prompt.title}</span>
          <p>{v.prompt.text.slice(0, 160)}</p>
          <div className="pm-row">
            <small>{number(count(v.prompt.text))} 字</small>
            <button className="pm-btn" disabled={equal(v.prompt, current) || busy} onClick={() => setPopup(v)}>
              <Columns2 />{equal(v.prompt, current) ? '内容相同' : '对比与还原'}
            </button>
          </div>
        </article>)}
      </div> : <>
        <div className="pm-scroll" ref={tools}>
          <div className="pm-modes">
            {modes.map((name, i) => {
              const Icon = modeIcons[i]
              return <button key={name} aria-pressed={mode === i && !only}
                onClick={() => updateSetup({ mode: i, snippetsOnly: false })}><Icon />{name}</button>
            })}
          </div>
          <div className="pm-row pm-templates">
            <button title="存为模板、载入或交换 JSON" onClick={openKit}>
              <Library />模板库{recipes.length ? ' · ' + recipes.length : ''}<ChevronDown />
            </button>
            {previous && <button title="撤销上一次载入或重置" onClick={() => {
              updateSetup(previous); setPrevious(null)
            }}><Undo2 />撤销载入</button>}
            <button onClick={() => setPopup('fields')} title="查看变量写法或填写全部变量"><Braces />变量</button>
          </div>
          {!only && <>
            <div className="pm-row pm-label pm-positive"><label htmlFor="pm-direction">正向提示</label>
              <button disabled={shot.positive === defaultShot.positive && shot.negative === defaultShot.negative &&
                JSON.stringify(shot.values) === JSON.stringify(defaultShot.values)}
                onClick={() => { setPrevious(setup); updateShot(defaultShot) }}><Undo2 />重置</button>
            </div>
            <textarea id="pm-direction" value={shot.positive} spellCheck={false}
              placeholder="描述镜头，用 {{变量名}} 标出变化的部分" onChange={e => updateShot({ positive: e.target.value })} />
            <details className="pm-negative">
              <summary><span>反向提示</span><small>{shot.negative.trim() || '可选'}</small><ChevronDown /></summary>
              <textarea aria-label="反向提示" value={shot.negative} spellCheck={false} placeholder="写出想避免的情况，可用变量"
                onChange={e => updateShot({ negative: e.target.value })} />
            </details>
          </>}
          {!!variables.length && <div className="pm-fields">
            {fields(variables.slice(0, 2))}
            {variables.length > 2 && <button className="pm-link" onClick={() => setPopup('fields')}>查看全部 {variables.length} 个变量</button>}
          </div>}
          <div className="pm-row pm-label pm-blocks">
            <strong>跨镜头设定 <small>{output.picked.length} 已选</small></strong>
            <button title="复用项目角色、场景、道具等设定" onClick={openCards}><Plus />选设定</button>
          </div>
          <div className="pm-chosen">
            {output.picked.map(card => <button key={card.id} title={card.text + '\n点击取消选择'}
              aria-label={'移除' + card.title} onClick={() => toggleCard(card.id)}>
              <small>{card.category}</small><span>{card.title}</span><X /></button>)}
            {!picked.length && <button className="pm-placeholder" onClick={openCards}>添加角色、场景或道具</button>}
          </div>
          <div className="pm-row pm-options">
            <label><input type="checkbox" checked={only} onChange={e => updateSetup({ snippetsOnly: e.target.checked })} />仅用设定</label>
            <small>{number(count(composed))} 字</small>
          </div>
          {problem && <div role="alert"><button className="pm-problem" onClick={() => missingIds.length ? openCards() : setPopup('fields')}>
            <CircleAlert />{errors[0]}</button></div>}
        </div>
        <div className="pm-bottom pm-row">
          <button className="pm-btn" disabled={busy} onClick={() => {
            setKitError(''); setPopup('preview')
          }}>预览组合</button>
          <button className="pm-btn pm-add" disabled={problem || busy} onClick={insert}>
            <Plus />{insertName}</button>
        </div>
      </>}
    </aside>
    </div>
    {popup === 'paragraphs' && <Modal title={'段落导航 · ' + paragraphs.length + ' 段'} close={() => setPopup(null)}>
      <div className="pm-paragraphs">
        {paragraphs.map((p, i) => <button key={p.start} onClick={() => jump(p.start, p.end)}>
          <small>{String(i + 1).padStart(2, '0')}</small><span>{p.label}</span>
        </button>)}
      </div>
    </Modal>}
    {popup === 'conflict' && <Modal title={original ? '项目稿已更新' : '项目稿已被删除'} wide={!!original}
      close={() => !busy && setPopup(null)}>
      {original ? <Comparison older={{ prompt: original, at: -1 }} newer={current} />
        : <p>「{current.title}」已从项目中删除。重新创建后，项目中将恢复此条目。</p>}
      <footer>
        <button className="pm-btn" disabled={busy} onClick={() => setPopup(null)}>取消</button>
        {original && <button className="pm-btn" disabled={busy} onClick={() =>
          openPrompt(duplicate(current), true)}>新建副本</button>}
        <button className="pm-btn pm-action" disabled={busy || !current.text.trim()}
          onClick={() => save(current, false, true)}>{original ? '覆盖项目稿' : '重新创建'}</button>
      </footer>
    </Modal>}
    {(popup === 'delete' || popup === 'reset') && <Modal title={popup === 'reset' ? '放弃当前草稿？' : '删除提示词？'}
      close={() => !busy && setPopup(null)}>
      <p>「{current.title || '未命名提示词'}」{popup === 'reset' ? '将恢复到上次保存的内容，当前草稿会丢失。'
        : original ? '将从项目中移除，本机的草稿和版本历史也会删除。此操作无法撤销。' : '的本机草稿将被删除。此操作无法撤销。'}</p>
      {popup === 'delete' && (picked.includes('custom-' + current.id) || recipes.some(r => r.picked.includes('custom-' + current.id))) &&
        <p className="pm-problem">此设定仍被镜头引用。删除后，相关模板需要重新选择设定。</p>}
      <footer>
        <button className="pm-btn" disabled={busy} onClick={() => setPopup(null)}>取消</button>
        <button className="pm-btn pm-remove" disabled={busy} onClick={() => remove(popup === 'reset')}>
          {popup === 'reset' ? '放弃草稿' : '确认删除'}</button>
      </footer>
    </Modal>}
    {(popup === 'snippet' || popup === 'element') && snippet &&
      <Modal title={popup === 'snippet' ? '将选区存为设定' : selectedCard ? '另存为项目设定' : '新建项目设定'}
        close={() => !busy && setPopup(popup === 'element' ? 'cards' : null)}>
        <div className="pm-row pm-snippet">
          <input aria-label="设定名称" placeholder="设定名称" value={snippet.title} disabled={busy} maxLength={180}
            onChange={e => setSnippet({ ...snippet, title: e.target.value })} />
          <label className="pm-dropdown"><select aria-label="设定分类" value={snippet.category} disabled={busy}
            onChange={e => setSnippet({ ...snippet, category: e.target.value })}>
            {fragmentGroups.map(g => <option key={g}>{g}</option>)}</select><ChevronDown /></label>
        </div>
        <textarea className="pm-detail-text" aria-label="设定内容" disabled={busy} spellCheck={false} value={snippet.text}
          placeholder="写下每个镜头都应保持的细节，如服装颜色、道具材质、手持方向。"
          onChange={e => setSnippet({ ...snippet, text: e.target.value })} />
        <p className="pm-explain">将新增到项目提示词库。可在库中编辑，保存后用于后续镜头。</p>
        {kitError && <p className="pm-problem" role="alert">{kitError}</p>}
        <footer><button className="pm-btn" disabled={busy} onClick={() => setPopup(popup === 'element' ? 'cards' : null)}>取消</button>
          <button className="pm-btn pm-action" disabled={!snippet.title.trim() || !snippet.text.trim() || busy}
            onClick={() => save(snippet, true)}>{popup === 'element' ? '保存并选用' : '保存到项目'}</button></footer>
      </Modal>}
    {popup === 'cards' && <Modal title={'跨镜头设定 · 已选 ' + output.picked.length} wide close={() => setPopup(null)}>
      <div className="pm-row pm-card-search">
        <div className="pm-search"><Search /><input type="search" placeholder="搜索名称或设定内容" value={cardSearch}
          aria-label="搜索设定" onChange={e => setCardSearch(e.target.value)} />
          {cardSearch && <button className="pm-icon" aria-label="清空设定搜索" onClick={() => setCardSearch('')}><X /></button>}
        </div>
        <label className="pm-dropdown"><select aria-label="筛选设定类别" value={cardGroup} onChange={e => setCardGroup(e.target.value)}>
          <option value="">全部类别</option>{fragmentGroups.map(g => <option key={g}>{g}</option>)}</select><ChevronDown /></label>
        <button className="pm-btn" onClick={() => openElement()}><Plus />新建设定</button>
      </div>
      <div className="pm-card-grid">
        {matchingCards.map(card => <article key={card.id}>
          <button className="pm-design" aria-pressed={picked.includes(card.id)} title={card.text}
            onClick={() => toggleCard(card.id)}>
            <small>{card.source} · {card.category}</small>
            <strong>{card.title}</strong><span>{card.text.slice(0, 240)}</span>
            <i>{picked.includes(card.id) && <Check />}</i>
          </button>
          {card.source === '项目' ? <button className="pm-card-edit" onClick={() => {
            const p = items.find(item => 'custom-' + item.id === card.id)
            if (p) { clearFilters(); openPrompt(p) }
          }}>编辑设定<ArrowUpRight /></button>
            : <button className="pm-card-edit" onClick={() => openElement(card)}>另存到项目<CopyPlus /></button>}
        </article>)}
        {!matchingCards.length && <p>没有找到匹配的设定。换个关键词，或新建设定。</p>}
      </div>
      {!!missingIds.length && <p className="pm-problem">{missingIds.length} 项引用已失效
        <button onClick={() => updateSetup({ picked: output.picked.map(p => p.id) })}>移除失效项</button></p>}
      <footer>
        <small>切换镜头类型时保留选择。修改项目设定不会改写已生成的正文。</small>
        <button className="pm-btn" disabled={!picked.length} onClick={() => updateSetup({ picked: [] })}>清空选择</button>
        <button className="pm-btn pm-action" onClick={() => setPopup(null)}>完成选择</button>
      </footer>
    </Modal>}
    {popup === 'fields' && <Modal title="镜头变量" close={() => setPopup(null)}>
      <p>在正向、反向或设定中写入 <code>{'{{动作}}'}</code>，下方填写一次即可替换所有同名变量。</p>
      <p>写入 <code>{'{{角色}}'}</code>、<code>{'{{场景}}'}</code> 或 <code>{'{{道具}}'}</code> 可引用已选设定的名称。</p>
      <div className="pm-fields">{fields(variables.slice(0, 40))}</div>
      {errors.map(err => <p key={err} className="pm-problem" role="alert">{err}</p>)}
      <footer>
        <button className="pm-btn" onClick={openCards}>选设定</button>
        <button className="pm-btn pm-action" onClick={() => setPopup(null)}>完成</button>
      </footer>
    </Modal>}
    {popup === 'kit' && <Modal title="我的镜头模板" close={() => setPopup(null)}>
      <div className="pm-row pm-snippet">
        <input aria-label="新模板名称" placeholder={'新模板名称 · ' + modes[mode]} maxLength={64}
          value={recipeName} onChange={e => setRecipeName(e.target.value)} />
        <button className="pm-btn pm-action" disabled={!!missingIds.length || variables.length > 40}
          onClick={() => commitKit({ ...kit, recipes: [recipe, ...recipes] }, '已在本机添加「' + recipe.name + '」')}>
          <Plus />存为模板</button>
      </div>
      <p>模板保存在当前浏览器，引用项目设定的最新保存稿。同名时另建副本。</p>
      <div className="pm-recipes">
        {recipes.map(r => <div key={r.name} className="pm-row">
          <div><strong>{r.name}</strong><small>{modes[r.mode]} · {r.picked.length} 项设定</small></div>
          {removeRecipe === r.name ? <>
            <button className="pm-btn" onClick={() => setRemoveRecipe('')}>取消</button>
            <button className="pm-btn pm-remove" onClick={() => commitKit({ ...kit, recipes: recipes.filter(x => x.name !== r.name) },
              '已删除本机模板，项目设定未改动')}>确认删除</button></> : <>
            <button className="pm-btn" onClick={() => loadTemplate(r)}>载入副本</button>
            <button className="pm-icon pm-trash" title="删除本机模板" aria-label={'删除模板' + r.name}
              onClick={() => setRemoveRecipe(r.name)}><Trash2 /></button></>}
        </div>)}
      </div>
      {!!missingIds.length && <p className="pm-problem">请先移除失效的设定。</p>}
      {kitError && <p className="pm-problem" role="alert">{kitError}</p>}
      <p>导出当前镜头的模板、已用变量值及 {output.picked.length} 项设定正文。文件不含其他项目内容。</p>
      <input ref={uploadTemplate} type="file" hidden accept=".json,application/json" onChange={e => {
        const file = e.target.files?.[0]
        e.target.value = ''
        if (file) void inspectTemplate(file)
      }} />
      <footer>
        <button className="pm-btn" onClick={() => uploadTemplate.current?.click()}><Upload />导入模板</button>
        <button className="pm-btn" disabled={!!missingIds.length} onClick={downloadTemplate}><Download />导出当前模板</button>
      </footer>
    </Modal>}
    {popup === 'import' && incoming && <Modal title="确认导入本机副本" close={openKit}>
      <p>将新增「{uniqueName(incoming.name, recipes)}」及 {incoming.elements.length} 项独立设定。当前镜头、正文和同名设定保持不变。</p>
      <div className="pm-preview pm-exchange">
        <strong>{modes[incoming.mode]} · 正向提示</strong>{incoming.positive || '仅用设定'}
        <strong>反向提示</strong>{incoming.negative || '无'}
        {Object.entries(incoming.values).map(([name, value]) => <div key={name}><strong>{name}</strong>{value || '待填写'}</div>)}
        {incoming.elements.map((item, i) => <div key={i}><strong>{item.category} · {item.title}</strong>{item.text}</div>)}
      </div>
      {kitError && <p className="pm-problem" role="alert">{kitError}</p>}
      <footer>
        <button className="pm-btn" onClick={openKit}>取消</button>
        <button className="pm-btn pm-action" onClick={() => importCopy(incoming)}>确认添加副本</button>
      </footer>
    </Modal>}
    {popup === 'preview' && <Modal title={(only ? '设定' : modes[mode]) + ' · 组合预览'} close={() => setPopup(null)}>
      {problem ? <>
        {errors.map(err => <p className="pm-problem" key={err}>{err}</p>)}
        <footer>
          <button className="pm-btn" onClick={openCards}>选设定</button>
          {variables.length > 0 && <button className="pm-btn" onClick={() => setPopup('fields')}>填写变量</button>}
          <button className="pm-btn pm-action" onClick={() => setPopup(null)}>返回编辑</button>
        </footer>
      </> : <>
        <div className="pm-split-preview">
          <div className="pm-row pm-label"><strong>正向提示</strong>
            <button onClick={() => copy(output.rendered, '.pm-positive-text')}><Copy />复制正向</button></div>
          <div className="pm-preview pm-positive-text">{output.rendered}</div>
          {output.excluded && <>
            <div className="pm-row pm-label"><strong>反向提示</strong>
              <button onClick={() => copy(output.excluded, '.pm-negative-text')}><Copy />复制反向</button></div>
            <div className="pm-preview pm-negative-text">{output.excluded}</div>
          </>}
        </div>
        {output.excluded && <div className="pm-options">
          <label><input type="checkbox" checked={setup.combine} onChange={e => updateSetup({ combine: e.target.checked })} />
            合并为一段提示词，在末尾加上“避免…”</label>
          <small>{setup.combine ? '生成工坊使用单个文本框，实际效果取决于模型。' : '仅带入正向提示，反向提示可单独复制。'}</small>
        </div>}
        {kitError && <p className="pm-problem" role="alert">{kitError}</p>}
        <footer>
          <button className="pm-btn" onClick={() => openPrompt(newPrompt(composed, '', only ? '片段' : modes[mode]), true)}>
            <FilePlus2 />新建提示词</button>
          <button className="pm-btn" disabled={count(composed) > 60000} onClick={() => apply(composed)}>
            <ArrowUpRight />{currentPrompt.trim() ? '替换工坊输入' : '套用组合'}</button>
          <button className="pm-btn pm-action" onClick={insert}><Plus />{insertName}</button>
        </footer>
      </>}
    </Modal>}
    {popup && typeof popup === 'object' && <Modal title="版本对比" wide close={() => setPopup(null)}>
      <Comparison older={popup} newer={current} />
      <footer>
        <small>{dirty ? '将替换未保存的编辑内容。' : '载入后，保存到项目即可生成新版本。'}</small>
        <button className="pm-btn" onClick={() => copy(popup.prompt.text)}><Copy />复制旧稿</button>
        <button className="pm-btn" onClick={() => openPrompt(duplicate(popup.prompt), true)}><CopyPlus />另存副本</button>
        <button className="pm-btn pm-action" onClick={() => {
          edit(popup.prompt)
          setSelection(undefined)
          setPopup(null)
          setDrawer(null)
          body.current?.scrollTo(0, 0)
          toast(equal(original, popup.prompt) ? '已恢复保存的内容' : '已还原到草稿，保存后生成新版本')
        }}><Undo2 />{dirty ? '替换草稿' : '还原为草稿'}</button>
      </footer>
    </Modal>}
  </div>
}
