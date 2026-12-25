import { useState } from 'react'
import { Check, ChevronRight, LoaderCircle, Search } from 'lucide-react'
import type { Book, ChatItem, ChatPreferences, Conversation, Draft, QuizBook } from '@/api'
import { shortDate } from '@/api'
import { Dialog, DialogContent, DialogTitle } from './ui/dialog'
import { Button } from './ui/button'
import { ChatMemory } from './chat-memory'

export type Panel =
  | { kind: 'history' | 'memory' | 'delete' | 'books' }
  | { kind: 'save'; draft: Draft }
  | { kind: 'practice'; options: QuizBook[] }
  | { kind: 'source'; title: string; text: string; file?: boolean }

type Props = {
  panel: Panel
  chat: Conversation | null
  books: Book[]
  history: ChatItem[]
  busy: string
  error: string
  onClose: () => void
  onChoose: (id: number | null) => void
  onChange: (panel: Panel) => void
  onSave: (data: Draft) => void
  onBooks: (ids: number[]) => void
  onPreferences: (data: ChatPreferences) => void
  onPractice: (id: number) => void
  onDelete: () => void
}

export function HistoryList({ history, current, onChoose, busy }: {
  history: ChatItem[]; current?: number; onChoose: Props['onChoose']; busy: string
}) {
  const [search, setSearch] = useState('')
  const term = search.trim().toLowerCase()
  const visible = term ? history.filter(item => (item.title || '新对话').toLowerCase().includes(term)) : history
  return <>
    <label className="chat-history-search">
      <Search size={15} aria-hidden="true"/>
      <input className="input" type="search" aria-label="搜索对话" value={search}
        onChange={e => setSearch(e.target.value)} placeholder="搜索对话"/>
    </label>
    <div className="chat-history-list">
      {visible.map(item => <button key={item.id} aria-pressed={current === item.id} title={item.title || '新对话'}
        disabled={!!busy} onClick={() => onChoose(item.id)}>
        <span className="truncate">{item.title || '新对话'}</span>
        <time dateTime={item.updated}>{shortDate(item.updated)}</time>
      </button>)}
      {!visible.length && !busy && <p className="px-2 py-4 text-sm text-muted-foreground">
        {term ? '没有匹配的对话' : '对话会保存在这里。'}
      </p>}
    </div>
  </>
}

export function ChatDialogs({ panel, chat, books, history, busy, error, onClose, onChange, onSave,
  onChoose, onBooks, onPreferences, onPractice, onDelete }: Props) {
  const draft = panel.kind === 'save' ? panel.draft : null
  const [title, setTitle] = useState(draft?.title ?? chat?.title ?? '')
  const [text, setText] = useState(draft?.markdown ?? '')
  const [ids, setIds] = useState(chat?.materials.map(b => b.id) ?? [])
  const [target, setTarget] = useState(draft?.material_id ?? 0)
  const [search, setSearch] = useState('')
  const allowed = !target || ids.includes(target)
  const titles = {
    history: '最近对话', books: '选择参考资料', memory: '对话记忆', delete: '删除这段对话？',
    practice: '检查掌握情况', source: '查看原文', save: '保存到资料库',
  }
  const filtered = books.filter(b => b.title.toLowerCase().includes(search.trim().toLowerCase()))
  return <Dialog open onOpenChange={value => { if (!value && !busy) onClose() }}>
    <DialogContent aria-busy={!!busy} aria-describedby={undefined} className="chat-dialog">
      <DialogTitle className="mb-5 pr-9 text-xl font-semibold">{titles[panel.kind]}</DialogTitle>
      <fieldset disabled={!!busy} className="min-w-0 space-y-4">
        {panel.kind === 'history' && <HistoryList history={history} current={chat?.id} onChoose={onChoose} busy={busy}/>}
        {panel.kind === 'books' && <>
          <p className="text-sm leading-6 text-muted-foreground">选中的资料会优先用于问答，也可以用来测验。不选资料时，仍能查阅整个资料库。</p>
          <input className="input" type="search" aria-label="搜索资料" placeholder="按名称搜索" value={search} onChange={e => setSearch(e.target.value)}/>
          <div className="max-h-[43dvh] space-y-1 overflow-y-auto">
            {filtered.map(b => {
              const checked = ids.includes(b.id)
              return <button key={b.id} aria-pressed={checked} className="chat-option"
                disabled={!checked && ids.length >= 4}
                onClick={() => setIds(checked ? ids.filter(id => id !== b.id) : [...ids, b.id])}>
                <span>{b.title}</span>{checked && <Check size={16}/>}
              </button>
            })}
            {!filtered.length && <p className="py-5 text-center text-sm text-muted-foreground">{books.length ? '没有匹配的资料' : '可以先添加附件，或新建一份资料。'}</p>}
          </div>
          <div className="flex items-center justify-between gap-3">
            <span className="text-sm text-muted-foreground">已选 {ids.length} / 4 份</span>
            <Button onClick={() => onBooks(ids)}>确认选择</Button>
          </div>
        </>}
        {panel.kind === 'memory' && chat && <ChatMemory chat={chat} onSave={onPreferences}
          onDelete={() => onChange({ kind: 'delete' })}/>}
        {panel.kind === 'delete' && <>
          <p className="text-sm leading-7 text-muted-foreground">消息、纪要、对话附件和源自这段对话的长期记忆会永久删除。手写偏好、已保存的资料、测验记录和复习计划将保留。</p>
          <div className="flex justify-end gap-3"><Button variant="outline" onClick={onClose}>取消</Button><Button variant="destructive" onClick={onDelete}>删除对话</Button></div>
        </>}
        {panel.kind === 'source' && <>
          <h3 className="[overflow-wrap:anywhere]">{panel.title}</h3>
          <div className="max-h-[48dvh] overflow-y-auto rounded-xl bg-muted p-4 text-sm leading-7 whitespace-pre-wrap [overflow-wrap:anywhere]">{panel.text}</div>
          {panel.file && <p className="text-xs leading-5 text-muted-foreground">在其他对话中也可以询问这份附件。移除后，已有消息和纪要仍会保留。</p>}
          <Button className="w-full" onClick={() => onChange({kind:'save', draft: {
            title: panel.title.replace(/\.(docx|pdf|txt|md|markdown)$/i, '').slice(0, 100), markdown: panel.text, material_id: null,
          }})}>存为资料</Button>
        </>}
        {panel.kind === 'save' && <>
          <label className="field"><span>保存位置</span>
            <select className="input" value={target} onChange={e => setTarget(Number(e.target.value))}>
              <option value={0}>新建资料并用于当前对话</option>
              {!allowed && <option value={target} disabled>原资料已取消关联</option>}
              {chat?.materials.map(b => <option key={b.id} value={b.id}>补充到《{b.title}》末尾</option>)}
            </select>
          </label>
          <label className="field"><span>{target ? '新增章节标题' : '资料名称'}</span>
            <input className="input" maxLength={100} value={title} onChange={e => setTitle(e.target.value)}/></label>
          <label className="field"><span>{target ? '新增内容' : '正文'}</span>
            <textarea className="input min-h-[26dvh] resize-y leading-6" maxLength={80000} value={text} onChange={e => setText(e.target.value)}/></label>
          <p className="text-xs leading-5 text-muted-foreground">{target ? '只追加以上章节，保留原文、成绩和复习安排。' : '要补充已有资料，请先在对话中选择它。'}确认后会根据正文整理新考点。</p>
          <Button className="w-full" disabled={!allowed || !title.trim() || !text.trim()}
            onClick={() => onSave({ title, markdown: text, material_id: target || null })}>{target ? '确认补充' : '确认保存'}</Button>
        </>}
        {panel.kind === 'practice' && <>
          <p className="text-sm leading-6 text-muted-foreground">选择一个考点在对话里作答。只有提交测验回答才会计分，聊天内容不计分。</p>
          <input className="input" type="search" aria-label="搜索考点" placeholder="搜索考点" value={search} onChange={e => setSearch(e.target.value)}/>
          {panel.options.map(b => <section key={b.id}>
            <h3 className="mb-2 text-sm [overflow-wrap:anywhere]">{b.title} · {b.mastered}/{b.total} 已达标</h3>
            {b.topics.filter(t => t.title.toLowerCase().includes(search.trim().toLowerCase())).map(t =>
              <button key={t.id} className="chat-option" onClick={() => onPractice(t.id)}>
                <span>{t.title}<small className="mt-1 block text-xs text-muted-foreground">{t.last_score == null ? '还没测过' : '上次 ' + t.last_score + ' 分 · 建议 ' + t.due + ' 复习'}</small></span>
                <ChevronRight size={16}/>
              </button>)}
          </section>)}
        </>}
      </fieldset>
      {busy && <p className="action-status sticky bottom-0 mt-3" role="status"><LoaderCircle className="spin-icon" size={16}/>{busy}</p>}
      {error && <p role="alert" className="mt-3 text-sm text-red-700">{error}</p>}
    </DialogContent>
  </Dialog>
}
