import { useEffect, useRef, useState } from 'react'
import { ArrowRight, BookOpen, ChevronRight, LoaderCircle, MessageCircle, Network, List } from 'lucide-react'
import { api, message, type Citation, type Detail, type Knowledge } from '@/api'
import { Button } from './ui/button'
import { KnowledgeMap } from './knowledge-map'

type Props = {
  data: Detail
  onSource: (source: Citation) => void
  onRead: () => void
  selected?: number
  onSelect: (id: number) => void
  search: string
  onSearch: (search: string) => void
  onAsk: (question: string, conceptId: number) => void
}

const labels = {
  outdated: '整理结果待更新',
  not_started: '尚未整理', waiting: '整理服务暂未就绪', pending: '正在排队',
  running: '正在整理', complete: '整理完成', failed: '整理未完成',
}

function Sources({ sources, onSource }: { sources: Citation[]; onSource: Props['onSource'] }) {
  return <div className="mt-3 space-y-2">
    {sources.map((source, index) => <button className="source-quote" key={index} onClick={() => onSource(source)}>
      <span className="block">{source.quote}</span>
      <span className="source-link mt-1 inline-flex items-center">查看第 {source.number} 段原文<ChevronRight size={14}/></span>
    </button>)}
  </div>
}

function ConceptDetail({ current, related, names, onSource, select, onAsk }: {
  current: Knowledge['concepts'][number]
  related: Knowledge['relations']
  names: Map<number, string>
  onSource: Props['onSource']
  select: (id: number, follow?: boolean) => void
  onAsk: Props['onAsk']
}) {
  const [question, setQuestion] = useState('')
  return <section className="reading-paper scroll-mt-20 outline-none">
    <p className="eyebrow">知识点</p>
    <h2 className="mt-2 text-2xl">{current.name}</h2>
    <p className="mt-3 leading-7">{current.description}</p>
    <Sources sources={current.sources} onSource={onSource}/>
    <p className="mt-5 text-sm font-medium text-primary">围绕「{current.name}」提问</p>
    <form className="mt-2 flex items-center gap-2" onSubmit={event => {
      event.preventDefault()
      const topic = '「' + current.name + '」'
      const prompt = question.trim()
      onAsk(prompt ? '关于' + topic + '，' + prompt : '请结合这份资料解释' + topic + '。', current.id)
    }}>
      <input className="input min-w-0 flex-1" maxLength={990 - current.name.length} aria-label={'围绕' + current.name + '提问'} value={question}
        placeholder="例如，能举个例子吗？" onChange={event => setQuestion(event.target.value)}/>
      <Button size="sm" type="submit"><MessageCircle/>提问</Button>
    </form>
    <h3 className="mt-8 border-t border-[#e8ede5] pt-6">相关知识点</h3>
    {!related.length && <p className="mt-3 text-sm text-muted-foreground">原文中暂未找到与其他知识点的明确联系。</p>}
    {related.map(edge => <div className="mt-5" key={edge.id}>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        {[edge.source, edge.target].map((key, index) => <div key={key} className="contents">
          {index === 1 && <span className="inline-flex items-center gap-1 text-xs text-muted-foreground">
            {edge.label}<ArrowRight size={13}/>
          </span>}
          {key === current.id ? <strong>{current.name}</strong> :
            <button className="related-name" onClick={() => select(key, true)}>{names.get(key)}<ChevronRight size={13}/></button>}
        </div>)}
      </div>
      <p className="mt-2 text-sm leading-6">{edge.description}</p>
      <Sources sources={edge.sources} onSource={onSource}/>
    </div>)}
  </section>
}

export function KnowledgePanel({ data, onSource, onRead, selected, onSelect, search, onSearch, onAsk }: Props) {
  const [result, setResult] = useState<Knowledge>()
  const [error, setError] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [version, setVersion] = useState(0)
  const [display, setDisplay] = useState<'list' | 'map'>('list')
  const content = useRef<HTMLDivElement>(null)
  const base = '/materials/' + data.id

  useEffect(() => {
    let closed = false
    let timer: number | undefined
    async function load() {
      if (document.hidden) return
      try {
        const next = await api<Knowledge>(base + '/knowledge')
        if (closed) return
        setResult(next)
        setError('')
        if (next.status === 'pending' || next.status === 'running') timer = window.setTimeout(load, 3000)
      } catch (e) {
        if (!closed) setError(message(e))
      }
    }
    function resume() {
      if (!document.hidden) setVersion(value => value + 1)
    }
    document.addEventListener('visibilitychange', resume)
    load()
    return () => {
      closed = true
      window.clearTimeout(timer)
      document.removeEventListener('visibilitychange', resume)
    }
  }, [base, version])

  async function organize() {
    if (submitting) return
    setSubmitting(true)
    setError('')
    try {
      const job = await api<Pick<Knowledge, 'status'>>(base + '/graph-index', 'POST')
      setResult(current => current && { ...current, status: job.status, error: null })
      setVersion(value => value + 1)
    } catch (e) {
      setError(message(e))
    } finally {
      setSubmitting(false)
    }
  }

  const alert = error && <div role="alert" className="action-status mb-4">{error}
    <Button size="sm" variant="outline" onClick={() => { setError(''); setVersion(value => value + 1) }}>刷新</Button>
  </div>
  if (!result) return alert || <div role="status" className="flex items-center justify-center gap-2 py-14 text-primary">
    <LoaderCircle className="spin-icon" size={18}/>正在打开整理结果…
  </div>

  const { concepts, relations, status } = result
  const active = status === 'pending' || status === 'running'
  const term = search.trim().toLowerCase()
  const matches = concepts.filter(c => (c.name + ' ' + c.description).toLowerCase().includes(term))
  const current = matches.find(c => c.id === selected) ?? matches[0]
  const related = current ? relations.filter(r => r.source === current.id || r.target === current.id) : []
  const names = new Map(concepts.map(c => [c.id, c.name]))

  function select(id: number, follow = false) {
    if (follow) onSearch('')
    onSelect(id)
    requestAnimationFrame(() => {
      content.current?.focus({ preventScroll: true })
      const top = content.current?.getBoundingClientRect().top
      if (top !== undefined && (top < 65 || top > window.innerHeight - 150)) {
        content.current?.scrollIntoView({ block: 'start' })
      }
    })
  }

  return <div>
    {alert}
    <div className="mb-5 flex flex-wrap items-center justify-between gap-4">
      <div className="min-w-0">
        <p className="flex flex-wrap items-center gap-2 font-semibold text-primary" role="status">
          {active && <LoaderCircle className="spin-icon" size={16}/>}{labels[status]}
          {status === 'complete' ? ' · ' + concepts.length + ' 个知识点 · ' + relations.length + ' 条联系'
            : ' · 已整理 ' + result.indexed_chunks + ' / ' + result.total_chunks + ' 段'}
        </p>
        <p className="mt-2 text-sm leading-6 text-muted-foreground">
          {result.error || (status === 'outdated' ? '部分内容需要重新整理。你可以先读原文，或查看仍然有效的知识点。'
            : concepts.length ? '选择知识点查看解释和联系，点击引文可核对原文。'
            : status === 'complete' ? '这份资料没有提取到有原文依据的知识点，仍可阅读和练习。'
            : '整理会提取知识点和它们之间的联系，帮你在提问时找到相关原文。')}
        </p>
      </div>
      <div className="flex flex-wrap gap-2">
        <Button variant="outline" size="sm" onClick={onRead}><BookOpen/>读原文</Button>
        {!active && status !== 'complete' && <Button size="sm" disabled={submitting} onClick={organize}>
          {submitting ? <><LoaderCircle className="spin-icon"/>正在提交…</>
            : status === 'not_started' ? '开始整理' : '重新整理'}
        </Button>}
      </div>
    </div>
    {active && result.total_chunks > 0 && <progress aria-label="知识整理进度" className="mb-5 h-1.5 w-full accent-primary"
      value={result.indexed_chunks} max={result.total_chunks}/>}
    {!!concepts.length && <div className="knowledge-result-tabs" role="tablist" aria-label="整理结果视图">
      <button role="tab" aria-selected={display === 'list'} onClick={() => setDisplay('list')}><List size={16}/>知识点列表</button>
      <button role="tab" aria-selected={display === 'map'} onClick={() => setDisplay('map')}><Network size={16}/>思维导图</button>
    </div>}
    {!!concepts.length && display === 'map' && <div className="space-y-5">
      <KnowledgeMap title={data.title} concepts={concepts} relations={relations} selected={current?.id} onSelect={id => select(id, true)}/>
      {current && <ConceptDetail current={current} related={related} names={names} onSource={onSource} select={select} onAsk={onAsk}/>}
    </div>}
    {!!concepts.length && display === 'list' && <div className="material-pane">
      <aside className="material-directory">
        <input className="input" value={search} placeholder="搜索知识点" aria-label="搜索知识点"
          onChange={e => onSearch(e.target.value)}/>
        {!!matches.length && <select className="mobile-directory input" aria-label="选择知识点" value={current.id}
          onChange={e => select(Number(e.target.value))}>
          {matches.map(c => <option value={c.id} key={c.id}>{c.name}</option>)}
        </select>}
        <div className="directory-list mt-3">
          {matches.map(c => <button key={c.id} aria-pressed={c.id === current.id} onClick={() => select(c.id)}>
            <span>{c.name}</span><ChevronRight size={14} className="ml-auto shrink-0"/>
          </button>)}
        </div>
      </aside>
      {current ? <div ref={content} tabIndex={-1} className="outline-none"><ConceptDetail current={current} related={related} names={names} onSource={onSource} select={select} onAsk={onAsk}/></div> : <div className="empty-card"><p>没有匹配的知识点</p>
        <Button variant="ghost" onClick={() => onSearch('')}>清空搜索</Button></div>}
    </div>}
  </div>
}
