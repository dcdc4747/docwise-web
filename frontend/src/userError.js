/**
 * 错误人话化（W0 设计系统升级层）。
 *
 * 为什么单独一个模块：全站几十处失败分支都在拼「请求失败（HTTP 500）」「Failed to fetch」
 * 或后端原始 detail，用户看不懂、也不知道下一步做什么。这里统一成两句人话：
 * ① 能说清原因的（短中文业务句）保留原句；
 * ② 技术串（HTTP 状态码 / 英文异常 / 堆栈 / 网关页）一律换成对应状态的人话。
 *
 * 口径（与 frontend-upgrade-plan.md §3.3 / F-16 一致）：
 * - 4xx 短中文业务提示（如「用户名或密码错误」「修订号已变化，请刷新后重试」）保留；
 * - 5xx 若后端给了短中文说明也保留（如「炸了」），否则「服务暂时不可用，请稍后重试」；
 * - 网络层异常（TypeError / Failed to fetch / offline）→「网络连接中断，请检查网络后重试」；
 * - 纯英文、数组校验串、超过 80 字或含技术词的 detail 不直出。
 *
 * 纯函数、无依赖、不读环境，方便单测。
 */

export const NETWORK_TEXT = '网络连接中断，请检查网络后重试'
export const SERVER_TEXT = '服务暂时不可用，请稍后重试'
export const AUTH_TEXT = '登录已过期，请重新登录'
export const FORBIDDEN_TEXT = '没有权限执行这个操作'
export const NOT_FOUND_TEXT = '没有找到这项内容'
export const BUSY_TEXT = '操作有点频繁，请稍后再试'
export const PARAM_TEXT = '请求参数有误，请检查后再试'
export const DEFAULT_TEXT = '操作失败，请稍后重试'

/** 技术串特征：出现任意一个就不该让用户看到。 */
const TECHNICAL_RE =
  /(traceback|internal server error|failed to fetch|networkerror|network request failed|load failed|typeerror|referenceerror|syntaxerror|sqlite|exception|errno|econnrefused|enotfound|etimedout|timed out|stack trace|bad gateway|service unavailable|gateway time-?out|nginx|apache|<\s*html|http\s*[45]\d\d)/i

const CJK_RE = /[\u4e00-\u9fff]/

/**
 * 服务端/异常给的 detail 能不能直接给用户看。
 * @returns {string} 可以直出就返回 trim 后的句子，否则空串
 */
export function safeDetail(detail) {
  if (typeof detail !== 'string') return ''
  const text = detail.trim()
  if (!text || text.length > 80) return ''
  if (TECHNICAL_RE.test(text)) return ''
  if (!CJK_RE.test(text)) return ''
  return text
}

/**
 * 把 (HTTP 状态码, 后端 detail) 归一成用户口径。
 * @param {number} status 0 表示网络层没拿到响应
 * @param {unknown} detail 后端 detail（字符串/数组/对象均可）
 * @param {string} [fallback] 都没命中时的兜底句
 */
export function humanizeStatus(status, detail, fallback = DEFAULT_TEXT) {
  const code = Number(status) || 0
  const safe = safeDetail(detail)
  if (code === 0) return NETWORK_TEXT
  if (code === 401) return safe || AUTH_TEXT
  if (code === 403) return safe || FORBIDDEN_TEXT
  if (code === 404) return safe || NOT_FOUND_TEXT
  if (code === 408 || code === 429) return safe || BUSY_TEXT
  if (code >= 500) return safe || SERVER_TEXT
  if (code === 400 || code === 422) return safe || PARAM_TEXT
  return safe || fallback || DEFAULT_TEXT
}

/**
 * 把 catch 到的异常归一成用户口径。
 * 已经是我们自己抛出的人话（短中文）会原样保留，避免二次加工。
 */
export function humanizeError(err, fallback = DEFAULT_TEXT) {
  if (err && typeof err === 'object') {
    const status = Number(err.status || err.statusCode || 0)
    if (status > 0) return humanizeStatus(status, err.detail || err.message, fallback)
    const msg = typeof err.message === 'string' ? err.message : ''
    if (msg && TECHNICAL_RE.test(msg)) return NETWORK_TEXT
    const safe = safeDetail(msg)
    if (safe) return safe
    return fallback || DEFAULT_TEXT
  }
  if (typeof err === 'string') {
    if (TECHNICAL_RE.test(err)) return NETWORK_TEXT
    return safeDetail(err) || fallback || DEFAULT_TEXT
  }
  return fallback || DEFAULT_TEXT
}

/** 是不是「网络层没连上」这一类异常（给需要区分重试/离线的分支用）。 */
export function isNetworkError(err) {
  if (!err) return false
  const msg = typeof err === 'string' ? err : String(err.message || '')
  if (/failed to fetch|networkerror|network request failed|load failed|offline/i.test(msg)) return true
  if (typeof err === 'object' && err.name === 'TypeError' && /fetch|network/i.test(msg)) return true
  return false
}
