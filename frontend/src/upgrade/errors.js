/**
 * [UPG-W0] 报错人话化 —— 全站统一的「技术错误 → 用户看得懂的一句话」。
 *
 * 为什么要有这一层：后端 500 时 FastAPI 的默认 detail 是英文 `Internal Server Error`；
 * 浏览器 fetch 断网时抛的是 `Failed to fetch` / `Load failed`；`apiJson` 兜底文案是
 * `请求失败（HTTP 502）`——这些都会被原样塞进界面（「没归集成功（Failed to fetch）」）。
 * 用户既看不懂，也不知道下一步该做什么。
 *
 * 口径（三条，别扩成"替用户猜原因"）：
 * 1. **业务文案原样保留**：后端 detail 是中文业务原因（如「块不存在」「用户名或密码错误」）
 *    的，一律原样透出——那是服务端最准的话，这里不重写、不吞掉；
 * 2. **只翻译技术话术**：网络层异常、HTTP 5xx 默认英文、常见的 4xx 英文短语，
 *    统一换成人话 + 一句下一步（稍后再试 / 检查网络 / 重新登录）；
 * 3. **空文案给兜底**：调用方传 `fallback`，绝不把 `undefined` / 空串印到界面上。
 *
 * 纯函数、不依赖 DOM，可在任意 store / 组件里直接用；`auth.js` 与 `weknoraApi.js`
 * 已在请求出口统一调用它，页面层拿到的 `err.message` 就已经是人话。
 */

/** 网络层异常（fetch 抛出的 TypeError / 浏览器离线 / 代理拒绝连接）。 */
const NETWORK_RE =
  /failed to fetch|networkerror|network request failed|load failed|fetch failed|err_network|err_internet_disconnected|err_connection|econnrefused|econnreset|enotfound|etimedout/i

/** 英文技术短语 → 人话（整句匹配，避免误伤业务 detail 里的普通单词）。 */
const TECH_PHRASES = [
  [/^(internal server error|internal error)$/i, '服务暂时出了点问题，请稍后再试'],
  [/^(bad gateway)$/i, '服务暂时连不上，请稍后再试'],
  [/^(service unavailable|temporarily unavailable)$/i, '服务正在维护或繁忙，请稍后再试'],
  [/^(gateway time-?out|request timeout)$/i, '服务响应超时，请稍后再试'],
  [/^(not found)$/i, '没有找到这条内容，可能已被删除或不属于当前账号'],
  [/^(forbidden)$/i, '没有权限执行这个操作'],
  [/^(unauthorized)$/i, '登录已过期，请重新登录'],
  [/^(method not allowed)$/i, '当前操作不受支持'],
  [/^(unprocessable entity|validation error)$/i, '提交的内容格式不对，请检查后重试'],
  [/^(too many requests)$/i, '操作太频繁，请稍等片刻再试'],
  [/^(bad request)$/i, '请求内容有误，请检查后重试'],
]

/** 按 HTTP 状态码给一句人话（没有服务端 detail 时用）。 */
export function humanizeStatus(status, fallback = '操作没成功，请稍后再试') {
  const code = Number(status) || 0
  if (code === 401) return '登录已过期，请重新登录'
  if (code === 403) return '没有权限执行这个操作'
  if (code === 404) return '没有找到这条内容，可能已被删除或不属于当前账号'
  if (code === 408) return '请求超时了，请稍后再试'
  if (code === 409) return '这条内容刚被别处改过，刷新后再试'
  if (code === 413) return '文件太大了，超出了服务允许的大小'
  if (code === 422) return '提交的内容格式不对，请检查后重试'
  if (code === 429) return '操作太频繁，请稍等片刻再试'
  if (code >= 500) return `服务暂时出了点问题（HTTP ${code}），请稍后再试`
  if (code >= 400) return `请求没有成功（HTTP ${code}），请稍后再试`
  return fallback
}

/**
 * 把任意错误（Error / 字符串 / 后端 detail）变成一句人话。
 *
 * @param {unknown} error Error 实例、字符串或 `{message, status}`
 * @param {string} [fallback] 拿不到任何文案时的兜底
 * @returns {string}
 */
export function humanizeError(error, fallback = '操作没成功，请稍后再试') {
  const raw =
    typeof error === 'string'
      ? error
      : error && typeof error.message === 'string'
        ? error.message
        : ''
  const text = raw.trim()
  if (!text) return fallback

  if (NETWORK_RE.test(text)) return '网络连不上服务，请检查网络后重试'

  // 「请求失败（HTTP 500）」这种我们自己的兜底串 → 按状态码重说
  const bare = text.match(/^请求失败（HTTP\s*(\d{3})）$/)
  if (bare) return humanizeStatus(bare[1], fallback)

  for (const [re, message] of TECH_PHRASES) {
    if (re.test(text)) return message
  }

  // 技术英文夹在长句里（例如 detail = "500 Internal Server Error"）：只替换那一段，其余保留
  if (/internal server error/i.test(text)) {
    return text.replace(/internal server error/gi, '服务暂时出了点问题').replace(/\s+/g, ' ').trim()
  }

  // 业务文案：原样透出
  return text
}

/**
 * 从「HTTP 状态 + 响应体」提炼一句人话（`auth.js` / `weknoraApi.js` 共用）。
 *
 * @param {number} status HTTP 状态码
 * @param {{detail?: unknown}} body 解析后的 JSON 体（可为空对象）
 * @param {string} [fallback]
 */
export function humanizeHttpError(status, body, fallback = '操作没成功，请稍后再试') {
  const detail = body && body.detail
  if (typeof detail === 'string' && detail.trim()) {
    return humanizeError(detail, humanizeStatus(status, fallback))
  }
  if (Array.isArray(detail) && detail.length) {
    const parts = detail
      .map((item) => (item && typeof item.msg === 'string' ? item.msg : ''))
      .filter(Boolean)
    if (parts.length) return parts.join('；')
    return '提交的内容格式不对，请检查后重试'
  }
  return humanizeStatus(status, fallback)
}
