import { memo } from 'react'
import { AlertCircle, BookmarkPlus, BookOpen, Check, ChevronRight, Leaf, Target } from 'lucide-react'
import type { ChatMessage, ChatSource, Draft, Thread } from '@/api'
import { FullText } from './material-reader'
import { AnswerBox } from './answer-box'
import { VoiceReview } from './voice-review'
import { ReviewAdvice } from './study-page'
import { Button } from './ui/button'
import { StudySteps } from './chat-run'

type Props = {
  item: ChatMessage
  disabled: boolean
  onDraft: (draft: Draft) => void
  onSource: (source: ChatSource) => void
  onPractice: (topicId: number) => void
  onGraded: (thread: Thread) => void
  onRead: (id: number) => void
  onMemory: () => void
  onQuickAction: (text: string) => void
}

function Quiz({ title, thread, onGraded }: { title: string; thread: Thread; onGraded: Props['onGraded'] }) {
  const last = thread.attempts.at(-1)
  return <div className="chat-quiz">
    <div className="flex items-center gap-2 text-sm font-semibold text-primary"><Target size={17}/>{title}</div>
    <p className="mt-3 font-medium leading-7">{thread.question}</p>
    {thread.attempts.map(attempt => <div className="mt-4 border-t border-[#dfe7db] pt-4" key={attempt.turn}>
      <div className="flex items-start gap-3">
        <p className="min-w-0 flex-1 whitespace-pre-wrap text-sm leading-6">{attempt.answer}</p>
        <span className={'score ' + (attempt.score >= thread.pass_score ? 'score-good' : 'score-low')}>{attempt.score} 分</span>
      </div>
      <p className="mt-2 text-sm leading-6 text-muted-foreground">{attempt.feedback}</p>
      {attempt.voice && <VoiceReview report={attempt.voice}/>}
      {attempt.follow_up && <p className="mt-3 font-medium">{attempt.follow_up}</p>}
    </div>)}
    {thread.state === 'passed' && <p className="mt-3 flex items-center gap-1 text-sm font-semibold text-primary"><Check size={16}/>这项已达标</p>}
    {last && thread.review && <ReviewAdvice plan={thread.review}/>}
    {thread.state === 'asking' && <AnswerBox key={thread.attempts.length} thread={thread} onAnswer={onGraded}/>}
  </div>
}

export const ChatRow = memo(function ChatRow({ item, disabled, onDraft, onGraded, onSource, onPractice, onRead, onMemory, onQuickAction }: Props) {
  if (item.role === 'user') return item.supplement
    ? <div className="chat-bubble chat-supplement"><small>补充</small>{item.content}</div>
    : <div className="chat-bubble">{item.content}</div>
  if (item.role === 'note') return <div className="chat-notice">
    {item.content}
    {item.material_id && <button onClick={() => onRead(item.material_id!)}>读原文 <ChevronRight size={13}/></button>}
  </div>
  if (item.role === 'quiz') return item.thread
    ? <Quiz title={item.content} thread={item.thread} onGraded={onGraded}/>
    : <div className="chat-notice">这道题的原资料已删除。</div>

  const draft = item.draft
  const quiz = item.quiz
  const actions = item.evidence?.status === 'insufficient'
    ? ['换个关键词查找', '按已有内容说明', '继续深入', '整理成笔记']
    : item.evidence?.status === 'partial'
      ? ['补充缺少的依据', '换个例子', '继续深入', '整理成笔记']
      : ['换个例子', '继续深入', '出一道题', '整理成笔记']
  return <article className="chat-reply">
    <span className="chat-leaf"><Leaf size={16}/></span>
    <div className="min-w-0 flex-1">
      {!!item.steps?.length && <details className="chat-step-history">
        <summary>查看 {item.steps.length} 个学习步骤</summary>
        <StudySteps steps={item.steps}/>
      </details>}
      <FullText text={item.content}/>
      {!!item.citations?.length && <div className="chat-citations">
        {item.citations.map(s => <button key={s.ref} disabled={disabled} onClick={() => onSource(s)}>
          <BookOpen size={13}/><span className="truncate">{s.title}</span>第 {s.number} 段
        </button>)}
      </div>}
      {item.evidence?.status === 'supported' && <div className="chat-evidence chat-evidence-ok">
        <Check size={14}/>已找到 {item.evidence.count} 处相关依据
      </div>}
      {item.evidence?.status === 'partial' && <div className="chat-evidence chat-evidence-partial" role="status">
        <AlertCircle size={15}/><span>已找到部分依据，还有内容缺少直接说明。</span>
      </div>}
      {item.evidence?.status === 'insufficient' && <div className="chat-evidence chat-evidence-warning" role="status">
        <AlertCircle size={15}/><span>现有资料没有直接说明这件事，回答只保留了能确认的部分。</span>
      </div>}
      <div className="chat-actions" aria-label="继续操作">
        {actions.map(action => <button key={action} disabled={disabled} onClick={() => onQuickAction(action)}>{action}<ChevronRight size={13}/></button>)}
      </div>
      {draft && <div className="chat-suggestion">
        <p className="text-xs text-muted-foreground">{draft.material_id ? '补充资料草稿' : '新资料草稿'}</p>
        <p className="my-2 font-medium">{draft.title}</p>
        <p className="mb-3 line-clamp-3 whitespace-pre-wrap text-sm text-muted-foreground">{draft.markdown}</p>
        <Button size="sm" variant="secondary" disabled={disabled} onClick={() => onDraft(draft)}>查看并编辑<ChevronRight/></Button>
      </div>}
      {quiz && <Button size="sm" className="mt-3 max-w-full" disabled={disabled} onClick={() => onPractice(quiz.id)}>
        <Target/><span className="truncate">开始测验 · {quiz.title}</span>
      </Button>}
      <div className="chat-foot">
        <button disabled={disabled} onClick={() => onDraft({ title: '', markdown: item.content, material_id: null })}>
          <BookmarkPlus size={14}/>存为资料
        </button>
        {item.lookups?.some(l => l.kind === 'progress') && <span>已查阅练习记录</span>}
        {!!item.remembered && <button disabled={disabled} onClick={onMemory}>
          本轮记下了 {item.remembered} 条学习信息 <ChevronRight size={13}/>
        </button>}
      </div>
    </div>
  </article>
})
