import { AudioLines, Play } from 'lucide-react'
import type { VoiceReport } from '@/api'

export function clock(seconds: number) {
  return [Math.floor(seconds / 60), Math.floor(seconds % 60)].map(n => String(n).padStart(2, '0')).join(':')
}

export function VoiceReview({ report, onPlay }: { report: VoiceReport; onPlay?: (at: number) => void }) {
  const delivery = report.delivery
  const pauses = [...report.pauses].sort((a, b) => b.seconds - a.seconds).slice(0, 3)
  const measures = [
    ['回答用时', Number(report.seconds.toFixed(1)) + ' 秒'],
    ['中间停顿', report.pauses.length + ' 次'],
    ['中文语速', report.characters_per_minute ? '约 ' + report.characters_per_minute + ' 字/分' : '暂不估算'],
    ['音高起伏', report.pitch_span === null ? '样本不足' : report.pitch_span + ' 半音'],
  ]
  return <section className="voice-card mt-4 rounded-2xl bg-[#f1f6ed] p-4 text-sm text-primary">
    <h3 className="flex items-center gap-2 text-sm"><AudioLines size={17}/>面试表达反馈</h3>
    <dl className="mt-4 grid grid-cols-2 gap-4 sm:grid-cols-4">
      {measures.map(([label, value]) => <div key={label}><dt className="text-xs text-[#607567]">{label}</dt><dd className="mt-1 font-semibold tabular-nums">{value}</dd></div>)}
    </dl>
    <p className="mt-3 text-xs leading-5 text-[#607567]">
      {report.timing === 'words' ? '按字词之间的间隔' : '按录音音量变化'}估算至少 0.6 秒的停顿，略去首尾空白。语速按初次转写的中文字数估算。
    </p>
    {onPlay && pauses.length > 0 && <div className="mt-3 flex flex-wrap gap-2">
      {pauses.map(p => <button key={p.at} type="button" onClick={() => onPlay(p.at)} className="flex items-center gap-1 rounded-lg border border-[#d3e3cd] bg-white px-2 py-1.5 text-xs hover:bg-secondary">
        <Play size={12}/> 回听 {clock(p.at)} · 停了 {p.seconds.toFixed(1)} 秒
      </button>)}
    </div>}
    {delivery && <div className="mt-4 space-y-3 border-t border-[#d6e4ce] pt-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="font-semibold">这次听起来怎么样</h4>
        <span className="text-xs text-[#607567]">仅供练习，不计入内容分</span>
      </div>
      <dl className="space-y-2 leading-6">
        {[
          ['流畅度', delivery.fluency], ['语调', delivery.tone], ['重音', delivery.emphasis],
        ].map(([label, value]) => <div key={label} className="grid grid-cols-[4rem_1fr] gap-2">
          <dt className="text-[#607567]">{label}</dt><dd className="min-w-0 break-words">{value}</dd>
        </div>)}
      </dl>
      <div className="space-y-2 rounded-xl bg-white/75 p-3">
        <dl className="flex flex-wrap gap-x-6 gap-y-2">
          <div className="flex gap-2"><dt className="text-[#607567]">自信感</dt><dd className="font-semibold">{delivery.confidence}</dd></div>
          <div className="flex gap-2"><dt className="text-[#607567]">紧张感</dt><dd className="font-semibold">{delivery.tension}</dd></div>
        </dl>
        <p className="break-words leading-6">{delivery.evidence}</p>
        <p className="text-xs leading-5 text-[#607567]">这些听感只描述这段表达，无法判断你的真实心理状态。</p>
      </div>
      <p className="break-words leading-6"><strong>下次试试　</strong>{delivery.suggestion}</p>
    </div>}
    {delivery === null && <p role="status" className="mt-3 text-sm leading-6">
      {onPlay ? '这次没能分析语气，仍可校对并提交文字。' : '这次未获得语气反馈。'}
    </p>}
    {report.tips.length > 0 && <ul className="mt-3 list-disc space-y-1 pl-4 leading-6">{report.tips.map(tip => <li key={tip}>{tip}</li>)}</ul>}
    {report.interview_feedback && <p className="mt-3 border-t border-[#d6e4ce] pt-3 leading-6"><strong>面试官建议　</strong>{report.interview_feedback}</p>}
  </section>
}
