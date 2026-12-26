// 前端鉴权：令牌存取 + 统一请求封装 + 临时票据（给带不了请求头的三种请求用）。
//
// 为什么需要票据：进度推送（EventSource）、PDF 预览（iframe）、文件下载（<a href>）
// 这三种请求是浏览器自己发起的，**没法带 Authorization 请求头**，所以先换一张
// 60 秒有效、绑定"用户+任务+用途"的票据，拼在 URL 上。

import { apiUrl } from './api'
import { mockResponse } from './mock/contract'
import { humanizeError, humanizeHttpError } from './upgrade/errors'

const TOKEN_KEY = 'docwise_token'

let unauthorizedHandler = null

export function getToken() {
  return localStorage.getItem(TOKEN_KEY) || sessionStorage.getItem(TOKEN_KEY) || ''
}

export function setToken(token, remember = true) {
  clearToken()
  const store = remember ? localStorage : sessionStorage
  store.setItem(TOKEN_KEY, token)
}

export function clearToken() {
  localStorage.removeItem(TOKEN_KEY)
  sessionStorage.removeItem(TOKEN_KEY)
}

/** 登录失效时的统一回调（由 App.vue 注册：回登录页并提示）。 */
export function setUnauthorizedHandler(fn) {
  unauthorizedHandler = fn
}

function authHeaders() {
  const token = getToken()
  return token ? { Authorization: `Bearer ${token}` } : {}
}

function errorMessage(status, body) {
  // [UPG-W0] 报错人话化：业务 detail 原样透出，英文技术话术（Internal Server Error 等）
  // 与 HTTP 兜底文案统一换成用户看得懂的一句话（见 upgrade/errors.js）。
  return humanizeHttpError(status, body)
}

/** 带令牌的 fetch；遇到 401 会清令牌并触发统一回调。 */
export async function authFetch(path, options = {}) {
  // 契约 mock（D2 / issue #94）：`localStorage.docwise_mock === '1'` 时，
  // 契约 §2 的新增端点（N1–N29）由 mock 直接应答；其余请求返回 null，照旧打真后端。
  // 默认关闭——忘了这行也无所谓，因为开关默认是关的。
  const mocked = mockResponse(path, options)
  if (mocked) return mocked
  const response = await fetch(apiUrl(path), {
    ...options,
    headers: { ...(options.headers || {}), ...authHeaders() },
  })
  if (response.status === 401) {
    clearToken()
    if (unauthorizedHandler) unauthorizedHandler()
  }
  return response
}

/** 带令牌 + JSON 解析 + 错误信息归一化。204 返回 null。 */
export async function apiJson(path, options = {}) {
  let response
  try {
    response = await authFetch(path, options)
  } catch (err) {
    // [UPG-W0] 断网 / 服务没起来时 fetch 抛的是英文 TypeError（Failed to fetch）——
    // 在出口统一换成人话，页面层不必各自猜。
    throw new Error(humanizeError(err, '网络连不上服务，请检查网络后重试'))
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}))
    throw new Error(errorMessage(response.status, body))
  }
  if (response.status === 204) return null
  try {
    return await response.json()
  } catch {
    throw new Error('服务返回的内容看不懂，请稍后重试')
  }
}

// ---------------------------------------------------------------- 账号相关
export async function login(username, password) {
  return apiJson('/api/auth/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
  })
}

export async function register(username, password) {
  return apiJson('/api/auth/register', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
  })
}

export async function demoLogin() {
  return apiJson('/api/auth/demo-login', { method: 'POST' })
}

export async function fetchMe() {
  return apiJson('/api/auth/me')
}

export async function logout() {
  try {
    await apiJson('/api/auth/logout', { method: 'POST' })
  } finally {
    clearToken()
  }
}

// ---------------------------------------------------------------- 票据
/** 换一张票据（scope: 'files' 预览/下载，'events' 进度推送）。 */
export async function ticketFor(taskId, scope) {
  const data = await apiJson('/api/auth/ticket', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ task_id: taskId, scope }),
  })
  return data.ticket
}

/** 拼出带票据的 URL（用于 EventSource / iframe / 下载）。 */
export async function urlWithTicket(path, taskId, scope) {
  const ticket = await ticketFor(taskId, scope)
  const joiner = path.includes('?') ? '&' : '?'
  return apiUrl(`${path}${joiner}ticket=${encodeURIComponent(ticket)}`)
}
