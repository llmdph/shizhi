import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  ArrowDownWideNarrow, BookOpen, CheckCircle2, ChevronLeft, ChevronRight, CircleAlert,
  Clock3, FolderOpen, LibraryBig, LoaderCircle, Play, Plus, RefreshCw, Search, Trash2, X,
} from 'lucide-react'
import { api, message, type Book, type Course, type LibraryItem, type MaterialPage, type MaterialView } from '@/api'
import { Cover } from './cover'
import { DeleteMaterialDialog } from './material-dialogs'
import { Button } from './ui/button'
import './library.css'

type Filters = {
  query: string
  status: 'all' | 'active' | 'idle' | 'complete' | 'failed'
  sort: 'created' | 'opened' | 'title' | 'remaining'
}
export const initialFilters: Filters = { query: '', status: 'all', sort: 'created' }

type Props = {
  books: Book[]
  filters: Filters
  onFilters: (filters: Filters) => void
  onOpenMaterial: (id: number, view?: MaterialView) => void
  onPractice: (id: number, topicId: number) => void
  onImport: (courseId?: number) => void
  onRefresh: () => void
}

const statuses = {
  outdated: '待更新',
  not_started: '尚未整理', waiting: '等待服务恢复', pending: '排队中',
  running: '正在整理', complete: '已完成', failed: '整理失败',
}

function isActive(item: LibraryItem) {
  return item.status === 'pending' || item.status === 'running'
}

function Organization({ item, onUpdate, onResults, onRead }: {
  item: LibraryItem; onUpdate: () => void; onResults: () => void; onRead: () => void
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const { status, indexed_chunks: done, total_chunks: total } = item
  const active = isActive(item)
  const Icon = status === 'complete' ? CheckCircle2 : status === 'failed' ? CircleAlert
    : status === 'running' ? LoaderCircle : Clock3

  async function organize() {
    if (busy || active) return
    setBusy(true)
    setError('')
    try {
      const result = await api<{ status: LibraryItem['status'] }>('/materials/' + item.id + '/graph-index', 'POST')
      if (result.status === 'waiting') setError('整理服务还未就绪，稍后可以再试。')
      onUpdate()
    } catch (e) {
      setError(message(e))
    } finally {
      setBusy(false)
    }
  }

  return <div className="library-organization">
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
      {status === 'complete' ? <button className="library-status hover:underline" data-status={status} onClick={onResults}
        aria-label={'查看《' + item.title + '》的整理结果'}>
        <Icon size={14}/>已完成<span className="ml-1 font-semibold">查看结果</span>
      </button> : <>
        <span className="library-status" data-status={status}>
          <Icon size={14} className={status === 'running' ? 'spin-icon' : ''}/>{statuses[status]}
        </span>
        {done > 0 && <button className="library-retry" onClick={onResults}>查看结果</button>}
      </>}
      {!active && status !== 'complete' && <button className="library-retry" disabled={busy} onClick={organize}>
        {busy ? <><LoaderCircle size={13} className="spin-icon"/>正在提交…</>
          : <>{status !== 'not_started' && <RefreshCw size={13}/>}
            {status === 'not_started' ? '开始整理' : status === 'waiting' ? '重试' : '重新整理'}</>}
      </button>}
    </div>
    <p className="mt-1.5 text-xs tabular-nums text-muted-foreground">
      {status === 'complete' && <button className="mb-1 block text-primary hover:underline" onClick={onResults}>
        {item.concept_count ? item.concept_count + ' 个知识点 · ' + item.relation_count + ' 条联系' : '暂无可展示的知识点'}
      </button>}
      <button className="hover:text-primary hover:underline" onClick={onRead}>
        {active || status === 'failed' ? '已整理 ' + done + ' / ' + total + ' 段' : '原文 ' + total + ' 段'}
      </button>
    </p>
    {active && total > 0 && <progress className="library-progress" aria-label={item.title + '的整理进度'} value={done} max={total}/>}
    {status === 'failed' && item.error && <p className="mt-1 text-xs leading-5 text-[#9c382c]">{item.error}</p>}
    {error && !active && status !== 'complete' && <p role="alert" className="mt-1 text-xs leading-5 text-[#9c382c]">{error}</p>}
  </div>
}

export function LibraryPage({ books, filters, onFilters, onOpenMaterial, onPractice, onImport, onRefresh }: Props) {
  const [courses, setCourses] = useState<Course[]>([])
  const [data, setData] = useState<MaterialPage | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [target, setTarget] = useState<LibraryItem | null>(null)
  const [revision, setRevision] = useState(0)
  const [courseId, setCourseId] = useState<number | null>(null)
  const [pageNumber, setPageNumber] = useState(1)
  const [pageSize, setPageSize] = useState(12)
  const [courseForm, setCourseForm] = useState(false)
  const [courseName, setCourseName] = useState('')
  const [courseBusy, setCourseBusy] = useState(false)
  const [courseError, setCourseError] = useState('')
  const reload = useCallback(() => setRevision(current => current + 1), [])

  const selectedCourse = courses.find(course => course.id === courseId) ?? null
  const updateFilters = (next: Filters) => {
    setPageNumber(1)
    onFilters(next)
  }
  const changeCourse = (id: number | null) => {
    setCourseId(id)
    setPageNumber(1)
  }

  useEffect(() => {
    let timer: number | undefined
    let disposed = false
    async function load() {
      if (document.hidden) {
        setLoading(false)
        return
      }
      setLoading(true)
      try {
        const params = new URLSearchParams({ page: String(pageNumber), page_size: String(pageSize), sort: filters.sort })
        if (filters.query.trim()) params.set('query', filters.query.trim())
        if (filters.status !== 'all') params.set('status', filters.status)
        if (courseId !== null) params.set('course_id', String(courseId))
        const [page, courseRows] = await Promise.all([
          api<MaterialPage>('/materials?' + params.toString()),
          api<Course[]>('/courses'),
        ])
        if (disposed) return
        if (page.page > page.total_pages) {
          setPageNumber(page.total_pages)
          return
        }
        setData(page)
        setCourses(courseRows)
        setError('')
        if (page.items.some(isActive)) timer = window.setTimeout(load, 3000)
      } catch (e) {
        if (!disposed) setError(message(e))
      } finally {
        if (!disposed) setLoading(false)
      }
    }
    load()
    document.addEventListener('visibilitychange', load)
    return () => {
      disposed = true
      window.clearTimeout(timer)
      document.removeEventListener('visibilitychange', load)
    }
  }, [books, courseId, filters, pageNumber, pageSize, revision])

  async function createCourse() {
    const name = courseName.trim()
    if (!name || courseBusy) return
    setCourseBusy(true)
    setCourseError('')
    try {
      const course = await api<Course>('/courses', 'POST', { name, description: '' })
      setCourses(current => [course, ...current])
      setCourseId(course.id)
      setPageNumber(1)
      setCourseName('')
      setCourseForm(false)
      reload()
    } catch (e) {
      setCourseError(message(e))
    } finally {
      setCourseBusy(false)
    }
  }

  const items = data?.items ?? []
  const count = data?.total ?? books.length
  const filtered = filters.query.trim() !== '' || filters.status !== 'all' || courseId !== null
  const clearFilters = () => {
    setCourseId(null)
    updateFilters({ ...initialFilters, sort: filters.sort })
  }
  const totalPages = data?.total_pages ?? 1
  const pageLabel = useMemo(() => {
    if (!data?.total) return '还没有资料'
    const from = (data.page - 1) * data.page_size + 1
    const to = Math.min(data.total, data.page * data.page_size)
    return `显示 ${from}–${to} / 共 ${data.total} 份`
  }, [data])

  return <div className="library">
    <header className="library-header">
      <div className="flex min-w-0 items-center gap-4">
        <span className="library-mark"><LibraryBig size={24}/></span>
        <div>
          <h1>资料管理</h1>
          <p className="mt-2 text-sm text-muted-foreground">{selectedCourse?.name || '全部资料'} · 共 {count} 份资料</p>
        </div>
      </div>
      <Button size="sm" onClick={() => onImport(courseId ?? undefined)}><Plus/>导入资料</Button>
    </header>

    <div className="library-workspace">
      <aside className="library-courses" aria-label="课程列表">
        <div className="library-courses-heading">
          <div><p className="eyebrow">学习计划</p><h2>课程</h2></div>
          <button className="library-add-course" aria-label="新建课程" onClick={() => { setCourseForm(value => !value); setCourseError('') }}><Plus size={17}/></button>
        </div>
        {courseForm && <div className="library-course-form">
          <input className="input" autoFocus maxLength={100} value={courseName} placeholder="例如：数据库系统"
            onChange={e => setCourseName(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') createCourse() }}/>
          <div className="flex justify-end gap-2">
            <Button size="sm" variant="ghost" onClick={() => setCourseForm(false)}>取消</Button>
            <Button size="sm" disabled={!courseName.trim() || courseBusy} onClick={createCourse}>{courseBusy ? <LoaderCircle className="spin-icon"/> : '创建'}</Button>
          </div>
          {courseError && <p role="alert" className="text-xs text-[#a94438]">{courseError}</p>}
        </div>}
        <div className="library-course-list">
            <button className="library-course-item" aria-pressed={courseId === null} onClick={() => changeCourse(null)}>
            <FolderOpen size={17}/><span>全部资料</span><b>{books.length}</b>
          </button>
          {courses.map(course => <button key={course.id} className="library-course-item" aria-pressed={courseId === course.id}
            onClick={() => changeCourse(course.id)} title={course.description || course.name}>
            <BookOpen size={17}/><span className="truncate">{course.name}</span><b>{course.material_count}</b>
          </button>)}
        </div>
        <p className="library-course-tip">把同一门课的讲义、教材章节和笔记放在一起，学习对话可以按课程范围查找。</p>
      </aside>

      <section className="library-materials" aria-label="资料列表">
        <div className="library-materials-heading">
          <div><p className="eyebrow">资料库</p><h2>{selectedCourse?.name || '全部资料'}</h2></div>
          {selectedCourse && <Button size="sm" variant="outline" onClick={() => onImport(selectedCourse.id)}><Plus/>向课程添加</Button>}
        </div>
        <p className="mb-5 text-sm leading-6 text-muted-foreground">一门课程可以放多份资料。点击资料名称读原文，整理完成后可以查看知识点和关系。</p>
        <div className="library-toolbar">
          <div className="library-search">
            <Search size={17}/><input aria-label="搜索资料名称" placeholder="搜索资料名称" value={filters.query}
              onChange={e => updateFilters({ ...filters, query: e.target.value })}/>
            {filters.query && <button aria-label="清空搜索" onClick={() => updateFilters({ ...filters, query: '' })}><X size={16}/></button>}
          </div>
          <select aria-label="按整理状态筛选" value={filters.status}
            onChange={e => updateFilters({ ...filters, status: e.target.value as Filters['status'] })}>
            <option value="all">全部状态</option><option value="idle">待整理</option><option value="active">整理中</option>
            <option value="complete">已完成</option><option value="failed">整理失败</option>
          </select>
          <label className="library-sort"><ArrowDownWideNarrow size={16}/>
            <select aria-label="资料排序" value={filters.sort}
              onChange={e => updateFilters({ ...filters, sort: e.target.value as Filters['sort'] })}>
              <option value="created">最新导入</option><option value="opened">最近打开</option>
              <option value="title">按名称排序</option><option value="remaining">待掌握最多</option>
            </select>
          </label>
        </div>
        {error && <div role="alert" className="action-status mb-4">{error}<Button size="sm" variant="outline" onClick={() => { setError(''); reload() }}>再试一次</Button></div>}
        {loading && data && <div className="library-loading" role="status"><LoaderCircle className="spin-icon" size={15}/>正在更新资料列表…</div>}
        {!data && !error && <div role="status" className="flex items-center justify-center gap-2 py-20 text-sm text-primary"><LoaderCircle className="spin-icon" size={18}/>正在打开资料库…</div>}
        {data && (items.length ? <>
          {filtered && <p role="status" className="mb-3 text-sm text-muted-foreground">找到 {data.total} 份资料<button className="ml-3 text-primary hover:underline" onClick={clearFilters}>清除筛选</button></p>}
          <div className="library-list">
            <div className="library-grid library-head" aria-hidden="true"><span>资料名称</span><span>学习进度</span><span>知识整理</span><span className="text-right">操作</span></div>
            <ul>{items.map(item => <li key={item.id} className="library-grid library-row">
              <button className="library-title" onClick={() => onOpenMaterial(item.id, 'reader')}>
                <Cover id={item.id}/><span className="min-w-0"><span className="flex items-start gap-2"><span className="line-clamp-2 font-semibold [overflow-wrap:anywhere]" title={item.title}>{item.title}</span>{!!item.example && <span className="tag mt-0.5 shrink-0">示例</span>}</span>
                  <span className="mt-1.5 block text-xs text-muted-foreground">{item.course_name && <>{item.course_name} · </>}<time dateTime={item.created}>{item.created.slice(0, 16).replace('T', ' ')}</time> 导入</span>
                </span>
              </button>
              <div className="text-xs tabular-nums text-muted-foreground"><span className="text-sm font-semibold text-foreground">{item.mastered} / {item.total}</span> 个考点已掌握<div className="library-meter" aria-hidden="true"><span style={{ width: (item.total ? item.mastered / item.total * 100 : 0) + '%' }}/></div></div>
              <Organization item={item} onUpdate={reload} onResults={() => onOpenMaterial(item.id, 'knowledge')} onRead={() => onOpenMaterial(item.id, 'reader')}/>
              <div className="library-actions"><Button variant="ghost" size="sm" className="text-primary" onClick={() => onOpenMaterial(item.id, 'reader')}>读原文</Button><Button variant="ghost" size="sm" onClick={() => onOpenMaterial(item.id)}>详情</Button><Button variant="secondary" size="sm" disabled={item.practice_topic_id === null} onClick={() => { if (item.practice_topic_id !== null) onPractice(item.id, item.practice_topic_id) }}><Play/>开始练习</Button><Button variant="ghost" size="icon" className="hover:bg-[#fff2ef] hover:text-[#a94438]" title="删除资料" aria-label={'删除《' + item.title + '》'} onClick={() => setTarget(item)}><Trash2/></Button></div>
            </li>)}</ul>
          </div>
          {totalPages > 1 && <div className="library-pagination"><span>{pageLabel}</span><div className="flex items-center gap-2"><select aria-label="每页资料数量" value={pageSize} onChange={e => { setPageSize(Number(e.target.value)); setPageNumber(1) }}><option value={12}>12 / 页</option><option value={24}>24 / 页</option><option value={48}>48 / 页</option></select><button disabled={pageNumber <= 1} aria-label="上一页" onClick={() => setPageNumber(page => page - 1)}><ChevronLeft size={16}/></button><b>{pageNumber} / {totalPages}</b><button disabled={pageNumber >= totalPages} aria-label="下一页" onClick={() => setPageNumber(page => page + 1)}><ChevronRight size={16}/></button></div></div>}
        </> : <div className="empty-card px-4">{filtered && books.length ? <><Search size={26}/><h3 className="mt-4">没有匹配的资料</h3><Button className="mt-4" variant="secondary" onClick={clearFilters}>查看全部资料</Button></> : <><BookOpen size={28}/><h3 className="mt-4">还没有资料</h3><p className="mt-2 text-sm">导入一份或多份资料，就能按课程管理和学习。</p><Button className="mt-5" onClick={() => onImport(courseId ?? undefined)}><Plus/>导入第一份资料</Button></>}</div>)}
      </section>
    </div>
    {target && <DeleteMaterialDialog material={target} onClose={() => setTarget(null)} onDeleted={() => {
      if (items.length === 1 && pageNumber > 1) setPageNumber(pageNumber - 1)
      setData(current => current ? {...current, items: current.items.filter(item => item.id !== target.id), total: Math.max(0, current.total - 1)} : null)
      setTarget(null)
      reload()
      onRefresh()
    }}/>}
  </div>
}
