import { lazy, Suspense, useState } from 'react'
import { ArrowLeft, ArrowRight, BookOpen, CheckCircle2, ChevronRight, FileText, LoaderCircle, MessageCircle, Trash2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { DeleteMaterialDialog } from './material-dialogs'
import type { Citation, Detail, MaterialPosition, MaterialView } from '@/api'
import { KnowledgePanel } from './knowledge-panel'
import './material-reading.css'

const MaterialReader = lazy(() => import('./material-reader').then(module => ({ default: module.MaterialReader })))

type Props = {
  data: Detail
  position: MaterialPosition
  backLabel: string
  onBack: () => void
  onPractice: (id: number, topicId?: number, query?: string, position?: MaterialPosition) => void
  onResume: (id: number) => void
  onDeleted: () => void
  onChat: (id: number) => void
}

const views = [
  { key: 'reader', title: '读原文', icon: BookOpen },
  { key: 'knowledge', title: '整理结果', icon: FileText },
  { key: 'practice', title: '考点练习', icon: CheckCircle2 },
] as const

export function MaterialPage({ data, position, backLabel, onBack, onPractice, onResume, onDeleted, onChat }: Props) {
  const [view, setView] = useState(position.view)
  const [citation, setCitation] = useState(position.citation)
  const [readerSearch, setReaderSearch] = useState(position.readerSearch ?? '')
  const [origin, setOrigin] = useState(position.origin)
  const [selected, setSelected] = useState(position.selected)
  const [search, setSearch] = useState(position.search ?? '')

  function changeView(next: MaterialView) {
    setView(next)
    window.scrollTo(0, 0)
  }

  function showSource(source: Citation) {
    setOrigin(view === 'knowledge' ? 'knowledge' : 'practice')
    setReaderSearch('')
    setCitation(source)
    changeView('reader')
  }

  const id = data.id
  const [query, setQuery] = useState('')
  const [deleteOpen, setDeleteOpen] = useState(false)
  return <div>
    <button className="back-link" onClick={onBack}><ArrowLeft size={16}/> {backLabel}</button>
    <header className="mt-6 flex flex-wrap items-center justify-between gap-4">
      <div className="min-w-0 flex-1 [overflow-wrap:anywhere]">
        <p className="eyebrow">原文 {data.chunks.length} 段 · {data.topics.length} 个考点</p>
        <h1 className="mt-2">{data.title}</h1>
      </div>
      <Button variant="secondary" size="sm" onClick={() => onChat(id)}><MessageCircle/>聊这份资料</Button>
      <Button variant="ghost" size="icon" className="hover:bg-[#fff2ef] hover:text-[#a94438]"
        title="删除资料" aria-label="删除资料" onClick={() => setDeleteOpen(true)}><Trash2/></Button>
    </header>
    <nav className="material-views" aria-label="资料内容">
      {views.map(({ key, title, icon: Icon }) => <button key={key} aria-pressed={view === key}
        onClick={() => changeView(key)}><Icon size={16}/>{title}</button>)}
    </nav>
    {view === 'reader' && <>
      {origin && <button className="back-link mb-4" onClick={() => changeView(origin)}>
        <ArrowLeft size={15}/>{origin === 'knowledge' ? '返回整理结果' : '返回考点练习'}
      </button>}
      <Suspense fallback={<div role="status" className="flex items-center gap-2 text-sm text-primary">
        <LoaderCircle className="spin-icon" size={17}/>正在打开原文…
      </div>}>
        <MaterialReader data={data} source={citation} onChoose={setCitation}
          search={readerSearch} onSearch={setReaderSearch}
          onPractice={(topic, source) => onPractice(id, topic, undefined, {
            view: 'reader', citation: source, readerSearch, origin, selected, search,
          })}/>
      </Suspense>
    </>}
    {view === 'knowledge' && <KnowledgePanel data={data} onSource={showSource}
      selected={selected} onSelect={setSelected} search={search} onSearch={setSearch}
      onRead={() => changeView('reader')} onAsk={(question, conceptId) =>
        onPractice(id, undefined, question, {
          view: 'knowledge', selected: conceptId, search, citation, readerSearch, origin,
        })}/>}
    {view === 'practice' && <>
    <p className="max-w-3xl whitespace-pre-line text-sm leading-7 text-muted-foreground [overflow-wrap:anywhere]">{data.summary}</p>
    <div className="mt-7 grid min-w-0 gap-7 lg:grid-cols-[minmax(0,1.35fr)_minmax(0,.8fr)]">
      <section className="min-w-0">
        <div className="mb-5 flex flex-wrap items-end justify-between gap-2">
          <h2 className="text-2xl">逐个练习，直到会用</h2>
          <span className="text-sm text-muted-foreground">{data.topics.filter(t => t.last_pass).length}/{data.topics.length} 已掌握</span>
        </div>
        <div className="soft-card divide-y divide-[#edf0e8]">
          {data.topics.map((topic, index) => <div key={topic.id} className="flex items-center gap-3 py-4 first:pt-0 last:pb-0">
            <span className={'grid size-9 shrink-0 place-items-center rounded-full text-sm font-semibold ' +
              (topic.last_pass ? 'bg-[#dcefd7] text-primary' : 'bg-[#f7edc9] text-[#a26028]')}>
              {topic.last_pass ? <CheckCircle2 size={18}/> : String(index + 1).padStart(2, '0')}
            </span>
            <div className="min-w-0 flex-1 [overflow-wrap:anywhere]">
              <button className="block w-full text-left hover:text-primary" onClick={() => onPractice(id, topic.id)}>
                <span className="block text-xs text-muted-foreground">{topic.section}</span>
                <span className="my-1 block font-medium">{topic.title}</span>
              </button>
              <button className="source-link" onClick={() => showSource({ number: topic.source, quote: '' })}>
                查看第 {topic.source} 段原文
              </button>
              {topic.last_review_at && <p className="mt-1 text-xs text-muted-foreground">
                建议复习日 <time dateTime={topic.due}>{topic.due}</time>
              </p>}
            </div>
            <Button size="sm" variant="secondary" onClick={() => onPractice(id, topic.id)}>
              {topic.last_pass ? '巩固' : '练习'}<ChevronRight/>
            </Button>
          </div>)}
        </div>
      </section>
      <aside className="min-w-0 space-y-5"><div className="soft-card"><div className="flex items-center gap-3"><div className="grid size-9 place-items-center rounded-xl bg-[#e2f0dc] text-primary"><MessageCircle size={17}/></div><div className="min-w-0"><p className="eyebrow">资料问答</p><h3 className="mt-1">问一个你真正困惑的地方</h3></div></div><p className="mt-4 text-sm leading-6 text-muted-foreground">只会引用这份资料里的原文。回答之后会继续追问，帮助你检验理解。</p><div className="mt-4 flex gap-2"><input className="input h-11 min-w-0 flex-1" value={query} onChange={e => setQuery(e.target.value)} onKeyDown={e => {if (e.key === 'Enter' && query.trim()) onPractice(id, undefined, query)}} placeholder="比如：间隔重复为什么有效？"/><Button size="sm" disabled={!query.trim()} onClick={() => onPractice(id, undefined, query)}><ArrowRight size={16}/></Button></div></div><div className="soft-card"><div className="flex items-center gap-3"><FileText className="text-[#a26028]" size={18}/><h3>学习建议</h3></div><ul className="mt-4 space-y-3 text-sm leading-6 text-muted-foreground"><li>先看考点名称，合上资料回忆。</li><li>回答时写出理由和例子，不只写关键词。</li><li>不确定时也先尝试，反馈会告诉你遗漏在哪里。</li></ul></div><div className="soft-card"><div className="flex items-center gap-3"><BookOpen className="text-primary" size={18}/><h3>最近练习</h3></div>{data.history.length ? <div className="mt-4 space-y-3">{data.history.slice(0, 5).map(item => <button className="block w-full min-w-0 text-left" key={item.id} onClick={() => onResume(item.id)}><p className="truncate text-sm font-medium">{item.query || item.question || '考点练习'}</p><p className="mt-1 text-xs text-muted-foreground">{item.state === 'passed' ? '已达标' : item.state === 'asking' ? '继续练习' : '没有找到依据'}</p></button>)}</div> : <p className="mt-4 text-sm text-muted-foreground">还没有练习记录。</p>}</div></aside>
    </div>
    </>}
    {deleteOpen && <DeleteMaterialDialog material={data} onClose={() => setDeleteOpen(false)} onDeleted={onDeleted}/>}
  </div>
}
