// WeKnora v2 界面文案与纯函数映射（D-W3-2）。
//
// 只做"后端真实字段 → 人话"的映射：缺字段不补默认值、不伪造状态；
// 错误提示优先用后端 detail（已是中文人话），并附上 error_code 便于排查。
// W0 起：5xx / 英文异常 / 网关页不再直出，统一走 userError 的人话口径（F-17）。
import { humanizeStatus, safeDetail } from './userError'
import { cleanBlockText } from './textClean'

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
  not_migrated: '分块数据还没初始化完成',
  feature_disabled: '分块管理功能未开启',
  vision_disabled: '视觉补读功能未开启',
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
  if (CHUNK_TYPE_LABELS[type]) return CHUNK_TYPE_LABELS[type]
  return /^[\u4e00-\u9fff]/.test(String(type)) ? String(type) : '其他类型'
}

export function chunkStatusLabel(status) {
  if (!status) return '未标注状态'
  return CHUNK_STATUS_LABELS[status] || '状态未知'
}

export function jobStatusLabel(status) {
  if (!status) return '未标注状态'
  return JOB_STATUS_LABELS[status] || '状态未知'
}

export function isTerminalJob(status) {
  return JOB_TERMINAL.has(status)
}

export function indexStateLabel(state) {
  if (state === 'fresh') return '已同步'
  if (state === 'stale') return '待更新索引'
  return state ? '状态未知' : '未标注'
}

export function embeddingStatusLabel(status) {
  if (status === 'ready') return '向量已就绪'
  if (status === 'deferred') return '向量稍后生成'
  if (status === 'skipped') return '本次不重算向量'
  return status ? '状态未知' : '未标注'
}

export function errorCodeLabel(code) {
  if (!code) return ''
  if (ERROR_CODE_LABELS[code]) return ERROR_CODE_LABELS[code]
  // 未知错误码（如 internal_error 这类英文代号）不直出，统一给可行动的人话
  return /^[\u4e00-\u9fff]/.test(String(code)) ? String(code) : '操作未完成，请稍后重试'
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
  // 5xx / 网络层：不贴原文、不附 error_code
  if (status >= 500 || status === 0) {
    const label = code ? errorCodeLabel(code) : ''
    return humanizeStatus(status, raw, label || '操作失败，请稍后重试')
  }
  // 4xx 也一律不附英文 error_code；已知错误码优先用我们的人话映射（防后端 detail 夹带内部产品名）
  const knownLabel = code && ERROR_CODE_LABELS[code] ? ERROR_CODE_LABELS[code] : ''
  const detail = knownLabel || safeDetail(raw) || safeDetail(errorCodeLabel(code))
  return detail || humanizeStatus(status, '', '操作失败，请稍后重试')
}

export function actionLabel(action) {
  if (!action) return '未标注动作'
  return ACTION_LABELS[action] || '其他修改'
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
    return '表格父块只读：如需修改表格内容，请使用重新解析，不要直接改表格块。'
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
  const index = reindex.index_state ? indexStateLabel(reindex.index_state) : synced
  const embedding = embeddingStatusLabel(reindex.embedding_status)
  return `检索同步状态：${index} · ${embedding}`
}

export function revisionPreview(rev) {
  if (!rev) return ''
  const after = rev.after_json && typeof rev.after_json === 'object' ? rev.after_json : {}
  const text = cleanBlockText(after.text || '')
  if (!text) return '（此修订没有文本快照）'
  return text.length > 120 ? `${text.slice(0, 120)}…` : text
}

/** 修订操作者显示：不裸奔 user/admin/worker 英文账号或代号。 */
export function revisionActorText(actor) {
  const raw = String(actor || '').trim()
  if (!raw) return '系统'
  if (/^(user|admin|human|manual|you)$/i.test(raw)) return '你（人工）'
  if (/^[a-z0-9_.-]+$/i.test(raw)) return '系统'
  return raw
}

/** 备注里明显的测试草稿备注不上屏（不改接口数据，只过滤显示）。 */
export function revisionNoteText(note) {
  const text = cleanBlockText(note)
  if (!text || /^(测试备注|测试用|粘贴测试|联调测试)/.test(text)) return ''
  return text
}

const CONFIDENCE_TEXT = { high: '较高', medium: '中等', low: '偏低' }

/** 清掉补读结果里的英文错误码/内部代号后的人话提示。 */
function cleanResultSnippet(value) {
  return cleanBlockText(value)
    .replace(/\b[Oo][Cc][Rr]\b/g, '扫描识别')
    .replace(/\b[a-z]+_[a-z_]+\b/g, '')
    .replace(/\s{2,}/g, ' ')
    .trim()
}

/**
 * 视觉补读「任务结果」的人话摘要（替代整段 JSON.stringify）：
 * 不把 confidence / model / evidence_status / evidence_keys 等字段名与内部码摆上屏。
 */
export function formatJobResultText(result) {
  if (!result || typeof result !== 'object') return cleanResultSnippet(result) || '暂无结果内容。'
  const lines = []
  const total = Number(result.regions_total)
  const okCount = Number(result.regions_succeeded)
  const failCount = Number(result.regions_failed)
  if (Number.isFinite(total) && total > 0) {
    lines.push(`共处理 ${total} 个区域：成功 ${okCount || 0} 个，未成功 ${failCount || 0} 个。`)
  }
  const drafts = Array.isArray(result.drafts) ? result.drafts : []
  drafts.slice(0, 12).forEach((item, index) => {
    if (!item || typeof item !== 'object') return
    const page = Number(item.page)
    const where = Number.isFinite(page) && page > 0 ? `第 ${page} 页` : `区域 ${index + 1}`
    const structured = item.structured && typeof item.structured === 'object' ? item.structured : {}
    const body =
      cleanResultSnippet(structured.answer || item.text || '') ||
      cleanResultSnippet(structured.evidence_quote || '')
    const conf = CONFIDENCE_TEXT[String(structured.confidence || '').toLowerCase()] || ''
    const parts = [`${where}：`]
    if (body) parts.push(body)
    else parts.push('未读出可用文字')
    if (conf) parts.push(`（把握程度：${conf}）`)
    lines.push(parts.join(''))
  })
  if (drafts.length > 12) lines.push(`…其余 ${drafts.length - 12} 条略。`)
  if (!lines.length) {
    return result.degraded ? '部分区域没有补读成功，可稍后重试。' : '任务已结束，未产生新的补读文本。'
  }
  return lines.join('\n')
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
