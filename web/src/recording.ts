import { checkAccess } from './session'
import type { VoicePreview } from './api'

// 只在确认后提交给本应用。语音服务的凭据和连接留在服务端。
export async function previewRecording(
  threadId: number, turn: number, audio: Blob, signal: AbortSignal, host: string, delivery: boolean,
): Promise<VoicePreview> {
  if (!host) throw new Error('语音服务暂不可用，请先用文字回答。')
  signal.throwIfAborted()
  const decoder = new OfflineAudioContext(1, 1, 16000)
  const recording = await decoder.decodeAudioData(await audio.arrayBuffer())
  const length = Math.min(recording.length, 120 * 16000)
  const pcm = new DataView(new ArrayBuffer(length * 2))
  const channels = Array.from({length: recording.numberOfChannels}, (_, i) => recording.getChannelData(i))
  for (let i = 0; i < length; i++) {
    let sample = 0
    for (const channel of channels) sample += channel[i]
    sample /= channels.length
    pcm.setInt16(i * 2, Math.round(Math.max(-1, Math.min(1, sample)) * 32767), true)
  }
  signal.throwIfAborted()
  const headers = new Headers({'Content-Type': 'application/octet-stream', 'X-Voice-Host': host})
  if (delivery) headers.set('X-Voice-Delivery', '1')
  const response = await fetch('./api/threads/' + threadId + '/voice?turn=' + turn, {
    method: 'POST', headers, body: pcm.buffer, signal,
  }).catch(() => {
    throw new Error('连接中断，未能收到转写结果。重新发送前请确认网络正常。')
  })
  checkAccess(response)
  const data = await response.json().catch(() => null)
  if (!response.ok || !data?.voice_id || typeof data.transcript !== 'string' || !data.report) {
    throw new Error(typeof data?.detail === 'string' ? data.detail : '这次录音没有处理成功。')
  }
  return data
}
