import { memo, useEffect, useMemo, useRef, useState } from 'react'
import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { ArrowLeft, ArrowRight, BookOpen, Play } from 'lucide-react'
import { Button } from './ui/button'
import type { Citation, Detail } from '@/api'

type Props = {
  data: Detail
  source?: Citation
  onChoose: (source?: Citation) => void
  search: string
  onSearch: (search: string) => void
  onPractice: (topic: number, source: Citation) => void
}

// 只在阅读时解析全文。资料中的远程图片改为链接，避免打开资料就向第三方发出请求。
export const FullText = memo(function FullText({ text }: { text: string }) {
  return <article className="material-prose">
    <Markdown remarkPlugins={[remarkGfm]} skipHtml components={{
      a: ({ href, children }) => /^https?:\/\//i.test(href ?? '')
        ? <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>
        : <span>{children}</span>,
      img: ({ src, alt }) => typeof src === 'string' && /^https?:\/\//i.test(src)
        ? <a href={src} target="_blank" rel="noopener noreferrer">{alt || '查看插图'} ↗</a>
        : <span>{alt || '插图'}</span>,
      table: ({ children }) => <div className="overflow-x-auto"><table>{children}</table></div>,
    }}>{text}</Markdown>
  </article>
})

function Highlight({ text, match }: { text: string; match?: RegExp }) {
  if (!match) return <>{text}</>
  return <>{text.split(match).map((part, index) => index % 2 ? <mark key={index}>{part}</mark> : part)}</>
}

function literal(value: string) {
  return new RegExp('(' + value.replace(/[.*+?^$()|[\]{}\\]/g, '\\$&') + ')', 'iu')
}

export function MaterialReader({ data, source, onChoose, search, onSearch, onPractice }: Props) {
  const [plain, setPlain] = useState(false)
  const directory = useRef<HTMLDivElement>(null)
  const paper = useRef<HTMLElement>(null)
  const term = search.trim()
  const match = useMemo(() => term ? literal(term) : undefined, [term])
  const passages = useMemo(() => match
    ? data.chunks.filter(c => match.test(c.heading) || match.test(c.body))
    : data.chunks, [data.chunks, match])
  const index = passages.findIndex(chunk => chunk.number === source?.number)
  const current = match && index === -1 ? 0 : index
  const chunk = passages[current]
  const number = chunk?.number
  const quote = !match && source?.number === number ? source?.quote ?? '' : ''
  const marker = match ?? (quote ? new RegExp(literal(quote).source.replace(/\s+/g, '\\s*'), 'iu') : undefined)
  const topics = data.topics.filter(t => t.source === number)

  useEffect(() => {
    const list = directory.current
    const active = list?.querySelector('button[aria-pressed=true]')
    if (!list || !active) return
    const rect = active.getBoundingClientRect()
    const bounds = list.getBoundingClientRect()
    if (rect.top < bounds.top || rect.bottom > bounds.bottom) {
      list.scrollTop += rect.top - bounds.top - 8
    }
  }, [number, term])

  useEffect(() => {
    if (!quote) return
    const frame = requestAnimationFrame(() => {
      const target = paper.current?.querySelector('p mark') ?? paper.current?.querySelector('blockquote, h2 mark')
      if (!target) return
      const rect = target.getBoundingClientRect()
      if (rect.top < 72 || rect.bottom > window.innerHeight - 32) {
        target.scrollIntoView({ block: rect.height > window.innerHeight - 104 ? 'start' : 'center' })
      }
    })
    return () => cancelAnimationFrame(frame)
  }, [number, quote])

  function choose(value?: number) {
    if (!value) onSearch('')
    onChoose(value ? { number: value, quote: '' } : undefined)
    setPlain(false)
    window.scrollTo(0, 0)
  }

  return <div className="material-pane">
    <aside className="material-directory">
      <h2 className="directory-heading">阅读目录</h2>
      <input type="search" className="input min-w-0" placeholder="搜索原文" aria-label="搜索原文"
        value={search} onChange={e => onSearch(e.target.value)}/>
      {match && <p role="status" className="my-2 text-sm text-muted-foreground">
        找到 {passages.length} 段
        <button className="source-link ml-3" onClick={() => onSearch('')}>清空搜索</button>
      </p>}
      <select className="mobile-directory input" value={number ?? ''} aria-label="选择原文段落"
        onChange={e => choose(Number(e.target.value) || undefined)}>
        <option value="">阅读全文</option>
        {passages.map(c => <option key={c.number} value={c.number}>第 {c.number} 段 · {c.heading}</option>)}
      </select>
      <div className="directory-list reader-list mt-2" ref={directory}>
        <button aria-pressed={!chunk && !match} onClick={() => choose()}><BookOpen size={15}/>阅读全文</button>
        {passages.map(c => <button key={c.number} aria-pressed={c.number === number}
          title={c.heading} onClick={() => choose(c.number)}>
          <span className="shrink-0 text-xs tabular-nums text-muted-foreground">{String(c.number).padStart(2, '0')}</span>
          <span className="line-clamp-2">{c.heading.split(' / ').at(-1)}</span>
        </button>)}
      </div>
    </aside>
    <section className="reading-paper" ref={paper}>
      {match && !chunk ? <div className="text-center">
        <p className="mb-3 text-muted-foreground">没有找到匹配的段落，试试更短的关键词。</p>
        <Button size="sm" variant="outline" onClick={() => choose()}>阅读全文</Button>
      </div> : chunk ? <>
        <div className="reading-tools">
          <span>第 {chunk.number} 段{match ? ' · 匹配 ' + (current + 1) + ' / ' + passages.length : ' / 共 ' + data.chunks.length + ' 段'}</span>
          <button className="source-link" onClick={() => choose()}>阅读全文</button>
        </div>
        <h2 className="mb-4 text-xl leading-8"><Highlight text={chunk.heading} match={marker}/></h2>
        {quote && !marker?.test(chunk.body) && !marker?.test(chunk.heading) &&
          <blockquote className="source-quote">{quote}</blockquote>}
        <p className="whitespace-pre-wrap leading-8"><Highlight text={chunk.body} match={marker}/></p>
        {!!topics.length && <div className="mt-6 flex flex-wrap gap-2">
          {topics.map(topic => <button key={topic.id} className="inline-flex max-w-full items-center gap-2 rounded-xl bg-secondary px-3 py-2 text-left text-sm text-primary"
            onClick={() => onPractice(topic.id, { number: chunk.number, quote })}><Play size={14} className="shrink-0"/><span>练习 · {topic.title}</span></button>)}
        </div>}
        <div className="mt-8 flex justify-between gap-2 border-t border-[#e8ede5] pt-4">
          <Button variant="ghost" size="sm" disabled={current < 1}
            onClick={() => choose(passages[current - 1].number)}><ArrowLeft/>上一段</Button>
          <Button variant="ghost" size="sm" disabled={current >= passages.length - 1}
            onClick={() => choose(passages[current + 1].number)}>下一段<ArrowRight/></Button>
        </div>
      </> : <>
        <div className="reading-tools">
          <span>全文 · {data.chunks.length} 段</span>
          <button className="source-link" aria-pressed={plain} onClick={() => setPlain(value => !value)}>
            {plain ? '排版阅读' : '查看原始文本'}
          </button>
        </div>
        {plain ? <pre className="whitespace-pre-wrap font-sans leading-8">{data.markdown}</pre>
          : <FullText text={data.markdown}/>}
      </>}
    </section>
  </div>
}
