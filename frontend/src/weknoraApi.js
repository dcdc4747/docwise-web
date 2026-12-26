// WeKnora v2 块管理 / 视觉补读任务 API 封装（D-W3-2）。
//
// 统一走 authFetch（带令牌、401 统一回登录）；错误统一解析成
// { detail, errorCode, status }，兼容旧 `{ detail }` 形状与 FastAPI 校验数组。
// 这里不硬编码任何用户/文档数据，也不打印请求头或令牌。

import { authFetch } from './auth'
import { humanizeError } from './upgrade/errors'

export class WeknoraApiError extends Error {
  constructor(message, { status = 0, errorCode = '', detail = '' } = {}) {
    super(message)
    this.name = 'WeknoraApiError'
    this.status = status
    this.errorCode = errorCode
    this.detail = detail
  }
}

function detailFromBody(body) {
  const detail = body && body.detail
  if (typeof detail === 'string' && detail.trim()) return detail.trim()
  if (Array.isArray(detail) && detail.length) {
    return detail
      .map((item) => {
        if (typeof item === 'string') return item
        if (item && typeof item.msg === 'string') return item.msg
        return '参数不合法'
      })
      .join('；')
  }
  return ''
}

/** 解析后端错误体：`{detail, error_code}` 与旧 `{detail}` 都兼容。 */
export function parseErrorBody(body, status = 0) {
  const detail = detailFromBody(body)
  const rawCode = body && body.error_code
  const errorCode = typeof rawCode === 'string' ? rawCode : ''
  return {
    // [UPG-W0] 报错人话化：业务 detail 原样保留；英文技术话术 / 空 detail 按状态码说人话
    detail: humanizeError(detail, humanizeError(`请求失败（HTTP ${status}）`)),
    errorCode,
    status,
  }
}

function buildQuery(query) {
  if (!query) return ''
  const parts = []
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === '') continue
    parts.push(`${encodeURIComponent(key)}=${encodeURIComponent(String(value))}`)
  }
  return parts.length ? `?${parts.join('&')}` : ''
}

async function request(path, { method = 'GET', query, body } = {}) {
  const init = { method }
  if (body !== undefined) {
    init.headers = { 'Content-Type': 'application/json' }
    init.body = JSON.stringify(body)
  }
  let response
  try {
    response = await authFetch(`${path}${buildQuery(query)}`, init)
  } catch {
    const message = '网络异常，请检查连接后重试'
    throw new WeknoraApiError(message, {
      status: 0,
      errorCode: 'network_error',
      detail: message,
    })
  }
  if (!response.ok) {
    const parsed = await response.json().catch(() => ({}))
    const info = parseErrorBody(parsed, response.status)
    throw new WeknoraApiError(info.detail, info)
  }
  if (response.status === 204) return null
  return response.json()
}

function encodeKey(value) {
  return encodeURIComponent(String(value))
}

// ---------------------------------------------------------------- 块管理（8）

export function listChunks({
  documentId,
  generation,
  chunkType,
  status,
  page,
  limit,
  cursor,
} = {}) {
  return request('/api/chunks', {
    query: {
      document_id: documentId,
      generation,
      chunk_type: chunkType,
      status,
      page,
      limit,
      cursor,
    },
  })
}

export function getChunk(chunkKey, { generation } = {}) {
  return request(`/api/chunks/${encodeKey(chunkKey)}`, {
    query: { generation },
  })
}

export function listChunkRevisions(chunkKey, { limit } = {}) {
  return request(`/api/chunks/${encodeKey(chunkKey)}/revisions`, {
    query: { limit },
  })
}

export function updateChunk(
  chunkKey,
  { text, note, expectedRevision, reindex = true, generation } = {},
) {
  const body = { text, reindex }
  if (note !== undefined && note !== null) body.note = note
  if (expectedRevision !== undefined && expectedRevision !== null) {
    body.expected_revision = expectedRevision
  }
  return request(`/api/chunks/${encodeKey(chunkKey)}`, {
    method: 'PATCH',
    query: { generation },
    body,
  })
}

export function rollbackChunk(
  chunkKey,
  { revision, expectedRevision, generation } = {},
) {
  const body = { revision }
  if (expectedRevision !== undefined && expectedRevision !== null) {
    body.expected_revision = expectedRevision
  }
  return request(`/api/chunks/${encodeKey(chunkKey)}/rollback`, {
    method: 'POST',
    query: { generation },
    body,
  })
}

export function lockChunk(chunkKey, locked, { generation } = {}) {
  return request(`/api/chunks/${encodeKey(chunkKey)}/lock`, {
    method: 'POST',
    query: { generation },
    body: { locked: Boolean(locked) },
  })
}

export function archiveChunk(chunkKey, { generation } = {}) {
  return request(`/api/chunks/${encodeKey(chunkKey)}/archive`, {
    method: 'POST',
    query: { generation },
  })
}

export function restoreChunk(chunkKey, { generation } = {}) {
  return request(`/api/chunks/${encodeKey(chunkKey)}/restore`, {
    method: 'POST',
    query: { generation },
  })
}

// ---------------------------------------------------------------- 视觉任务（4）

export function createVisionIngestJob({
  documentId,
  parseArtifactId,
  regions,
  idempotencyKey,
} = {}) {
  const body = { document_id: documentId, regions }
  if (parseArtifactId !== undefined && parseArtifactId !== null && parseArtifactId !== '') {
    body.parse_artifact_id = parseArtifactId
  }
  if (idempotencyKey !== undefined && idempotencyKey !== null && String(idempotencyKey).trim()) {
    body.idempotency_key = String(idempotencyKey).trim()
  }
  return request('/api/vision/ingest-jobs', { method: 'POST', body })
}

export function listVisionIngestJobs({
  documentId,
  status,
  limit,
  cursor,
} = {}) {
  return request('/api/vision/ingest-jobs', {
    query: { document_id: documentId, status, limit, cursor },
  })
}

export function getVisionIngestJob(jobId) {
  return request(`/api/vision/ingest-jobs/${encodeKey(jobId)}`)
}

export function cancelVisionIngestJob(jobId) {
  return request(`/api/vision/ingest-jobs/${encodeKey(jobId)}/cancel`, {
    method: 'POST',
  })
}
