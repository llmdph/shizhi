import { useEffect, useState } from 'react'
import { LoaderCircle, PencilLine, Trash2, Undo2 } from 'lucide-react'
import { api, message, shortDate, type ChatPreferences, type Conversation, type LearningProfile } from '@/api'
import { Button } from './ui/button'

const categories = { goal: '学习目标', preference: '学习偏好', gap: '待巩固' }

type Props = {
  chat: Conversation
  onSave: (data: ChatPreferences) => void
  onDelete: () => void
}

export function ChatMemory({ chat, onSave, onDelete }: Props) {
  const [local, setLocal] = useState(false)
  const [title, setTitle] = useState(chat.title)
  const [pinned, setPinned] = useState(chat.pinned)
  const [shared, setShared] = useState(chat.shared)
  const [memory, setMemory] = useState(chat.memory)
  const [profile, setProfile] = useState<LearningProfile | null>(null)
  const [enabled, setEnabled] = useState(false)
  const [changes, setChanges] = useState<Record<number, string | null>>({})
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)

  useEffect(() => {
    let live = true
    api<LearningProfile>('/chats/' + chat.id + '/memories').then(data => {
      if (live) { setProfile(data); setEnabled(data.enabled) }
    }).catch(e => { if (live) setError(message(e)) })
    return () => { live = false }
  }, [chat.id, retry])

  const edits = (profile?.items ?? []).filter(item => item.id in changes && changes[item.id] !== item.content)
    .map(({ id, updated }) => ({ id, updated, content: changes[id]?.trim() ?? null }))
  const invalid = edits.some(edit => edit.content === '')
  function save() {
    const learning = profile && (edits.length || enabled !== profile.enabled)
      ? { version: profile.version, enabled, edits } : undefined
    onSave({ title, pinned, memory, shared, learning })
  }
  function reset(id: number) {
    const next = { ...changes }
    delete next[id]
    setChanges(next)
  }
  return <>
    <div className="memory-tabs">
      <button aria-pressed={!local} onClick={() => setLocal(false)}>长期记忆</button>
      <button aria-pressed={local} onClick={() => setLocal(true)}>本次对话</button>
    </div>
    {local ? <>
      <label className="field"><span>对话名称</span><input className="input" placeholder="默认用第一个问题命名" maxLength={64} value={title} onChange={e => setTitle(e.target.value)}/></label>
      <label className="field"><span>固定约定 · 只用于这段对话</span>
        <textarea className="input min-h-24" placeholder="例如，我在准备后端面试，请多用场景题。" maxLength={1500}
          value={pinned} onChange={e => setPinned(e.target.value)}/></label>
      <label className="field"><span>对话纪要 · 每轮交流后自动更新</span>
        <textarea className="input min-h-36" maxLength={1400} value={memory} onChange={e => setMemory(e.target.value)} placeholder="聊过之后，这里会记录目标、疑问和进展。"/></label>
      <p className="text-xs leading-5 text-muted-foreground">修改纪要会保留聊天记录，之后仍可回看本次对话中的消息。</p>
    </> : <>
      {error ? <p role="alert" className="text-sm text-red-700">{error}
        <button className="ml-2 underline" onClick={() => { setError(''); setRetry(n => n + 1) }}>重试</button>
      </p> : !profile ? <p className="action-status" role="status"><LoaderCircle className="spin-icon" size={15}/>正在读取长期记忆…</p>
        : <>
          <div className="memory-toggle">
            <label><input type="checkbox" checked={enabled} onChange={e => setEnabled(e.target.checked)}/>自动记住学习信息</label>
            <p>{enabled ? '从你的发言和测验中记下目标、偏好和薄弱点，之后的对话会参考相关内容。测验达标后会移除对应的薄弱点。'
              : '暂停新增和使用长期记忆。已有内容会保留，手写偏好、对话纪要和正常测验不受影响。'}</p>
          </div>
          {profile.items.length ? <div className="memory-list">
            {profile.items.map(item => {
              const value = changes[item.id]
              const source = item.material_title != null
                ? '测验 · ' + item.material_title + (item.score != null ? ' · ' + item.score + ' 分' : '')
                : '对话 · ' + (item.chat_title || '未命名')
              return <div className="memory-item" key={item.id}>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <strong>{categories[item.kind]}</strong>
                    <span className="truncate" title={source}>{source}</span>
                    <time className="shrink-0">{shortDate(item.updated)}</time>
                    {item.corrected && <span className="shrink-0">已修正</span>}
                  </div>
                  {value === null ? <p className="text-muted-foreground">保存后删除</p> :
                    value === undefined ? <p>{item.content}</p> :
                    <textarea autoFocus className="input mt-2" aria-label={'修改' + categories[item.kind]} rows={2}
                      value={value} maxLength={120} onChange={e => setChanges({ ...changes, [item.id]: e.target.value })}/>}
                </div>
                {value !== undefined ? <Button size="icon" variant="ghost" aria-label="撤销修改" title="撤销修改" onClick={() => reset(item.id)}><Undo2/></Button>
                  : <Button size="icon" variant="ghost" aria-label="修改这条记忆" title="修改" onClick={() => setChanges({ ...changes, [item.id]: item.content })}><PencilLine/></Button>}
                {value !== null && <Button size="icon" variant="ghost" aria-label="删除这条记忆" title="删除" onClick={() => setChanges({ ...changes, [item.id]: null })}><Trash2/></Button>}
              </div>
            })}
          </div> : <p className="text-sm text-muted-foreground">还没有长期记忆。可以从「我的目标是通过后端面试」开始聊。</p>}
        </>}
      <label className="field"><span>手写偏好 · 所有对话优先参考</span>
        <textarea className="input min-h-20" maxLength={600} value={shared} onChange={e => setShared(e.target.value)}
          placeholder="例如，先讲直觉，再举一个工作中的例子。"/></label>
      <p className="text-xs leading-5 text-muted-foreground">这个学习空间内的对话共用长期记忆。修改或删除记忆会保留原消息和测验记录。</p>
    </>}
    {invalid && <p role="alert" className="text-sm text-red-700">请填写记忆内容，或点击删除。</p>}
    <div className="flex flex-wrap justify-between gap-2">
      <Button variant="ghost" className="text-red-700" onClick={onDelete}><Trash2/>删除对话</Button>
      <Button disabled={invalid} onClick={save}>保存记忆</Button>
    </div>
  </>
}
