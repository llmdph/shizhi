import { useState } from 'react'
import { ArrowRight, BookOpen, Check, Clock3, Flame, Leaf, LoaderCircle, Plus, Settings2, Sparkles, Target, Upload } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { Cover } from '@/components/cover'
import type { Overview as OverviewData } from '@/api'
import { api, message, shortDate, weekday } from '@/api'

type Props = {
  data: OverviewData
  onRefresh: () => void
  onImport: () => void
  onLibrary: () => void
  onOpenMaterial: (id: number) => void
  onPractice: (id: number, topicId: number) => void
}

export function Overview({ data, onRefresh, onImport, onLibrary, onOpenMaterial, onPractice }: Props) {
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [name, setName] = useState(data.settings.name)
  const [pushTime, setPushTime] = useState(data.settings.push_time)
  const [limit, setLimit] = useState(String(data.settings.daily_limit))

  async function saveSettings() {
    if (saving) return
    setSaving(true)
    setError('')
    try { await api('/settings', 'PUT', {name, push_time: pushTime, daily_limit: Number(limit)}); setSettingsOpen(false); onRefresh() }
    catch (e) { setError(message(e)) }
    finally { setSaving(false) }
  }
  const done = data.reviews.filter(r => r.completed).length
  const total = data.reviews.length
  const height = (count: number) => Math.max(9, Math.min(100, count * 20 + (count ? 10 : 0))) + '%'
  return <div>
    <header className="space-header mb-10 flex items-start justify-between gap-6">
      <div className="flex gap-4"><div className="mt-1 grid size-12 place-items-center rounded-2xl bg-primary text-[#e7f1ce]"><Leaf size={23} /></div><div><p className="eyebrow">拾知 · 学习空间</p><h1 className="mt-2">早上好，{data.settings.name}</h1><p className="mt-2 text-sm text-muted-foreground">每天记一点，理解会留下来。</p></div></div>
      <div className="flex gap-2"><Button variant="outline" size="sm" onClick={() => setSettingsOpen(true)}><Settings2 size={15}/> 设置</Button><Button size="sm" onClick={onImport}><Plus size={17}/> 导入资料</Button></div>
    </header>

    <section className="grid gap-5 lg:grid-cols-[1.65fr_1fr]">
      <div className="hero-card relative overflow-hidden"><div className="relative z-[1] max-w-[57%] sm:max-w-[52%]"><p className="eyebrow text-[#f4e9bc]">{total ? '今日学习' : '欢迎来到拾知'}</p><h2 className="mt-3 whitespace-pre-line text-[#fffdf0]">{total ? '让记住的，慢慢变成会用的。' : '把资料变成，\n可以掌握的知识。'}</h2><p className="mt-5 text-sm leading-7 text-[#e4e7cb]/80">{total ? '今天安排了 ' + total + ' 个考点，完成后就可以轻松收尾。' : '导入一份 Markdown 资料，拾知会为你整理要点，再用对话帮助你真正记住。'}</p>{total > done && <Button className="mt-6 bg-[#f6eac1] text-primary hover:bg-white" onClick={() => { const item = data.reviews.find(r => !r.completed); if (item) onPractice(item.material_id, item.topic_id) }}><Target size={16}/> 开始今日练习 <ArrowRight size={15}/></Button>}</div><img className="absolute right-0 top-0 h-full w-[55%] object-cover object-center opacity-95" src="./study.svg" alt="" /><div className="hero-wash" /><div className="absolute bottom-5 right-7 hidden items-center gap-2 text-xs text-[#edf1d2]/65 sm:flex"><Sparkles size={14}/> 每次回答，都会留下痕迹</div></div>
      <div className="soft-card flex min-h-[245px] flex-col justify-between"><div className="flex items-center justify-between"><div><p className="eyebrow">学习状态</p><h3 className="mt-2">这一周的节奏</h3></div><div className="grid size-10 place-items-center rounded-full bg-[#f7edc9] text-[#a26028]"><Flame size={18}/></div></div><div className="mt-6 flex items-end justify-between gap-3">{data.week.map((day, index) => <div className="flex flex-1 flex-col items-center gap-2" key={day.date}><div className="flex h-24 w-full items-end"><div className="week-bar w-full rounded-t-md bg-[#dbe7d0]" style={{height: height(day.count), animationDelay: index * 32 + 'ms'}}><div className="h-full rounded-t-md bg-primary/80" /></div></div><span className="text-[11px] text-muted-foreground">{weekday(day.date)}</span></div>)}</div><div className="mt-4 flex justify-between text-xs text-muted-foreground"><span>最近七天</span><span className="font-medium text-primary">连续 {data.streak} 天</span></div></div>
    </section>

    <section className="mt-12"><div className="mb-5 flex items-end justify-between"><div><p className="eyebrow">知识架</p><h2 className="mt-2 text-2xl">最近的资料</h2></div><button className="text-sm font-medium text-primary hover:underline" onClick={onLibrary}>全部资料 <ArrowRight className="inline" size={15}/></button></div>{data.materials.length ? <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">{data.materials.slice(0, 6).map(book => <button key={book.id} onClick={() => onOpenMaterial(book.id)} className="book-card group text-left"><Cover id={book.id}/><div className="min-w-0 flex-1"><div className="flex items-center gap-2"><span className="truncate font-semibold text-foreground">{book.title}</span>{book.example ? <span className="tag">示例</span> : null}</div><p className="mt-2 text-xs leading-5 text-muted-foreground">{book.mastered}/{book.total} 个考点已掌握</p><div className="mt-4 h-1.5 overflow-hidden rounded-full bg-[#e8eee3]"><div className="mastery h-full rounded-full bg-primary" style={{width: (book.total ? book.mastered/book.total*100 : 0) + '%'}}/></div><p className="mt-3 flex items-center gap-1 text-[11px] text-muted-foreground"><Clock3 size={12}/> 最近打开 {shortDate(book.opened)}</p></div></button>)}</div> : <div className="empty-card"><BookOpen size={28}/><h3 className="mt-4">先放进一份资料</h3><p className="mt-2 text-sm text-muted-foreground">支持 Markdown。导入后，你会看到摘要、考点和针对性练习。</p><Button className="mt-5" onClick={onImport}><Upload size={16}/> 导入第一份资料</Button></div>}</section>

    {data.reviews.length > 0 && <section className="mt-12"><div className="mb-5 flex items-end justify-between"><div><p className="eyebrow">今日复习</p><h2 className="mt-2 text-2xl">把昨天的理解，带到今天</h2></div><span className="text-sm text-muted-foreground">已完成 {done}/{total}</span></div><div className="soft-card divide-y divide-[#edf0e8] p-0">{data.reviews.map((item, index) => <button key={item.topic_id} onClick={() => onPractice(item.material_id, item.topic_id)} className="flex w-full items-center gap-4 px-5 py-4 text-left hover:bg-[#fafbf7] sm:px-7"><div className={'grid size-9 shrink-0 place-items-center rounded-full ' + (item.completed ? 'bg-[#dbeed5] text-primary' : 'bg-[#f7edc9] text-[#a26028]')}>{item.completed ? <Check size={17}/> : <span className="text-xs font-semibold">0{index + 1}</span>}</div><div className="min-w-0 flex-1"><p className="truncate font-medium">{item.title}</p><p className="mt-1 text-xs text-muted-foreground">{item.material}</p></div><span className={'text-xs ' + (item.completed ? 'text-primary' : 'text-muted-foreground')}>{item.completed ? '已完成' : '去回忆'} <ArrowRight className="ml-1 inline" size={14}/></span></button>)}</div></section>}

    <Dialog open={settingsOpen} onOpenChange={setSettingsOpen}><DialogContent aria-busy={saving}><DialogTitle>学习设置</DialogTitle><DialogDescription className="mt-2 text-sm leading-6 text-muted-foreground">设置每日复习的时间和数量。</DialogDescription><div className="mt-6 space-y-4"><label className="field"><span>怎么称呼你</span><input className="input" value={name} onChange={e => setName(e.target.value)}/></label><label className="field"><span>每日提醒时间</span><input className="input" type="time" value={pushTime} onChange={e => setPushTime(e.target.value)}/></label><label className="field"><span>每天安排几个考点</span><input className="input" type="number" min="1" max="30" value={limit} onChange={e => setLimit(e.target.value)}/></label>{error && <p className="text-sm text-[#b6483a]">{error}</p>}<Button className="w-full" disabled={saving} onClick={saveSettings}>{saving ? <><LoaderCircle className="spin-icon"/>正在保存…</> : '保存设置'}</Button></div></DialogContent></Dialog>
  </div>
}
