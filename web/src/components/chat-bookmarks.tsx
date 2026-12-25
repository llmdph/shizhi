import { memo, useEffect, useMemo, useRef, useState, type RefObject } from 'react'
import { Bookmark } from 'lucide-react'
import type { ChatMessage } from '@/api'

type Props = {
  messages: ChatMessage[]
  log: RefObject<HTMLDivElement | null>
  rows: RefObject<Map<number, HTMLDivElement>>
}

type Mark = { id: number; title: string; excerpt: string }

function makeMarks(messages: ChatMessage[]) {
  const marks: Mark[] = []
  for (const message of messages) {
    const last = marks.at(-1)
    if (message.role === 'user') {
      if (message.supplement && last && !last.excerpt) {
        last.title += ' · ' + message.content
      } else {
        marks.push({ id: message.id, title: message.content, excerpt: '' })
      }
    } else if (message.role === 'assistant' && last && !last.excerpt) {
      last.excerpt = message.content.slice(0, 300).replace(/^#{1,6}\s+/gm, '').replace(/\*\*|`/g, '').trim()
    } else if (message.role === 'quiz' && message.thread) {
      marks.push({ id: message.id, title: message.content, excerpt: message.thread.question ?? '' })
    }
  }
  return marks
}

export const ChatBookmarks = memo(function ChatBookmarks({ messages, log, rows }: Props) {
  const marks = useMemo(() => makeMarks(messages), [messages])
  const track = useRef<HTMLDivElement>(null)
  const [current, setCurrent] = useState(0)
  const [preview, setPreview] = useState<{ mark: Mark; top: number } | null>(null)

  useEffect(() => {
    const box = log.current
    const ticks = track.current
    if (!box || !ticks) return
    let frame = 0
    function schedule() {
      if (frame) return
      frame = requestAnimationFrame(() => {
        frame = 0
        if (!box || !ticks || !ticks.clientHeight) return
        // 用正文上方的阅读位置找当前提问。滚到底时标出最后一轮短问答。
        const line = box.scrollTop + box.clientHeight * 0.25
        let index = marks.length - 1
        if (box.scrollTop + box.clientHeight < box.scrollHeight - 2) {
          let left = 0
          while (left < index) {
            const mid = Math.ceil((left + index) / 2)
            if ((rows.current.get(marks[mid].id)?.offsetTop ?? 0) <= line) left = mid
            else index = mid - 1
          }
        }
        setCurrent(index)
        const tick = ticks.children[index] as HTMLElement
        if (tick && !ticks.matches(':hover') && !ticks.querySelector(':focus-visible')) {
          const bottom = tick.offsetTop + tick.offsetHeight
          if (tick.offsetTop < ticks.scrollTop) ticks.scrollTop = tick.offsetTop
          else if (bottom > ticks.scrollTop + ticks.clientHeight) ticks.scrollTop = bottom - ticks.clientHeight
        }
      })
    }
    const resize = new ResizeObserver(schedule)
    resize.observe(box)
    rows.current.forEach(row => resize.observe(row))
    box.addEventListener('scroll', schedule, { passive: true })
    schedule()
    return () => {
      resize.disconnect()
      box.removeEventListener('scroll', schedule)
      cancelAnimationFrame(frame)
    }
  }, [marks, log, rows])

  function show(mark: Mark, button: HTMLButtonElement) {
    const nav = track.current?.parentElement
    if (!nav) return
    const rect = button.getBoundingClientRect()
    const bounds = nav.getBoundingClientRect()
    const center = rect.top - bounds.top + rect.height / 2
    const margin = Math.min(60, bounds.height / 2)
    setPreview({ mark, top: Math.max(margin, Math.min(center, bounds.height - margin)) })
  }
  function jump(id: number) {
    const row = rows.current.get(id)
    if (!row) return
    setPreview(null)
    log.current?.scrollTo({
      top: row.offsetTop - 16,
      behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth',
    })
  }

  if (!marks.length) return null
  return <nav className="chat-bookmarks" aria-label="对话书签" onKeyDown={e => {
    if (e.key === 'Escape') setPreview(null)
  }}>
    <div className="chat-bookmark-ticks" ref={track} onMouseLeave={() => setPreview(null)}
      onScroll={() => setPreview(null)}>
      {marks.map((mark, index) => <button key={mark.id} aria-label={'跳转到 ' + mark.title.slice(0, 80)}
        aria-current={index === current ? 'location' : undefined}
        onMouseEnter={e => show(mark, e.currentTarget)} onFocus={e => show(mark, e.currentTarget)}
        onBlur={() => setPreview(null)} onClick={() => jump(mark.id)}/>)}
    </div>
    {preview && <div className="chat-bookmark-card" aria-hidden="true" style={{ top: preview.top }}>
      <Bookmark size={14}/>
      <strong>{preview.mark.title}</strong>
      {preview.mark.excerpt && <p>{preview.mark.excerpt}</p>}
    </div>}
  </nav>
})
