import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import { BookOpen, History, Leaf, LibraryBig, LoaderCircle, LogOut, MessagesSquare, X } from 'lucide-react'
import { api, message, type Detail, type MaterialView, type MaterialPosition, type HistoryItem, type Overview as OverviewData, type Thread } from '@/api'
import { initiallySignedIn, isSignedIn, managed } from '@/session'
import { Login } from '@/components/login'
import { Overview } from '@/components/overview'
import { MaterialPage } from '@/components/material-page'
import { LibraryPage, initialFilters } from '@/components/library-page'
import { ImportMaterialDialog } from '@/components/material-dialogs'
import { StudyPage } from '@/components/study-page'
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog'

const ChatPage = lazy(() => import('./components/chat-page'))

type Section = 'home' | 'library' | 'chat'
type Route =
  | { page: Section }
  | { page: 'material'; position: MaterialPosition; data: Detail; from: Section }
  | { page: 'study'; position?: MaterialPosition; data: Thread; from: Section; direct?: boolean }

export function App() {
  const [signedIn, setSignedIn] = useState(initiallySignedIn)
  const [loggingIn, setLoggingIn] = useState(false)
  const [notice, setNotice] = useState('')
  const [initialData, setInitialData] = useState<OverviewData | null>(null)
  const leave = useCallback((text: string) => {
    setSignedIn(false)
    setInitialData(null)
    setNotice(text)
    window.scrollTo(0, 0)
  }, [])

  useEffect(() => {
    document.title = signedIn ? '拾知 · 学习空间' : '登录 · 拾知'
    if (!managed || !signedIn) return
    const expired = () => leave('登录已失效，请重新登录。')
    window.addEventListener('shizhi:expired', expired)
    return () => window.removeEventListener('shizhi:expired', expired)
  }, [leave, signedIn])

  if (!signedIn) return <Login key={notice} notice={notice} onSuccess={async () => {
    if (loggingIn) return
    setLoggingIn(true)
    try {
    const data = await api<OverviewData>('/overview')
    setInitialData(data)
    setSignedIn(true)
    } finally { setLoggingIn(false) }
  }}/>
  return <Workspace initialData={initialData} onLeave={leave}/>
}

type WorkspaceProps = { initialData: OverviewData | null; onLeave: (notice: string) => void }

function Workspace({ initialData, onLeave }: WorkspaceProps) {
  const [route, setRoute] = useState<Route>({ page: 'home' })
  const chatId = useRef<number | null>(null)
  const [chatSidebar, setChatSidebar] = useState<HTMLElement | null>(null)
  const section = 'from' in route ? route.from : route.page
  const [filters, setFilters] = useState(initialFilters)
  const [importOpen, setImportOpen] = useState(false)
  const [importCourseId, setImportCourseId] = useState<number | null>(null)
  const [opening, setOpening] = useState('')
  const [overview, setOverview] = useState(initialData)
  const [error, setError] = useState('')
  const [historyOpen, setHistoryOpen] = useState(false)
  const [history, setHistory] = useState<HistoryItem[]>([])
  const [waiting, setWaiting] = useState('')
  const [busy, setBusy] = useState(false)
  const [loggingOut, setLoggingOut] = useState(false)
  const action = useRef(0)
  const revision = useRef(0)
  const refresh = useCallback(async () => {
    const current = ++revision.current
    try {
      const data = await api<OverviewData>('/overview')
      if (current === revision.current) setOverview(data)
    } catch (e) {
      if (current === revision.current) setError(message(e))
    }
  }, [])

  useEffect(() => {
    if (!initialData) refresh()
    const events = new EventSource('./api/events')
    let mounted = true
    async function verify() {
      if (!managed || document.hidden) return
      try {
        if (!await isSignedIn() && mounted) onLeave('登录已失效，请重新登录。')
      } catch { /* 网络中断时保留当前输入，等重新连上再检查。 */ }
    }
    events.addEventListener('changed', refresh)
    events.addEventListener('error', verify)
    document.addEventListener('visibilitychange', verify)
    window.addEventListener('pageshow', verify)
    return () => {
      mounted = false
      revision.current++
      action.current++
      events.close()
      document.removeEventListener('visibilitychange', verify)
      window.removeEventListener('pageshow', verify)
    }
  }, [refresh, initialData, onLeave])

  useEffect(() => {
    if (route.page === 'material') {
      api('/materials/' + route.data.id + '/open', 'POST').catch(() => {
        // 最近打开时间保存失败时仍然允许阅读。
      })
    }
  }, [route])

  async function logout() {
    if (loggingOut) return
    setLoggingOut(true)
    try {
      await api('/auth/logout', 'POST')
      onLeave('已退出登录。')
    } catch (e) {
      setError(message(e))
      setLoggingOut(false)
    }
  }

  function navigate(next: Route, back = false, finishOpening = false) {
    const change = () => {
      setRoute(next)
      setHistoryOpen(false)
      setError('')
      if (finishOpening) setOpening('')
    }
    const move = () => {
      flushSync(change)
      window.scrollTo(0, 0)
    }
    if (!document.startViewTransition || window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      move()
      return
    }
    document.documentElement.dataset.direction = back ? 'back' : 'forward'
    document.startViewTransition(move)
  }
  function openImport(courseId?: number) {
    setImportCourseId(courseId ?? null)
    setImportOpen(true)
  }

  // 先取到下一页，避免在短请求中间闪现加载页。
  async function open(label: string, load: () => Promise<Route>, back = false) {
    if (busy || loggingOut) return
    const current = ++action.current
    setBusy(true)
    setError('')
    setWaiting('')
    setOpening(label)
    try {
      const next = await load()
      if (current === action.current) navigate(next, back, true)
    } catch (e) {
      if (current === action.current) setError(message(e))
    } finally {
      if (current === action.current) { setBusy(false); setWaiting(''); setOpening('') }
    }
  }
  function showSection(page: Section) {
    action.current++
    setBusy(false)
    setWaiting('')
    setOpening('')
    if (route.page !== page) navigate({ page }, page === 'home' || route.page !== 'home')
    if (page === 'home') refresh()
  }
  const home = () => showSection('home')
  const library = () => showSection('library')
  const chat = () => showSection('chat')
  const backToList = section === 'library' ? library : section === 'chat' ? chat : home
  function discuss(id: number) {
    open('正在打开对话…', async () => {
      const created = await api<{ id: number }>('/chats', 'POST', { material_id: id })
      chatId.current = created.id
      return { page: 'chat' }
    })
  }
  function material(id: number, view: MaterialView = 'practice') {
    const position = route.page === 'study' && route.data.material_id === id && route.position
      ? route.position : { view }
    open('正在打开资料…', async () => ({
      page: 'material', position, from: section, data: await api<Detail>('/materials/' + id),
    }), route.page === 'study')
  }
  function practice(materialId: number, topicId?: number, query?: string, position?: MaterialPosition) {
    const payload = topicId ? { material_id: materialId, topic_id: topicId }
      : { material_id: materialId, query: query || '请从这份资料中出一道题。' }
    open('正在准备练习…', async () => ({ page: 'study', position, from: section, direct: route.page === 'library', data: await api<Thread>('/threads', 'POST', payload) }))
  }
  function resume(id: number) {
    open('正在打开练习…', async () => ({ page: 'study', from: section, data: await api<Thread>('/threads/' + id) }))
  }
  async function openHistory() {
    if (busy) return
    const current = ++action.current
    setError('')
    setHistoryOpen(true)
    setHistory([])
    setBusy(true)
    setWaiting('正在打开记录…')
    try {
      const rows = await api<HistoryItem[]>('/threads')
      if (current === action.current) setHistory(rows)
    } catch (e) {
      if (current === action.current) setError(message(e))
    } finally {
      if (current === action.current) { setWaiting(''); setBusy(false) }
    }
  }

  const exitButton = managed && <button className="nav-item nav-logout" aria-label="退出登录" disabled={loggingOut} onClick={logout}>
    {loggingOut ? <LoaderCircle className="spin-icon" size={17}/> : <LogOut size={17}/>}<span>{loggingOut ? '正在退出…' : '退出登录'}</span>
  </button>
  if (!overview) return <div className="page-state" role="status">
    {error ? <><p>{error}</p><button onClick={() => { setError(''); refresh() }}>再试一次</button>{exitButton}</>
      : <><div className="loader-orb"/><p>正在打开学习空间…</p></>}
  </div>
  const brand = <button className="brand" onClick={home}><span className="brand-mark"><Leaf size={19}/></span>拾知</button>
  const chatButton = <button className={'nav-item ' + (section === 'chat' ? 'active' : '')}
    aria-label="学习对话" aria-current={route.page === 'chat' ? 'page' : undefined} onClick={chat}>
    <MessagesSquare size={18}/><span><span className="library-nav-suffix">学习</span>对话</span>
  </button>
  const libraryButton = <button className={'nav-item ' + (section === 'library' ? 'active' : '')}
    aria-label="资料管理" aria-current={route.page === 'library' ? 'page' : undefined} onClick={library}>
    <LibraryBig size={18}/><span>资料<span className="library-nav-suffix">管理</span></span>
  </button>
  const status = (waiting || error) && <div className="action-status" role={error ? 'alert' : 'status'}>
    {waiting && <LoaderCircle className="spin-icon" size={18}/>}
    {error || waiting}
    {error && <button aria-label="关闭提示" onClick={() => setError('')}><X size={16}/></button>}
  </div>

  return <div className="shell">
    <aside className={route.page === 'chat' ? 'sidebar sidebar-chat' : 'sidebar'}>
      {brand}
      <nav className="mt-12 space-y-2">
        <button className={'nav-item ' + (section === 'home' ? 'active' : '')} onClick={home}><BookOpen size={18}/>学习空间</button>
        {chatButton}
        {libraryButton}
        <button className="nav-item" onClick={openHistory}><History size={18}/>练习记录</button>
      </nav>
      {route.page === 'chat' && <section className="chat-history" aria-label="会话记录" ref={setChatSidebar}/>}
      <div className="sidebar-note"><p className="eyebrow">小小提醒</p><p className="mt-2 text-sm leading-6">先试着回忆，再去看答案。记忆的入口是想起来。</p></div>
      <div className="sidebar-footer">{exitButton || <>学习会留下痕迹<br/><span>一次回答，一点积累</span></>}</div>
    </aside>
    <main className={'content' + (route.page === 'chat' ? ' chat-content' : '')} aria-busy={busy}>
      <div key={'data' in route ? route.page + route.data.id : route.page} className="route">
        {route.page === 'home' && <Overview data={overview} onRefresh={refresh} onImport={openImport}
          onLibrary={library} onOpenMaterial={material} onPractice={practice}/>}
        {route.page === 'library' && <LibraryPage books={overview.materials} filters={filters} onFilters={setFilters}
          onImport={openImport} onRefresh={refresh} onOpenMaterial={material} onPractice={practice}/>}
        {route.page === 'chat' && <Suspense fallback={<div className="route-loading" role="status"><LoaderCircle className="spin-icon"/>正在打开对话…</div>}>
          <ChatPage books={overview.materials} initialId={chatId.current} ai={overview.ai} sidebar={chatSidebar}
            onSelect={id => { chatId.current = id }} onRead={id => material(id, 'reader')}/>
        </Suspense>}
        {route.page === 'material' && <MaterialPage data={route.data} position={route.position} onResume={resume}
          onChat={discuss} backLabel={section === 'library' ? '返回资料管理' : section === 'chat' ? '返回对话' : '返回学习空间'}
          onBack={backToList} onPractice={practice} onDeleted={() => {
            backToList()
            if (section !== 'home') refresh()
          }}/>}
        {route.page === 'study' && <StudyPage initialThread={route.data}
          backLabel={route.direct ? '返回资料管理' : '返回资料'}
          onBack={route.direct ? backToList : () => material(route.data.material_id)}/>}
      </div>
    </main>
    {opening && <div className="route-loading-overlay" role="status" aria-live="polite">
      <LoaderCircle className="spin-icon" size={28}/><p>{opening}</p>
    </div>}
    <div className="mobile-top">
      {brand}
      <div className="flex items-center gap-1">
        {chatButton}
        {libraryButton}
        <button className="nav-item" onClick={openHistory}><History size={17}/>记录</button>
        {exitButton}
      </div>
    </div>
    {!historyOpen && !opening && status}
    <ImportMaterialDialog open={importOpen} initialCourseId={importCourseId} onClose={() => { setImportOpen(false); setImportCourseId(null) }} onImported={() => {
      setFilters(initialFilters)
      refresh()
    }}/>
    <Dialog open={historyOpen} onOpenChange={value => {
      setHistoryOpen(value)
      if (!value) { action.current++; setWaiting(''); setBusy(false); setError('') }
    }}>
      <DialogContent className="history-panel" aria-describedby={undefined}>
        <p className="eyebrow">学习轨迹</p>
        <DialogTitle className="mt-2 text-2xl">练习记录</DialogTitle>
        <div className="mt-6 space-y-2">
          {status}
          {history.map(item => <button className="history-row" key={item.id} disabled={busy} onClick={() => resume(item.id)}>
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-medium">{item.query || '考点练习'}</p>
              <p className="mt-1 text-xs text-muted-foreground">{item.material} · {item.state === 'passed' ? '已达标' : item.state === 'asking' ? '进行中' : '无依据'}</p>
            </div>
            {item.score !== null && <span className="score score-good">{item.score}</span>}
          </button>)}
          {!history.length && !busy && !error && <p className="py-8 text-center text-sm text-muted-foreground">还没有练习记录。</p>}
        </div>
      </DialogContent>
    </Dialog>
  </div>
}
