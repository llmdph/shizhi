import { useEffect, useRef, useState } from 'react'
import { ArrowLeft, Check, CircleHelp, FileText, Sparkles, Target } from 'lucide-react'
import { Button } from '@/components/ui/button'
import type { ReviewPlan, Thread } from '@/api'
import { AnswerBox } from './answer-box'
import { VoiceReview } from './voice-review'

export function ReviewAdvice({ plan }: { plan: ReviewPlan }) {
  const reason = !plan.counted
    ? plan.day_rating === 'again' && plan.rating !== 'again'
      ? '经过练习已经答对了。当天第一次没能想起来，建议隔天再练一次。'
      : '当天已经安排过复习，加练不改变日期。'
    : {
        again: '可以继续回答，隔天再回忆一次。',
        hard: '这次回忆有些吃力，建议多巩固一次。',
        good: '这次顺利想起来了，隔一段时间再巩固。',
        easy: '这次一次就答得很完整，可以多隔几天再练。',
      }[plan.rating]
  return <div className="mt-3 text-sm leading-6 text-muted-foreground">
    <p className="font-medium text-primary">本次建议复习日 <time dateTime={plan.due}>{plan.due}</time></p>
    <p>{reason}</p>
  </div>
}

type Props = { initialThread: Thread; backLabel: string; onBack: () => void }
export function StudyPage({ initialThread, backLabel, onBack }: Props) {
  const [thread, setThread] = useState(initialThread)
  const latest = useRef<HTMLDivElement>(null)
  const answered = thread.attempts.length > initialThread.attempts.length
  useEffect(() => {
    if (!answered) return
    const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    latest.current?.scrollIntoView({ block: 'start', behavior: reduceMotion ? 'auto' : 'smooth' })
  }, [thread, answered])
  const currentQuestion = thread.attempts.at(-1)?.follow_up || thread.question
  return <div>
    <button className="back-link" onClick={onBack}><ArrowLeft size={16}/> {backLabel}</button>
    <div className="mx-auto mt-8 max-w-3xl">
      <header className="flex items-center justify-between gap-4">
        <div><p className="eyebrow">主动练习 · {thread.mode === 'ai' ? 'AI 面试官' : '本地练习'}</p>
          <h1 className="mt-2">{thread.state === 'asking' ? '用自己的话，讲清楚' : '练习回顾'}</h1></div>
        <div className="grid size-11 shrink-0 place-items-center rounded-full bg-[#f7edc9] text-[#a26028]"><Target size={19}/></div>
      </header>
      {thread.sources.length > 0 && <details className="mt-4 text-sm text-muted-foreground">
        <summary className="cursor-pointer text-primary"><FileText className="mx-1 inline" size={15}/>查看原文依据（{thread.sources.length} 段）</summary>
        {thread.sources.map(source => <div key={source.number} className="mt-3 rounded-xl border border-[#dfe7db] bg-white p-4 [overflow-wrap:anywhere]">
          <p className="text-xs text-primary">第 {source.number} 段 · {source.heading}</p>
          <p className="mt-2 whitespace-pre-wrap leading-7 text-foreground">{source.body}</p>
        </div>)}
      </details>}
      <div className="mt-6 rounded-2xl border border-[#ebe9d5] bg-[#fffdf3] p-5">
        <div className="flex gap-3"><Sparkles className="mt-1 shrink-0 text-[#b27b34]" size={18}/><p className="text-sm leading-6 text-muted-foreground">{thread.explanation}</p></div>
      </div>
      {thread.attempts.map((attempt, i) => <div className={'attempt mt-5 scroll-mt-20' + (answered && i === thread.attempts.length - 1 ? ' fresh-feedback' : '')} key={attempt.turn} ref={answered && i === thread.attempts.length - 1 ? latest : null}>
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs font-medium text-muted-foreground">第 {attempt.turn} 次{attempt.voice ? '语音' : ''}回答</span>
          <span className={'score ' + (attempt.score >= thread.pass_score ? 'score-good' : 'score-low')}>内容 {attempt.score} 分</span>
        </div>
        <p className="mt-3 font-medium">{i ? thread.attempts[i-1].follow_up : thread.question}</p>
        <p className="mt-2 whitespace-pre-wrap text-sm leading-7">{attempt.answer}</p>
        <div aria-live="polite" className="mt-4 border-t border-[#e9ede3] pt-3 text-sm leading-6 text-muted-foreground">{attempt.feedback}</div>
        {thread.state === 'asking' && i === thread.attempts.length - 1 && thread.review &&
          <ReviewAdvice plan={thread.review}/>}
        {attempt.voice && <VoiceReview report={attempt.voice}/>}
      </div>)}
      {thread.state === 'asking' ? <>
        <div key={thread.attempts.length} className="question soft-card mt-6 flex gap-4 bg-[#f7f8f1]" aria-live="polite">
          <div className="grid size-9 shrink-0 place-items-center rounded-xl bg-primary text-[#eff5d5]"><CircleHelp size={17}/></div>
          <div><p className="text-sm font-medium text-primary">{thread.attempts.length ? '继续追问 · 第 ' + (thread.attempts.length + 1) + ' 轮' : '问题'}</p>
            <p className="mt-2 text-lg leading-8 text-foreground">{currentQuestion}</p></div>
        </div>
        <AnswerBox key={thread.id + '-' + thread.attempts.length} thread={thread} onAnswer={setThread}/>
      </> : <div role="status" className="completion mt-7 rounded-2xl border border-[#d4e6c8] bg-[#f0f7ea] p-5">
        <div className="flex items-center gap-3 text-primary"><Check size={19}/><h3>{thread.state === 'passed' ? '这项已经达标' : '这份资料里没有足够依据'}</h3></div>
        {thread.review ? <ReviewAdvice plan={thread.review}/> :
          <p className="mt-2 text-sm leading-6 text-muted-foreground">
            {thread.state !== 'passed' ? '可以换一个更贴近原文的问题。'
              : thread.topic_id ? '可在考点练习中查看当前的复习安排。' : '这次问答没有对应到唯一的考点，未调整复习日期。'}
          </p>}
        <Button className="mt-4" variant="outline" onClick={onBack}>{backLabel}</Button>
      </div>}
    </div>
  </div>
}
