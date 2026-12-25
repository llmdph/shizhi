import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { ArrowUp, BookOpen, FilePlus2, FileText, History, Leaf, LibraryBig, ListChecks, LoaderCircle, MessagesSquare, NotebookPen, Paperclip, Plus, Square, Target, X } from 'lucide-react'
import { api, message, type Book, type ChatFile, type ChatHistory, type ChatItem, type ChatRun, type ChatSource, type Conversation, type QuizBook, type Thread } from '@/api'
import { Button } from './ui/button'
import { ChatBookmarks } from './chat-bookmarks'
import { ChatDialogs, HistoryList, type Panel } from './chat-dialogs'
import { ChatRow } from './chat-message'
import { ChatRunView } from './chat-run'
import './chat.css'

type Props = {
  initialId: number | null
  sidebar: HTMLElement | null
  books: Book[]
  ai: boolean
  onSelect: (id: number | null) => void
  onRead: (id: number) => void
}

function combine(previous: Conversation | null, next: Conversation) {
  if (previous?.id !== next.id || !next.more) return next
  const older = previous.messages.filter(m => m.id < next.messages[0].id)
  if (!older.length) return next
  return { ...next, more: previous.more, messages: [...older, ...next.messages] }
}

export default function ChatPage({ initialId, sidebar, books, ai, onSelect, onRead }: Props) {
  const [chat, setChat] = useState<Conversation | null>(null)
  const [history, setHistory] = useState<ChatItem[]>([])
  const [busy, setBusy] = useState('正在打开对话…')
  const [error, setError] = useState('')
  const [pending, setPending] = useState('')
  const [guided, setGuided] = useState(false)
  const [panel, setPanel] = useState<Panel | null>(null)
  const [text, setText] = useState('')
  const textRef = useRef('')
  const list = useRef<HTMLDivElement>(null)
  const input = useRef<HTMLTextAreaElement>(null)
  const picker = useRef<HTMLInputElement>(null)
  const mounted = useRef(true)
  const activeRun = useRef<number | null>(null)
  const steering = useRef<number | null>(null)
  const drafts = useRef(new Map<number, string>())
  const scroll = useRef<'end' | 'reply' | number | null>(null)
  const rowRefs = useRef(new Map<number, HTMLDivElement>())
  const parsing = chat?.files.some(f => f.status === 'pending')
  const task = chat?.run
  const running = task?.status === 'running'
  const disabled = !!busy || !!parsing || !!task
  const canSend = ai && !busy && !parsing && (!task || running) && !!text.trim()
  const selected = chat?.materials ?? []
  const files = chat?.files ?? []
  const linked = selected.length + files.length
  const canGuide = ai && (books.length > 0 || files.some(f => f.status === 'ready') || history.length > 0)
  const planning = canGuide && guided

  useEffect(() => { textRef.current = text }, [text])

  function accept(data: Conversation, switchTo = false) {
    if (!mounted.current) return
    // 首次进入和切换会话都要等历史消息到达，再在该次渲染后定位到底部。
    if (switchTo) scroll.current = 'end'
    activeRun.current = data.run?.status === 'running' ? data.run.id : null
    setChat(old => switchTo ? data : combine(old, data))
    onSelect(data.id)
    const { id, title, updated } = data
    setHistory(items => [{ id, title: title || data.run?.text.slice(0, 32) || '', updated }, ...items.filter(h => h.id !== id)]
      .sort((a, b) => b.updated.localeCompare(a.updated)))
  }

  useEffect(() => {
    mounted.current = true
    let live = true
    async function load() {
      try {
        const items = await api<ChatItem[]>('/chats')
        if (!live) return
        setHistory(items)
        const id = items.find(h => h.id === initialId)?.id ?? items[0]?.id
        if (id) {
          const data = await api<Conversation>('/chats/' + id)
          if (live) accept(data, true)
        }
      } catch (e) { if (live) setError(message(e)) }
      finally { if (live) setBusy('') }
    }
    load()
    return () => { live = false; mounted.current = false }
  }, [])

  useEffect(() => {
    if (!chat || !parsing) return
    let live = true
    let timer = 0
    const poll = async () => {
      try {
        const next = await api<Conversation>('/chats/' + chat.id)
        if (!live) return
        if (!next.files.some(f => f.status === 'pending')) {
          accept(next)
          setError('')
          return
        }
      } catch (e) { if (live) setError(message(e)) }
      if (live) timer = window.setTimeout(poll, 1200)
    }
    timer = window.setTimeout(poll, 450)
    return () => { live = false; window.clearTimeout(timer) }
  }, [chat?.id, parsing])

  useLayoutEffect(() => {
    const box = list.current
    if (!box || scroll.current === null) return
    const mode = scroll.current
    if (typeof mode === 'number') box.scrollTop += box.scrollHeight - mode
    else if (mode === 'reply' && box.lastElementChild) {
      const last = box.lastElementChild.getBoundingClientRect()
      box.scrollTop += last.top - box.getBoundingClientRect().top - 16
    } else box.scrollTop = box.scrollHeight
    scroll.current = null
  }, [chat, pending, busy])

  function close() { setPanel(null); setError('') }
  function show(next: Panel) { setError(''); setPanel(next) }
  async function run(label: string, task: () => Promise<void>) {
    if (busy) return
    setBusy(label); setError('')
    try { await task() }
    catch (e) { setError(message(e)) }
    finally { setBusy('') }
  }

  function choose(id: number | null) {
    if (busy) return
    close()
    if (id === chat?.id) {
      const log = list.current
      if (log) log.scrollTop = log.scrollHeight
      return
    }
    setGuided(false)
    drafts.current.set(chat?.id ?? 0, text)
    if (!id) {
      activeRun.current = null
      setText(drafts.current.get(0) ?? '')
      setChat(null); onSelect(null); input.current?.focus()
      return
    }
    run('正在打开对话…', async () => {
      const next = await api<Conversation>('/chats/' + id)
      setText(drafts.current.get(id) ?? '')
      accept(next, true)
    })
  }

  async function ensureChat() {
    if (chat) return chat
    const created = await api<Conversation>('/chats', 'POST', {})
    drafts.current.delete(0)
    accept(created, true)
    return created
  }

  function change(label: string, path: string, values: object, method = 'POST') {
    if (disabled) return
    run(label, async () => {
      const current = await ensureChat()
      const next = await api<Conversation>('/chats/' + current.id + path, method, { ...values, revision: current.revision })
      if (method === 'POST') scroll.current = 'reply'
      accept(next); close()
    })
  }

  function send(content = text.trim()) {
    if (!ai || busy || parsing || !content || (task && !running)) return
    scroll.current = 'end'
    setPending(content)
    if (running && chat && task) {
      steering.current = task.id
      run('正在补充要求…', async () => {
        const path = '/chats/' + chat.id
        try {
          const next = await api<ChatRun>(path + '/runs/' + task.id + '/steer', 'POST',
            { revision: chat.revision, text: content })
          scroll.current = 'end'
          accept({ ...chat, run: next })
          setText('')
          input.current?.focus()
        } catch (e) {
          // 回答可能恰好先完成。同步实际进度，未确认的文字仍留在输入框。
          const latest = await api<Conversation>(path).catch(() => null)
          if (latest) accept(latest)
          throw e
        } finally {
          steering.current = null
          setPending('')
        }
      })
      return
    }
    run('正在发送…', async () => {
      try {
        const current = await ensureChat()
        const next = await api<ChatRun>('/chats/' + current.id + '/runs', 'POST',
          { revision: current.revision, text: content, guided: planning })
        scroll.current = 'end'
        accept({ ...current, run: next })
        setText('')
      }
      finally { setPending('') }
    })
  }
  function quickAction(action: string) {
    if (textRef.current.trim()) {
      setText(current => current ? current + '\n\n' + action : action)
      input.current?.focus()
      return
    }
    send(action)
  }
  function stop() {
    if (!chat || !task || !running) return
    run('正在停止…', async () => {
      const next = await api<ChatRun>('/chats/' + chat.id + '/runs/' + task.id + '/stop', 'POST')
      if (next.status === 'completed' || !next.can_resume) {
        accept(await api<Conversation>('/chats/' + chat.id))
      } else {
        scroll.current = 'end'
        accept({ ...chat, run: next })
      }
    })
  }
  function resume() {
    if (!chat || !task) return
    run('正在继续…', async () => {
      const next = await api<ChatRun>('/chats/' + chat.id + '/runs/' + task.id + '/resume', 'POST')
      scroll.current = 'end'
      accept({ ...chat, run: next })
    })
  }
  function dismiss(edit: boolean) {
    if (!chat || !task) return
    run('正在收起…', async () => {
      await api('/chats/' + chat.id + '/runs/' + task.id, 'DELETE')
      accept({ ...chat, run: null })
      if (edit) {
        setText([task.text, ...task.supplements, text.trim()].filter(Boolean).join('\n\n'))
        setGuided(task.guided)
        input.current?.focus()
      }
    })
  }
  function finished(id: number, next: Conversation) {
    // 旧回答结束时的刷新不能覆盖插话后的新回答，也不能把用户拉回上一段对话。
    if (activeRun.current !== id || steering.current === id) return
    const log = list.current
    if (log && log.scrollHeight - log.scrollTop - log.clientHeight < 80) {
      scroll.current = next.run ? 'end' : 'reply'
    }
    accept(next)
  }
  function upload(file: File) {
    if (disabled) return
    if (file.size > 4 * 1024 * 1024) { setError('单个文件不能超过 4 MB。'); return }
    run('正在上传附件…', async () => {
      const current = await ensureChat()
      const url = '/chats/' + current.id + '/files?revision=' + current.revision + '&name=' + encodeURIComponent(file.name)
      accept(await api<Conversation>(url, 'POST', file))
    })
  }
  function openFile(file: ChatFile) {
    if (!chat) return
    run('正在打开附件…', async () => {
      const data = await api<{ name: string; body: string }>('/chats/' + chat.id + '/files/' + file.id)
      show({ kind: 'source', title: data.name, text: data.body, file: true })
    })
  }
  function removeFile(id: number) {
    if (!chat) return
    run('正在移除…', async () => {
      accept(await api<Conversation>('/chats/' + chat.id + '/files/' + id + '?revision=' + chat.revision, 'DELETE'))
    })
  }
  function source(ref: ChatSource) {
    if (!chat) return
    run('正在查阅原文…', async () => {
      const data = await api<{heading: string; body: string}>(['/chats', chat.id, 'sources', ref.kind, ref.id, ref.number].join('/'))
      show({ kind: 'source', title: ref.title + ' · 第 ' + ref.number + ' 段', text: data.heading + '\n\n' + data.body })
    })
  }
  function remove() {
    if (!chat) return
    run('正在删除…', async () => {
      await api('/chats/' + chat.id + '?revision=' + chat.revision, 'DELETE')
      setHistory(items => items.filter(h => h.id !== chat.id))
      drafts.current.delete(chat.id)
      activeRun.current = null
      setChat(null); setText(''); onSelect(null); close()
    })
  }
  function openPractice() {
    if (!chat || !selected.length) {
      if (files.some(f => f.status === 'ready')) {
        setError('先点击附件，存为资料后就能按考点测验。')
      } else if (books.length) show({ kind: 'books' })
      else setError('先添加附件并存为资料，或新建资料。')
      return
    }
    run('正在读取练习记录…', async () => {
      const options = await api<QuizBook[]>('/chats/' + chat.id + '/topics')
      show({ kind: 'practice', options })
    })
  }
  function practice(topic_id: number) { change('正在准备题目…', '/practice', { topic_id }) }
  function graded(thread: Thread) {
    setChat(current => {
      if (!current || !current.messages.some(m => m.thread?.id === thread.id)) return current
      return { ...current, revision: current.revision + 1,
        messages: current.messages.map(m => m.thread?.id === thread.id ? { ...m, thread } : m) }
    })
  }
  function earlier() {
    if (!chat) return
    run('正在打开更早的消息…', async () => {
      const page = await api<ChatHistory>('/chats/' + chat.id + '/messages?before=' + chat.messages[0].id)
      scroll.current = list.current?.scrollHeight ?? 0
      setChat(old => old && { ...old, messages: [...page.messages, ...old.messages], more: page.more })
    })
  }
  function reload() {
    if (!chat) { window.location.reload(); return }
    run('正在重新载入…', async () => {
      const next = await api<Conversation>('/chats/' + chat.id)
      accept(next, true)
    })
  }
  function memory() {
    if (chat) show({ kind: 'memory' })
    else run('正在读取学习偏好…', async () => {
      await ensureChat()
      show({ kind: 'memory' })
    })
  }
  const selectBooks = () => show({ kind: 'books' })
  const newDraft = () => show({ kind: 'save', draft: { title: '', markdown: '', material_id: null } })
  const blank = !chat?.messages.length && !pending && !busy && !task
  // 输入框每次按键都会更新。消息与可用操作未变化时，保留原有的阅读和答题组件。
  const rows = useMemo(() => chat?.messages.map(item =>
    <div className="chat-message-anchor" key={item.id} ref={node => {
      if (node) rowRefs.current.set(item.id, node)
      else rowRefs.current.delete(item.id)
    }}>
      <ChatRow item={item} disabled={disabled} onGraded={graded}
        onDraft={draft => show({kind:'save', draft})} onSource={source} onPractice={practice} onRead={onRead}
        onMemory={memory} onQuickAction={quickAction}/>
    </div>
  ), [chat, disabled, onRead])

  return <>
    {sidebar && createPortal(<>
      <div className="chat-history-heading">
        <h2>会话记录</h2>
        <Button size="sm" variant="secondary" disabled={!!busy} onClick={() => choose(null)}><Plus/>新对话</Button>
      </div>
      <HistoryList history={history} current={chat?.id} onChoose={choose} busy={busy}/>
    </>, sidebar)}
    <section className="chat-main" aria-label="学习对话">
      <header className="chat-header">
        <Button className="chat-compact" size="icon" variant="ghost" disabled={!!busy} aria-label="最近对话" onClick={() => show({kind:'history'})}><History/></Button>
        <h1 className="min-w-0 flex-1 truncate">{chat?.title || '学习对话'}</h1>
        <Button size="sm" variant="ghost" disabled={disabled} onClick={memory}><NotebookPen/>对话记忆</Button>
        <Button className="chat-compact" size="icon" variant="secondary" disabled={!!busy} aria-label="新对话" onClick={() => choose(null)}><Plus/></Button>
      </header>

      <div className="chat-reading">
        {chat && <ChatBookmarks key={chat.id} messages={chat.messages} log={list} rows={rowRefs}/>}
        <div className="chat-log" ref={list} role="log" aria-label="对话记录">
          {chat?.more && <button className="chat-earlier" disabled={disabled} onClick={earlier}>查看更早的消息</button>}
          {blank && <div className="chat-welcome">
            <span><Leaf size={26}/></span>
            <h2>{linked ? '从哪里开始聊？' : '今天想弄懂什么？'}</h2>
            <p>{linked ? '我会优先参考你选的资料和附件。' : '可以直接问我学过什么、哪里还需要练习。'}</p>
            <div>
              {(linked ? ['帮我梳理这份内容的重点', '考考我，先从薄弱处开始', '把重点整理成一份新笔记']
                : ['我有哪些课程？', '最近哪些题没答好？', '根据学习进度制定一周计划']).map(s =>
                <button key={s} onClick={() => { setText(s); input.current?.focus() }}><MessagesSquare size={14}/>{s}</button>)}
            </div>
          </div>}
          {rows}
          {pending && !task && <div className="chat-bubble">{pending}</div>}
          {chat && task && <ChatRunView key={task.id + task.status} cid={chat.id} initial={task} busy={!!busy}
            pending={pending} onUpdate={finished} onResume={resume} onDismiss={dismiss}/>}
        </div>
      </div>

      <div className="chat-dock">
        {!panel && busy && <div className="chat-status" role="status"><LoaderCircle size={15} className="spin-icon"/>{busy}</div>}
        {!panel && error && <div className="chat-status" role="alert">{error}
          <button className="shrink-0 underline" disabled={!!busy} onClick={reload}>重新载入</button>
          <button aria-label="关闭提示" onClick={() => setError('')}><X size={15}/></button>
        </div>}
        {!!linked && <div className="chat-links">
          {selected.map(b => <button key={b.id} disabled={disabled} onClick={selectBooks} title={b.title}><BookOpen size={14}/><span>{b.title}</span></button>)}
          {files.map(f => <div className="chat-file" key={f.id}>
            <button disabled={disabled || f.status !== 'ready'} onClick={() => openFile(f)} title={f.name}>
              {f.status === 'pending' ? <LoaderCircle size={14} className="spin-icon"/> : <FileText size={14}/>}
              <span>{f.name}</span>{f.status === 'pending' ? '读取中…' : f.error ? '读取失败' : '查看'}
            </button>
            <button aria-label={'移除 ' + f.name} disabled={disabled} onClick={() => removeFile(f.id)}><X size={13}/></button>
          </div>)}
        </div>}
        {files.map(f => f.error && <p key={f.id} role="alert" className="mb-2 text-xs text-red-700">{f.error}</p>)}
        {canGuide && !task && <div className="chat-mode">
          <button disabled={disabled} aria-pressed={planning} onClick={() => setGuided(value => !value)}>
            <ListChecks size={15}/>分步学习{planning && <span>已开启</span>}
          </button>
          <span>{planning ? '先安排步骤，再逐项查阅和回答。' : '适合比较资料、查漏补缺。'}</span>
        </div>}
        <div className="chat-composer" onDragOver={e => e.preventDefault()} onDrop={e => {
          e.preventDefault()
          if (e.dataTransfer.files.length > 1) setError('请一次添加一个文件。')
          else if (e.dataTransfer.files[0]) upload(e.dataTransfer.files[0])
        }}>
          <textarea ref={input} aria-label={running ? '补充要求' : '给拾知发消息'} maxLength={6000} rows={2}
            placeholder={task ? (running ? '随时补充要求，例如「换成面试题，先别给答案」' : '请先继续、修改问题或放弃。') :
              ai ? '继续聊，或告诉我想整理什么…' : '暂时无法对话，可以添加资料或做测验'}
            readOnly={!!pending || (!!task && !running)} value={pending ? '' : text} onChange={e => setText(e.target.value)}
            onKeyDown={e => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing && e.keyCode !== 229) {
                e.preventDefault(); send()
              }
            }}/>
          {running ? <div className="chat-steer">
            <span>可直接调整这次回答</span>
            <Button size="sm" variant="outline" disabled={!!busy} onClick={stop} aria-label="停止回答">
              {busy && !pending ? <LoaderCircle className="spin-icon"/> : <Square fill="currentColor"/>}停止
            </Button>
            <Button size="sm" disabled={!canSend} onClick={() => send()} aria-label="发送补充">
              {pending ? <LoaderCircle className="spin-icon"/> : <ArrowUp/>}补充
            </Button>
          </div> : <div className="chat-tools">
            <input hidden ref={picker} type="file" accept=".txt,.md,.markdown,.pdf,.docx" onChange={e => {
              const file = e.target.files?.[0]
              e.target.value = ''
              if (file) upload(file)
            }}/>
            <button disabled={disabled || files.length >= 4} onClick={() => picker.current?.click()} title="支持 Markdown、TXT、PDF、DOCX，单个文件最多 4 MB"><Paperclip/>附件</button>
            <button disabled={disabled} onClick={selectBooks}><LibraryBig/>选资料</button>
            <button disabled={disabled} onClick={newDraft}><FilePlus2/>写资料</button>
            <button disabled={disabled} onClick={openPractice}><Target/>测一测</button>
            <Button size="icon" disabled={!canSend} onClick={() => send()} aria-label="发送消息">
              {pending ? <LoaderCircle className="spin-icon"/> : <ArrowUp/>}
            </Button>
          </div>}
        </div>
        <p className="chat-hint">{running ? 'Enter 补充，Shift + Enter 换行。要求有冲突时，以最后一次补充为准。' :
          task ? '停止后可以继续，已发送的内容无法撤回。' :
          <>AI 可查阅你的课程、资料、练习、历史对话和附件。<span> Enter 发送，Shift + Enter 换行</span></>}</p>
      </div>
    </section>
    {panel && <ChatDialogs key={panel.kind} panel={panel} history={history} chat={chat} books={books} busy={busy} error={error}
      onClose={close} onChange={show} onChoose={choose} onDelete={remove} onPractice={practice}
      onSave={draft => change('正在保存并整理考点…', '/save', draft)}
      onPreferences={prefs => change('正在保存记忆…', '', prefs, 'PUT')}
      onBooks={material_ids => change('正在更新资料…', '/materials', { material_ids }, 'PUT')}/>}
  </>
}
