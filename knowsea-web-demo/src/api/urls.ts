/**
 * 图片 URL 辅助。
 *
 * `<img>` 标签无法携带 Authorization 请求头，后端图片接口允许用查询参数传令牌；
 * 这里保持既有行为不变，仅把 ChatPage / UploadPage 中重复的实现收敛到一处。
 * 令牌键名从 client.ts 导入，与 HTTP 客户端共用同一份来源，避免两处硬编码漂移。
 */

import { TOKEN_KEY } from './client'

export function imgUrl(path: string): string {
  const token = localStorage.getItem(TOKEN_KEY) || ''
  if (!token || !path.startsWith('/')) return path
  return `${path}${path.includes('?') ? '&' : '?'}token=${encodeURIComponent(token)}`
}
