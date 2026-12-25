import { checkAccess } from './session'

export type Settings = { name: string; push_time: string; daily_limit: number }
export type Book = {
  id: number; title: string; example: number; total: number; mastered: number; opened: string
}
export type LibraryItem = Book & {
  concept_count: number; relation_count: number
  created: string; practice_topic_id: number | null
  course_id: number | null; course_name: string | null
  status: 'not_started' | 'waiting' | 'pending' | 'running' | 'complete' | 'failed' | 'outdated'
  total_chunks: number; indexed_chunks: number; failed_chunks: number; error: string | null
}
export type Course = {
  id: number; name: string; description: string; created: string; updated: string
  material_count: number; topic_count: number; mastered: number
}
export type MaterialPage = {
  items: LibraryItem[]; page: number; page_size: number; total: number; total_pages: number
}
export type Review = {
  topic_id: number; title: string; material_id: number; material: string; completed: string | null
}
export type Overview = {
  now: string; ai: boolean; settings: Settings; pass_score: number
  materials: Book[]; reviews: Review[]; streak: number; week: { date: string; count: number }[]
}
export type RecordItem = {
  id: number; state: 'asking' | 'passed' | 'no_evidence'; query: string | null
  question: string | null; updated: string
}
export type HistoryItem = RecordItem & {
  material_id: number; material: string; score: number | null; mode: 'local' | 'ai'
}
export type Topic = {
  id: number; title: string; section: string; due: string; last_pass: string | null; source: number
  last_review_at: string | null
}
type ReviewRating = 'again' | 'hard' | 'good' | 'easy'
export type ReviewPlan = {
  due: string; rating: ReviewRating; counted: boolean; day_rating: ReviewRating | null
}
export type MaterialView = 'practice' | 'reader' | 'knowledge'
export type Passage = { number: number; heading: string; body: string }
export type Citation = { number: number; quote: string }
export type MaterialPosition = {
  view: MaterialView; citation?: Citation; selected?: number; search?: string
  readerSearch?: string; origin?: 'knowledge' | 'practice'
}
export type Concept = { id: number; name: string; description: string; sources: Citation[] }
export type Relation = {
  id: number; source: number; target: number; label: string; description: string; sources: Citation[]
}
export type Knowledge = Pick<LibraryItem, 'status' | 'indexed_chunks' | 'total_chunks' | 'error'> & {
  concepts: Concept[]; relations: Relation[]
}
export type Detail = {
  chunks: Passage[]
  id: number; title: string; summary: string; markdown: string; topics: Topic[]; history: RecordItem[]
  course_id: number | null
}
export type VoiceDelivery = {
  fluency: string; tone: string; emphasis: string
  confidence: string; tension: string; evidence: string; suggestion: string
}
export type VoiceReport = {
  timing?: 'words' | 'volume'
  delivery?: VoiceDelivery | null
  seconds: number; pauses: { at: number; seconds: number }[]
  characters_per_minute: number | null; pitch_span: number | null
  tips: string[]; interview_feedback?: string
}
export type VoicePreview = { voice_id: string; transcript: string; report: VoiceReport }
export type Thread = Omit<HistoryItem, 'material' | 'score' | 'updated'> & {
  review: ReviewPlan | null
  topic_id: number | null; pass_score: number; explanation: string; voice_host: string; voice_delivery: boolean
  sources: Passage[]
  attempts: { turn: number; answer: string; score: number; feedback: string; follow_up: string | null; voice?: VoiceReport }[]
}
export type Start = {material_id: number; topic_id: number} | {material_id: number; query: string}

export type ChatItem = { id: number; title: string; updated: string }
export type ChatFile = {
  id: number; name: string; size: number; status: 'pending' | 'ready' | 'failed'; error: string | null
}
export type ChatBook = Pick<Book, 'id' | 'title' | 'total' | 'mastered'>
export type QuizBook = ChatBook & {
  topics: (Pick<Topic, 'id' | 'title' | 'last_pass' | 'due'> & { last_score: number | null })[]
}
export type Draft = { title: string; markdown: string; material_id: number | null }
export type ChatSource = { ref: number; kind: 'material' | 'file'; id: number; number: number; title: string }
export type StudyStep = { label: string; done: boolean; count?: number; ok?: boolean }
export type ChatEvidence = {
  status: 'supported' | 'partial' | 'insufficient' | 'available'
  count: number; checked: boolean
}
export type ChatRun = {
  id: number; text: string; guided: boolean; can_resume: boolean; steps: StudyStep[]
  supplements: string[]
  status: 'running' | 'completed' | 'stopped' | 'failed' | 'interrupted'
  preview: string; stage: string; error: string
  steps_done: number; steps_total: number; evidence_count: number
}
export type ChatMessage = {
  id: number; role: 'user' | 'assistant' | 'note' | 'quiz'; content: string; created: string
  supplement?: boolean; remembered?: number
  thread?: Thread; citations?: ChatSource[]; draft?: Draft; material_id?: number; steps?: StudyStep[]
  quiz?: { id: number; title: string }; lookups?: { kind: 'progress' | 'search'; count: number }[]
  evidence?: ChatEvidence
}
export type ChatHistory = { messages: ChatMessage[]; more: boolean }
export type Conversation = ChatItem & ChatHistory & {
  revision: number; pinned: string; memory: string; materials: ChatBook[]; files: ChatFile[]
  shared: string; run: ChatRun | null
}
export type LearningMemory = {
  id: number; kind: 'goal' | 'preference' | 'gap'; content: string; updated: string; corrected: boolean
  chat_title: string | null; material_title: string | null; score: number | null
}
export type LearningProfile = { version: number; enabled: boolean; items: LearningMemory[] }
export type ChatPreferences = Pick<Conversation, 'title' | 'memory' | 'pinned' | 'shared'> & {
  learning?: { version: number; enabled: boolean; edits: { id: number; updated: string; content: string | null }[] }
}

export async function api<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  let response: Response
  try {
    response = await fetch('./api' + path, {
      method,
      headers: body && !(body instanceof Blob) && !(body instanceof FormData) ? {'Content-Type': 'application/json'}
        : body instanceof Blob ? {'Content-Type': 'application/octet-stream'} : undefined,
      body: body instanceof Blob || body instanceof FormData ? body : body ? JSON.stringify(body) : undefined,
    })
  } catch {
    throw new Error('暂时连不上学习服务，请稍后重试。')
  }
  if (path !== '/auth/login') checkAccess(response)
  const data = await response.json().catch(() => null)
  if (!response.ok || !data) throw new Error(data?.detail || '学习服务暂时不可用，请稍后重试。')
  return data
}

export function message(error: unknown) {
  return error instanceof Error ? error.message : '操作没有完成，请重试。'
}

export const weekdays = ['日', '一', '二', '三', '四', '五', '六']
export function shortDate(iso: string) {
  const [,month,day] = iso.split('T')[0].split('-')
  return Number(month) + '月' + Number(day) + '日'
}
export function weekday(iso: string) {
  return weekdays[new Date(iso.slice(0,10) + 'T12:00:00').getDay()]
}
