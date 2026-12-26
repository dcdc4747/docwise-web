// WeKnora v2 界面文案与纯函数映射（D-W3-2）。
//
// 只做"后端真实字段 → 人话"的映射：缺字段不补默认值、不伪造状态；
// 错误提示优先用后端 detail（已是中文人话），并附上 error_code 便于排查。
// W0 起：5xx / 英文异常 / 网关页不再直出，统一走 userError 的人话口径（F-17）。
import { humanizeStatus, safeDetail } from './userError'

const CHUNK_TYPE_LABELS = {
  paragraph: '段落',
  table: '表格父块',
  table_row: '表格行',
  caption: '图注',
  heading: '标题',
  formula: '公式',
  code: '代码',
  list: '列表',
  list_item: '列表项',
  quote: '引文',
}

const CHUNK_STATUS_LABELS = {
  active: '生效',
  archived: '已归档',
}

const JOB_STATUS_LABELS = {
  queued: '排队中',
  running: '处理中',
  succeeded: '已完成',
  partial: '部分成功',
  failed: '失败',
  cancelled: '已取消',
}

const JOB_TERMINAL = new Set(['succeeded', 'partial', 'failed', 'cancelled'])

const ERROR_CODE_LABELS = {
  document_not_found: '文档不存在或无权访问',
  chunk_not_found: '检索块不存在或无权访问',
  revision_not_found: '目标修订不存在',
  generation_not_found: '指定的切块代不存在或不属于该文档',
  chunk_not_editable: '该块不可编辑（表格块 / 受保护块 / 已归档）',
  invalid_rollback: '只能回滚到更早的修订',
  revision_conflict: '修订号已变化，请刷新后重试',
  not_migrated: '数据库尚未迁移 WeKnora v2 表结构',
  feature_disabled: 'WeKnora v2 功能未开启',
  vision_disabled: 'WeKnora v2 视觉补读功能未开启',
  invalid_request: '请求参数不合法',
  invalid_text: '块文本不能为空',
  job_not_found: '视觉任务不存在或无权访问',
  job_terminal: '任务已结束，不能再取消',
  worker_abandoned: '处理中断（worker 超时）',
  provider_unavailable: '视觉服务暂不可用',
  provider_timeout: '视觉服务超时',
  rate_limited: '请求过于频繁，请稍后再试',
  parse_failed: '视觉结果解析失败',
  budget_exceeded: '超出视觉补读预算',
  network_error: '网络异常，请检查连接后重试',
}

const ACTION_LABELS = {
  create: '初始创建',
  edit: '人工编辑',
  rollback: '回滚',
  carry: '跨代搬运',
}

const REGION_KIND_LABELS = {
  auto: '自动',
  figure: '图',
  table: '表',
  formula: '公式',
  text: '文字',
}

export function chunkTypeLabel(type) {
  if (!type) return '未标注类型'
  return CHUNK_TYPE_LABELS[type] || String(type)
}

export function chunkStatusLabel(status) {
  if (!status) return '未标注状态'
  return CHUNK_STATUS_LABELS[status] || String(status)
}

export function jobStatusLabel(status) {
  if (!status) return '未标注状态'
  return JOB_STATUS_LABELS[status] || String(status)
}

export function isTerminalJob(status) {
  return JOB_TERMINAL.has(status)
}

export function indexStateLabel(state) {
  if (state === 'fresh') return 'fresh · 已同步'
  if (state === 'stale') return 'stale · 待重建索引'
  return state ? String(state) : '未标注'
}

export function embeddingStatusLabel(status) {
  if (status === 'ready') return 'ready · 向量已就绪'
  if (status === 'deferred') return 'deferred · 向量稍后补'
  if (status === 'skipped') return 'skipped · 跳过向量重算'
  return status ? String(status) : '未标注'
}

export function errorCodeLabel(code) {
  if (!code) return ''
  return ERROR_CODE_LABELS[code] || String(code)
}

/** 把 API 错误（WeKnoraApiError 或普通 Error）转成上屏中文。 */
export function errorText(err) {
  if (!err) return '操作失败'
  const code = typeof err.errorCode === 'string' ? err.errorCode : ''
  const status = Number(err.status || 0)
  const raw =
    typeof err.detail === 'string' && err.detail.trim()
      ? err.detail.trim()
      : typeof err.message === 'string' && err.message.trim()
        ? err.message.trim()
        : ''
  // 5xx / 网络层：不贴原文、不附 error_code（技术细节留给 console 与排查）
  if (status >= 500 || status === 0) {
    const label = code ? errorCodeLabel(code) : ''
    return humanizeStatus(status, raw, label || '操作失败，请稍后重试')
  }
  const detail = safeDetail(raw)
  const fallback = code ? errorCodeLabel(code) : ''
  const message = detail || fallback || humanizeStatus(status, raw, '操作失败，请稍后重试')
  if (code && !message.includes(code)) return `${message}（${code}）`
  return message
}

export function actionLabel(action) {
  if (!action) return '未标注动作'
  return ACTION_LABELS[action] || String(action)
}

export function regionKindLabel(kind) {
  if (!kind) return REGION_KIND_LABELS.auto
  return REGION_KIND_LABELS[kind] || String(kind)
}

/** 表格父块 / 受保护块 / 已归档块：只读或不可归档的判据。 */
export function isReadOnlyChunk(chunk) {
  if (!chunk) return false
  return (
    chunk.editable === false ||
    chunk.table_protected === true ||
    chunk.chunk_type === 'table'
  )
}

export function isTableChunk(chunk) {
  if (!chunk) return false
  return chunk.table_protected === true || chunk.chunk_type === 'table'
}

export function readOnlyReason(chunk) {
  if (!chunk) return ''
  if (isTableChunk(chunk)) {
    return '表格父块只读：修改表格请走重新解析（新建解析产物与切块代），不要直接改表格块。'
  }
  if (Array.isArray(chunk.protected_kinds) && chunk.protected_kinds.length) {
    return '受保护块只读（包含代码 / 公式 / 链接 / 表格等保护区）。'
  }
  if (chunk.editable === false) return '该块不可编辑。'
  if (chunk.status === 'archived') return '该块已归档，恢复后才能编辑。'
  return ''
}

export function canArchiveChunk(chunk) {
  if (!chunk) return false
  if (isReadOnlyChunk(chunk)) return false
  return chunk.status !== 'archived'
}

export function canRollbackRevision(chunk, revision) {
  if (!chunk || !revision) return false
  if (isReadOnlyChunk(chunk)) return false
  if (chunk.status === 'archived') return false
  return Number(revision.revision) < Number(chunk.revision)
}

export function reindexSummary(reindex) {
  if (!reindex || typeof reindex !== 'object') return ''
  const synced = reindex.synced === true ? '已同步' : '未同步'
  const index = indexStateLabel(reindex.index_state)
  const embedding = embeddingStatusLabel(reindex.embedding_status)
  return `重索引：${synced} · 索引 ${index} · 向量 ${embedding}`
}

export function revisionPreview(rev) {
  if (!rev) return ''
  const after = rev.after_json && typeof rev.after_json === 'object' ? rev.after_json : {}
  const text = typeof after.text === 'string' ? after.text : ''
  if (!text) return '（此修订没有文本快照）'
  return text.length > 120 ? `${text.slice(0, 120)}…` : text
}

export function formatJobRegions(regions) {
  if (!Array.isArray(regions)) return '未提供区域'
  if (!regions.length) return '无区域'
  return regions
    .map((item, index) => {
      if (!item || typeof item !== 'object') return `第 ${index + 1} 项`
      const page = item.page === undefined || item.page === null ? '?' : item.page
      const kind = regionKindLabel(item.kind)
      const bbox = Array.isArray(item.bbox) ? `（${item.bbox.join(', ')}）` : ''
      return `第 ${page} 页 · ${kind}${bbox}`
    })
    .join('；')
}
