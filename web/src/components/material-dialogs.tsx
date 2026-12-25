import { useEffect, useState } from 'react'
import { FileStack, LoaderCircle, X } from 'lucide-react'
import { api, message, type Course } from '@/api'
import { Button } from './ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from './ui/dialog'

type ImportProps = {
  open: boolean
  onClose: () => void
  onImported: () => void
  initialCourseId?: number | null
}

export function ImportMaterialDialog({ open, onClose, onImported, initialCourseId = null }: ImportProps) {
  const maxBatchFiles = 20
  const [mode, setMode] = useState<'paste' | 'files'>('paste')
  const [title, setTitle] = useState('')
  const [markdown, setMarkdown] = useState('')
  const [files, setFiles] = useState<File[]>([])
  const [courses, setCourses] = useState<Course[]>([])
  const [courseId, setCourseId] = useState(initialCourseId ?? 0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!open) return
    setCourseId(initialCourseId ?? 0)
    setMode('paste')
    setFiles([])
    setTitle('')
    setMarkdown('')
    setError('')
    api<Course[]>('/courses').then(setCourses).catch(() => setCourses([]))
  }, [open, initialCourseId])

  async function submit() {
    if (busy) return
    if (mode === 'paste' && !markdown.trim()) return setError('先粘贴一份 Markdown 资料。')
    if (mode === 'files' && !files.length) return setError('先选择至少一份资料文件。')
    setBusy(true)
    setError('')
    try {
      if (mode === 'paste') {
        await api('/materials', 'POST', { title, markdown, course_id: courseId || null })
        onImported()
        onClose()
      } else {
        const query = courseId ? '?course_id=' + courseId : ''
        const form = new FormData()
        files.forEach(file => form.append('files', file))
        const result = await api<{ imported: number; failed: number; items: { name: string; status: string; error?: string }[] }>(
          '/materials/files' + query, 'POST', form)
        const failed = result.items.filter(item => item.status === 'failed')
        if (failed.length) {
          setError(`已导入 ${result.imported} 份，${failed.length} 份失败。${failed[0].error || ''}`)
          if (result.imported) onImported()
        } else {
          onImported()
          onClose()
        }
      }
    } catch (e) {
      setError(message(e))
    } finally {
      setBusy(false)
    }
  }

  return <Dialog open={open} onOpenChange={value => {
    if (!value && !busy) { setError(''); onClose() }
  }}>
    <DialogContent aria-busy={busy}>
      <DialogTitle>添加学习资料</DialogTitle>
      <DialogDescription className="mt-2 text-sm leading-6 text-muted-foreground">
        可以粘贴正文，也可以一次选择多份 Markdown、TXT、PDF 或 DOCX。每份资料会单独整理和跟踪进度。
      </DialogDescription>
      <div className="mt-6 space-y-4">
        <div className="material-import-tabs" role="tablist" aria-label="资料来源">
          <button type="button" role="tab" aria-selected={mode === 'paste'} onClick={() => { setMode('paste'); setError('') }}>粘贴内容</button>
          <button type="button" role="tab" aria-selected={mode === 'files'} onClick={() => { setMode('files'); setError('') }}><FileStack size={15}/>批量选择文件</button>
        </div>
        <label className="field"><span>归入课程</span>
          <select className="input" value={courseId} disabled={busy} onChange={e => setCourseId(Number(e.target.value))}>
            <option value={0}>暂不归入课程</option>
            {courses.map(course => <option key={course.id} value={course.id}>{course.name}</option>)}
          </select>
        </label>
        {mode === 'paste' ? <>
          <input aria-label="资料名称" className="input" value={title} disabled={busy} maxLength={100}
            onChange={e => setTitle(e.target.value)} placeholder="资料名称，可留空使用一级标题"/>
          <textarea aria-label="资料原文" className="input min-h-64 resize-y leading-6" value={markdown} disabled={busy}
            onChange={e => setMarkdown(e.target.value)} placeholder={'# 资料标题\n\n## 第一章\n\n把需要掌握的内容写在这里……'}/>
        </> : <>
          <label className="material-file-picker">
            <input type="file" multiple accept=".md,.markdown,.txt,.pdf,.docx" disabled={busy}
              onChange={e => {
                const selected = Array.from(e.target.files ?? [])
                e.target.value = ''
                if (selected.length > maxBatchFiles) {
                  setError(`一次最多选择 ${maxBatchFiles} 份资料，请分批导入。`)
                  setFiles(selected.slice(0, maxBatchFiles))
                } else {
                  setError('')
                  setFiles(selected)
                }
              }}/>
            <FileStack size={22}/><span>选择多份资料</span><small>支持 Markdown、TXT、PDF、DOCX，单个文件最多 4 MB，一次最多 20 份</small>
          </label>
          {!!files.length && <div className="material-file-list">{files.map(file => <div key={file.name + file.size + file.lastModified}><span>{file.name}</span><button type="button" aria-label={'移除 ' + file.name} onClick={() => setFiles(current => current.filter(item => item !== file))}><X size={14}/></button></div>)}</div>}
        </>}
        {error && <p role="alert" className="text-sm text-[#b6483a]">{error}</p>}
        <Button className="w-full" disabled={busy} onClick={submit}>
          {busy ? <><LoaderCircle className="spin-icon"/>正在逐份导入…</> : mode === 'files' ? `导入 ${files.length || ''} 份资料` : '导入并整理'}
        </Button>
      </div>
    </DialogContent>
  </Dialog>
}

type DeleteProps = {
  material: { id: number; title: string }
  onClose: () => void
  onDeleted: () => void
}

export function DeleteMaterialDialog({ material, onClose, onDeleted }: DeleteProps) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function remove() {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      await api('/materials/' + material.id, 'DELETE')
      onDeleted()
    } catch (e) {
      setError(message(e))
      setBusy(false)
    }
  }

  return <Dialog open onOpenChange={value => { if (!value && !busy) onClose() }}>
    <DialogContent aria-busy={busy}>
      <DialogTitle>删除这份资料？</DialogTitle>
      <DialogDescription className="mt-3 text-sm leading-6 text-muted-foreground [overflow-wrap:anywhere]">
        《{material.title}》的原文、摘要、考点、练习和复习记录都会一起删除，无法恢复。学习对话中的历史消息和纪要会保留。
      </DialogDescription>
      {error && <p role="alert" className="mt-3 text-sm text-[#b6483a]">{error}</p>}
      <div className="mt-6 flex justify-end gap-2">
        <Button variant="outline" disabled={busy} onClick={onClose}>先保留</Button>
        <Button variant="destructive" disabled={busy} onClick={remove}>
          {busy ? <><LoaderCircle className="spin-icon"/>正在删除…</> : '删除'}
        </Button>
      </div>
    </DialogContent>
  </Dialog>
}
