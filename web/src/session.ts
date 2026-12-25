const initial = document.querySelector<HTMLMetaElement>('meta[name="shizhi-session"]')?.content
export const managed = initial === 'guest' || initial === 'active'
export const initiallySignedIn = initial !== 'guest'

export function checkAccess(response: Response) {
  if (managed && response.status === 401) {
    window.dispatchEvent(new Event('shizhi:expired'))
    throw new Error('请重新登录后继续。')
  }
}

export async function isSignedIn() {
  const response = await fetch('./api/auth/session', { cache: 'no-store' })
  if (!response.ok) throw new Error('暂时无法确认登录状态。')
  return (await response.json()).authenticated === true
}
