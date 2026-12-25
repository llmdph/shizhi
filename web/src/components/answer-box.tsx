import { useEffect, useRef, useState, type FormEvent } from 'react'
import { LoaderCircle, Mic, RotateCcw, Send, Square } from 'lucide-react'
import { api, message, type Thread, type VoicePreview } from '@/api'
import { previewRecording } from '@/recording'
import { Button } from './ui/button'
import { clock, VoiceReview } from './voice-review'

type Phase = 'idle' | 'permission' | 'recording' | 'processing' | 'analyzing' | 'grading'
type Props = { thread: Thread; onAnswer: (thread: Thread) => void }

export function AnswerBox({ thread, onAnswer }: Props) {
  const turn = thread.attempts.length + 1
  const [phase, setPhase] = useState<Phase>('idle')
  const [text, setText] = useState('')
  const [error, setError] = useState('')
  const [seconds, setSeconds] = useState(0)
  const [clip, setClip] = useState<Blob | null>(null)
  const [preview, setPreview] = useState<VoicePreview | null>(null)
  const audio = useRef<HTMLAudioElement>(null)
  const recorder = useRef<MediaRecorder | null>(null)
  const active = useRef<AbortController | null>(null)
  const timer = useRef<number | undefined>(undefined)
  const idle = phase === 'idle'
  const canAnalyze = Boolean(thread.voice_host && thread.voice_delivery)
  const processing = phase === 'processing' || phase === 'analyzing'

  function stop() {
    window.clearInterval(timer.current)
    const current = recorder.current
    if (current?.state === 'recording') current.stop()
    current?.stream.getTracks().forEach(track => track.stop())
    recorder.current = null
  }
  function cancel() {
    active.current?.abort()
    stop()
    setPhase('idle')
  }
  useEffect(() => {
    return () => { active.current?.abort(); stop() }
  }, [])
  useEffect(() => {
    if (!clip || !audio.current) return
    const url = URL.createObjectURL(clip)
    audio.current.src = url
    return () => URL.revokeObjectURL(url)
  }, [clip, phase === 'recording'])

  async function transcribe(blob: Blob, delivery: boolean) {
    if (!idle || text.trim() || !thread.voice_host || (delivery && !canAnalyze)) return
    const task = new AbortController()
    active.current = task
    setPhase(delivery ? 'analyzing' : 'processing'); setError('')
    try {
      const result = await previewRecording(thread.id, turn, blob, task.signal, thread.voice_host, delivery)
      if (task.signal.aborted) return
      setPreview(result); setText(result.transcript)
    } catch (e) {
      if (!task.signal.aborted) setError(e instanceof DOMException ? '这段录音无法播放，请重新录音。' : message(e))
    } finally {
      if (!task.signal.aborted) setPhase('idle')
    }
  }

  async function start() {
    if (!thread.voice_host || !idle) return
    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder || !window.OfflineAudioContext) {
      setError('无法使用麦克风，请通过安全连接或本机地址打开，或改用文字回答。'); return
    }
    const task = new AbortController()
    active.current = task
    audio.current?.pause()
    setError(''); setPhase('permission')
    let stream: MediaStream | undefined
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1 } })
      if (task.signal.aborted) { stream.getTracks().forEach(t => t.stop()); return }
      const mic = new MediaRecorder(stream)
      recorder.current = mic
      const parts: Blob[] = []
      mic.ondataavailable = event => { if (event.data.size) parts.push(event.data) }
      mic.onerror = () => {
        if (task.signal.aborted) return
        cancel(); setError('录音中断，请检查麦克风后重试。')
      }
      mic.onstop = () => {
        if (task.signal.aborted) return
        stop()
        if (!parts.length) { setPhase('idle'); setError('没有录到声音，请再试一次。'); return }
        const blob = new Blob(parts, { type: mic.mimeType })
        // 重录只替换录音和原始识别稿，保留自行输入或校对过的文字。
        if (preview && text === preview.transcript) setText('')
        setClip(blob); setPreview(null); setPhase('idle')
      }
      mic.start()
      setSeconds(0); setPhase('recording')
      const begin = performance.now()
      timer.current = window.setInterval(() => {
        const elapsed = Math.floor((performance.now() - begin) / 1000)
        setSeconds(Math.min(120, elapsed))
        if (elapsed >= 120) stop()
      }, 250)
    } catch {
      stream?.getTracks().forEach(t => t.stop())
      if (!task.signal.aborted) {
        setPhase('idle'); setError('没有打开麦克风。请检查浏览器权限，或直接打字回答。')
      }
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!idle || !text.trim()) return
    audio.current?.pause(); setPhase('grading'); setError('')
    try {
      const next = await api<Thread>('/threads/' + thread.id + '/answers', 'POST', {
        turn, answer: text, voice_id: preview?.voice_id,
      })
      onAnswer(next)
    } catch (e) { setError(message(e)); setPhase('idle') }
  }
  function replay(at: number) {
    if (!audio.current) return
    audio.current.currentTime = Math.max(0, at - 2)
    audio.current.play().catch(() => setError('请在播放器中手动回听。'))
  }

  return <form onSubmit={submit} aria-busy={phase === 'grading'} className="answer-box mt-6 space-y-4 rounded-2xl border border-[#dfe7db] bg-white p-4 sm:p-6">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h3>{preview ? '校对你的回答' : '你的回答'}</h3>
      {idle && thread.voice_host && <Button type="button" variant="secondary" size="sm" onClick={start}>
        {clip ? <><RotateCcw/>重新录音</> : <><Mic/>语音回答</>}
      </Button>}
      {phase === 'recording' && <div className="flex flex-wrap items-center gap-3">
        <span className="flex items-center gap-2 text-sm tabular-nums"><span className="size-2 animate-pulse rounded-full bg-[#b6483a]"/>{clock(seconds)} / 02:00</span>
        <Button type="button" variant="destructive" size="sm" onClick={stop}><Square fill="currentColor"/>结束录音</Button>
      </div>}
      {(processing || phase === 'permission') && <span role="status" className="flex items-center gap-2 text-sm text-primary">
        <LoaderCircle size={16} className="animate-spin"/>{processing
          ? (phase === 'analyzing' ? '正在转写并分析表达…' : '正在转写…')
          : '等待麦克风授权…'}
      </span>}
      {!idle && phase !== 'grading' && <Button type="button" variant="ghost" size="sm" onClick={cancel}>取消</Button>}
    </div>
    {!thread.voice_host ? <p className="text-xs leading-5 text-muted-foreground">语音服务暂不可用，请用文字回答。</p>
      : !clip && <p className="text-xs leading-5 text-muted-foreground">
        每次最多两分钟。录完可以先回听，确认后才会发送录音。{text.trim() && '已输入的文字会保留，清空文字后才可转写。'}{thread.mode === 'ai' && '提交后，考官会根据你确认的文字评分。'}
      </p>}
    {clip && phase !== 'recording' && <div className="clip-panel space-y-3">
      <audio aria-label="回听录音" ref={audio} controls className="h-11 w-full"/>
      {idle && !preview && thread.voice_host && <div className="space-y-3">
        <p className="text-xs leading-5 text-muted-foreground">
          录音将发给 <strong className="break-all">{thread.voice_host}</strong> 转成文字。
          {canAnalyze && '选择分析表达时，转写成功后还会将同一段录音再发给该服务一次，用于分析语气和节奏。两次服务可能分别收费。'}
          录音保留时间由该服务决定。拾知只保存你提交的文字和反馈。
        </p>
        <div className="flex flex-wrap gap-2">
          {canAnalyze && <Button type="button" size="sm" disabled={!!text.trim()} onClick={() => transcribe(clip, true)}>
            确认发送，转写并分析表达
          </Button>}
          <Button type="button" size="sm" variant={canAnalyze ? 'outline' : 'default'} disabled={!!text.trim()} onClick={() => transcribe(clip, false)}>
            {canAnalyze ? '确认发送，仅转文字' : '确认发送并转写'}
          </Button>
        </div>
        {text.trim() && <p className="text-xs text-muted-foreground">已保留你的文字。可以直接提交文字，或清空后转写这段录音。</p>}
      </div>}
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
        <span>{processing ? '取消等待无法撤回已发出的录音。' : '本次录音只在提交前可回听'}</span>
        {idle && <button type="button" className="text-primary underline" onClick={() => {setClip(null); setPreview(null); setError('')}}>{text ? '只保留文字' : '丢弃录音'}</button>}
      </div>
    </div>}
    {(idle || phase === 'grading') && <>
      <textarea aria-label="回答内容" className="input min-h-32 resize-y text-[15px] leading-7" value={text} maxLength={4000} disabled={!idle}
        onChange={e => setText(e.target.value)} placeholder="先说结论，再讲理由和例子。也可以直接在这里打字。"/>
      {preview && <VoiceReview report={preview.report} onPlay={replay}/>}
      {text.length > 4000 && <p role="alert" className="text-sm text-[#b6483a]">回答最多 4000 字，请删减后再提交。</p>}
      <div className="flex items-center justify-between gap-3">
        <span className="text-xs leading-5 text-muted-foreground">{preview ? '请核对专业词和数字。提交后按校对稿评分，表达反馈不计入内容分。' : '未达标时会继续追问。'}</span>
        <Button disabled={!idle || !text.trim() || text.length > 4000}>{phase === 'grading' ? <><LoaderCircle className="animate-spin"/>正在评分</> : <><Send/>提交回答</>}</Button>
      </div>
    </>}
    {error && <p role="alert" className="text-sm text-[#b6483a]">{error}</p>}
  </form>
}
