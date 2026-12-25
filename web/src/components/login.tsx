import { useState, type FormEvent } from 'react'
import { ArrowRight, Eye, EyeOff, LoaderCircle, LockKeyhole, UserRound } from 'lucide-react'
import { api, message } from '@/api'

type Props = { notice: string; onSuccess: () => Promise<void> }

export function Login({ notice, onSuccess }: Props) {
  const [visible, setVisible] = useState(false)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (pending) return
    const form = event.currentTarget
    const fields = new FormData(form)
    const username = String(fields.get('username') || '').trim()
    if (!username) return setError('请输入账号。')
    setPending(true)
    setError('')
    try {
      const result = await api<{ authenticated: boolean }>('/auth/login', 'POST',
        { username, password: fields.get('password') })
      if (!result.authenticated) throw new Error('暂时无法登录，请重试。')
      await onSuccess()
      form.reset()
    } catch (e) {
      setError(message(e))
      setPending(false)
    }
  }

  return <main className="login-page">
    <section className="login-card" aria-labelledby="welcome">
      <div className="login-art">
        <div className="login-brand"><img src="./leaf.svg" width="36" height="36" alt=""/>拾知</div>
        <p>把学过的，<br/>变成会用的。</p>
        <div className="login-scene" aria-hidden="true">
          <img src="./study.svg" alt=""/>
          <i/><i/><i/>
        </div>
      </div>
      <form className="login-form" method="post" onSubmit={submit} aria-busy={pending}>
        <h1 id="welcome">欢迎回来</h1>
        <p className="login-subtitle" role="status">{notice || '登录后，继续你的学习进度。'}</p>
        <label htmlFor="account">账号</label>
        <div className="login-field">
          <UserRound size={18}/>
          <input id="account" name="username" required maxLength={128} autoFocus autoCapitalize="none"
            autoComplete="username" spellCheck={false} placeholder="请输入账号" onInput={() => setError('')}/>
        </div>
        <label htmlFor="password">密码</label>
        <div className="login-field">
          <LockKeyhole size={18}/>
          <input id="password" name="password" type={visible ? 'text' : 'password'} required maxLength={512}
            autoComplete="current-password" placeholder="请输入密码" onInput={() => setError('')}/>
          <button type="button" aria-label={visible ? '隐藏密码' : '显示密码'} onClick={() => setVisible(!visible)}>
            {visible ? <EyeOff size={18}/> : <Eye size={18}/>}
          </button>
        </div>
        <div className="login-error" role="alert">{error && <span>{error}</span>}</div>
        <button type="submit" className="login-submit" disabled={pending}>
          {pending ? <><LoaderCircle className="spin-icon" size={18}/>正在登录…</> : <>登录<ArrowRight size={18}/></>}
        </button>
      </form>
    </section>
  </main>
}
