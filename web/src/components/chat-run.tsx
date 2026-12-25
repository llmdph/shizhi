import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Check, Circle, CircleAlert, Leaf, LoaderCircle, PencilLine, Play, X } from 'lucide-react'
import { api, message, type ChatRun, type Conversation, type StudyStep } from '@/api'
import { Button } from './ui/button'

export function StudySteps({ steps, running = false }: { steps: StudyStep[]; running?: boolean }) {
  const current = running ? steps.findIndex(s => !s.done) : -1
  return <ol className="chat-steps">
    {steps.map((step, i) => <li key={i} data-current={i === current}>
      {step.ok === false ? <CircleAlert/> : step.done ? <Check/> :
        i === current ? <LoaderCircle className="spin-icon"/> : <Circle/>}
      {step.label}
      {step.ok === false ? <small>没有找到</small> :
        step.count != null && <small>{step.count} 项</small>}
    </li>)}
  </ol>
}

type Props = {
  cid: number
  initial: ChatRun
  busy: boolean
  pending: string
  onUpdate: (id: number, chat: Conversation) => void
  onResume: () => void
  onDismiss: (edit: boolean) => void
}

// 只有这一小块订阅当前回答，增量文字不会触发整页和历史消息重绘。
export function ChatRunView({ cid, initial, busy, pending, onUpdate, onResume, onDismiss }: Props) {
  const [state, setState] = useState(initial)
  const [offline, setOffline] = useState('')
  const [retry, setRetry] = useState(0)
  const box = useRef<HTMLDivElement>(null)
  const follow = useRef(true)
  const update = useRef(onUpdate)
  useLayoutEffect(() => { update.current = onUpdate })
  const running = initial.status === 'running'

  useEffect(() => {
    if (!running) return
    let live = true
    let ended = false
    let revision = 0
    const path = '/chats/' + cid
    const events = new EventSource('./api' + path + '/runs/' + initial.id + '/events')
    async function refresh() {
      const check = ++revision
      try {
        const latest = await api<Conversation>(path)
        if (live && check === revision && (latest.run?.id !== initial.id || latest.run?.status !== 'running')) {
          events.close()
          update.current(initial.id, latest)
        }
      } catch (e) { if (live && check === revision) setOffline(message(e)) }
    }
    events.onmessage = event => {
      if (!live || ended) return
      const next = JSON.parse(event.data)
      setOffline('')
      if (next.status === 'running') setState(next)
      else {
        ended = true
        events.close()
        void refresh()
      }
    }
    events.onerror = () => {
      if (!live || ended) return
      setOffline(events.readyState === EventSource.CLOSED ? '连接中断，进度已保留。' : '正在重新连接…')
      void refresh()
    }
    return () => { live = false; events.close() }
  }, [cid, initial.id, running, retry])

  useLayoutEffect(() => {
    const log = box.current?.parentElement
    if (!log) return
    function position() {
      if (log) follow.current = log.scrollHeight - log.scrollTop - log.clientHeight < 80
    }
    log.addEventListener('scroll', position, { passive: true })
    return () => log.removeEventListener('scroll', position)
  }, [])
  useLayoutEffect(() => {
    const log = box.current?.parentElement
    if (log && follow.current) log.scrollTop = log.scrollHeight
  }, [state, offline])

  const info = running ? state : initial
  const doneSteps = info.steps_done ?? info.steps.filter(step => step.done).length
  const totalSteps = info.steps_total ?? info.steps.length
  const evidenceCount = info.evidence_count ?? info.steps.reduce((sum, step) => sum + (step.count ?? 0), 0)
  const hint = running
    ? info.stage.includes('核对')
      ? '正在确认找到的内容能否支持你的问题。'
      : info.stage.includes('换个角度')
        ? '前面的内容还不够，正在换一种说法继续查找。'
        : evidenceCount
          ? `已经找到 ${evidenceCount} 处相关内容，正在组织回答。`
          : info.guided && totalSteps
            ? `已完成 ${doneSteps} / ${totalSteps} 个步骤。`
            : '正在理解你的要求。'
    : ''
  return <>
    <div className="chat-bubble">{initial.text}</div>
    {initial.supplements.map((text, index) =>
      <div className="chat-bubble chat-supplement" key={index}><small>补充</small>{text}</div>)}
    {pending && <div className="chat-bubble chat-supplement"><small>正在补充</small>{pending}</div>}
    <div className="chat-reply chat-run" ref={box}>
      <span className="chat-leaf"><Leaf size={16}/></span>
      <div className="min-w-0 flex-1">
        <div className="chat-run-stage" role="status">
          {running ? <><LoaderCircle className="spin-icon" size={15}/>{pending ? '正在调整回答' : info.stage}</> :
            info.status === 'stopped' ? '已停止回答' : info.status === 'interrupted' ? '回答中断' : '暂时无法完成回答'}
        </div>
        {running && <p className="chat-run-hint" aria-live="polite">{hint}</p>}
        {running && info.guided && !!info.steps.length && <p className="chat-plan-title">这轮会按下面的步骤处理</p>}
        {!!info.steps.length && <StudySteps steps={info.steps} running={running}/>}
        {running && !pending && info.preview && <div className="chat-preview" aria-live="off">{info.preview}</div>}
        {offline && <p className="mt-2 text-sm">{offline}
          <button className="ml-2 underline" onClick={() => { setOffline(''); setRetry(n => n + 1) }}>重新连接</button>
        </p>}
        {!running && <>
          <p className="my-3 text-sm text-muted-foreground">{!info.can_resume
            ? '对话内容有变化，请重新编辑后发送。'
            : info.error || '可以从已完成的步骤继续，或修改问题再问。'}</p>
          <div className="flex flex-wrap gap-2">
            {info.can_resume && <Button size="sm" disabled={busy} onClick={onResume}><Play/>继续回答</Button>}
            <Button size="sm" variant="outline" disabled={busy} onClick={() => onDismiss(true)}><PencilLine/>修改问题</Button>
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => onDismiss(false)}><X/>放弃</Button>
          </div>
        </>}
      </div>
    </div>
  </>
}
