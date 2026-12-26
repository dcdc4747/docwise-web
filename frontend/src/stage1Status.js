/**
 * 阶段1 前端展示态的纯函数（D5，契约 §10）。
 *
 * 三条红线：
 * 1. **不把检索到相关内容显示成答案已被证实**：没有后端给出的 `verified_*` 证据状态，
 *    一律按「未核验」展示；`text_source="ocr"` 的出处按 `ocr_unverified` 展示。
 * 2. **不编页码**：页码只能来自后端 `page` 或 `block_id` 的 `p{页序}_b*`；解析不出 → 「页码待定」。
 * 3. **区分「无依据拒答」与「服务不可用」**：没有出处是拒答（不是故障）；有 `error` 才是服务不可用。
 *
 * 只消费契约里已批准/可选的字段：`mode`、`retrieval`（`used/degraded/fallback_reason`）、
 * `sources`/`source_block_ids`、可选 `evidence[]`/`answer_status`、`text_source`、`/api/health.features`。
 */

import { parseBlockId } from './blockLabel'

export const EVIDENCE_STATUS = {
  verified_text: { label: '已核验（文字）', tone: 'ok' },
  verified_cross_modal: { label: '已核验（交叉）', tone: 'ok' },
  visual_only: { label: '仅视觉补读', tone: 'visual' },
  ocr_unverified: { label: 'OCR 未核验', tone: 'warn' },
  conflict: { label: '证据冲突', tone: 'danger' },
  unverified: { label: '未核验', tone: 'muted' },
}

const VALID_STATUS = new Set(Object.keys(EVIDENCE_STATUS))

const SOURCE_LABELS = {
  'text-layer': '文字层',
  ocr: 'OCR',
  engine: '翻译结果',
  'text-layer-backfill': '文字层回填',
  vision: '视觉补读',
}

/** 表号引用校验三态（后端 `/ask` 可选 `verification.status`；只认这三个枚举）。 */
export const VERIFICATION_STATUS = {
  table_match: {
    label: '表格引用已核验',
    tone: 'ok',
    hint: '回答引用了问题指定表格的表体块。',
  },
  table_unverified: {
    label: '表格归属未核验',
    tone: 'warn',
    hint: '引用中未包含指定表格的表体块，请对照原文核对。',
  },
  table_mismatch: {
    label: '引用校验未通过',
    tone: 'danger',
    hint: '回答引用了其他表格，已拒绝给出确定答案以避免串表。',
  },
}

const VALID_VERIFICATION = new Set(Object.keys(VERIFICATION_STATUS))

/** 证据状态 → 人话标签；未知/缺省返回空串（不编造）。 */
export function evidenceStatusLabel(status) {
  return (EVIDENCE_STATUS[status] && EVIDENCE_STATUS[status].label) || ''
}

function _stringList(value) {
  if (!Array.isArray(value)) return []
  return value.map((item) => String(item || '')).filter(Boolean)
}

/**
 * 消费可选 `verification`（`/ask` 三态：table_match / table_unverified / table_mismatch）。
 * 没有该字段或状态非法 → null（旧响应行为不变，不显示校验块）。
 */
export function normalizeVerification(input) {
  const source = input && typeof input === 'object' ? input : {}
  const raw =
    source.verification && typeof source.verification === 'object'
      ? source.verification
      : null
  if (!raw) return null
  const status = String(raw.status || '')
  if (!VALID_VERIFICATION.has(status)) return null
  const meta = VERIFICATION_STATUS[status]
  return {
    status,
    label: meta.label,
    tone: meta.tone,
    hint: meta.hint,
    requestedTables: _stringList(raw.requested_tables),
    citedTables: _stringList(raw.cited_tables),
    matchedBodyTables: _stringList(raw.matched_body_tables),
    answerReplaced: status === 'table_mismatch',
  }
}

/**
 * 把 `/ask` 原始响应映射成前端轮次可消费的形状（兼容旧字段名）：
 * 旧 `answer`/`source_block_ids`/`mode`/`retrieval` 与可选 `verification`/`evidence[]`/`chunks[]`。
 */
export function normalizeAskResponse(payload) {
  if (!payload || typeof payload !== 'object') return null
  const sources = Array.isArray(payload.source_block_ids)
    ? payload.source_block_ids.map(String)
    : Array.isArray(payload.sources)
      ? payload.sources.map(String)
      : []
  const answer = String(payload.answer ?? payload.text ?? '')
  return {
    text: answer,
    answer,
    sources,
    mode: String(payload.mode || ''),
    retrieval:
      payload.retrieval && typeof payload.retrieval === 'object'
        ? payload.retrieval
        : null,
    verification: normalizeVerification(payload),
    evidence: Array.isArray(payload.evidence) ? payload.evidence : [],
    chunks: Array.isArray(payload.chunks) ? payload.chunks : [],
    // W4.6 冻结字段（可选；缺省 null/空串，不伪造；qa_trace 不消费）
    answerStatus: typeof payload.answer_status === 'string' ? payload.answer_status : '',
    claims: Array.isArray(payload.claims) ? payload.claims : null,
    citationCheck:
      payload.citation_check && typeof payload.citation_check === 'object'
        ? payload.citation_check
        : null,
    jsonStatus: typeof payload.json_status === 'string' ? payload.json_status : '',
    requestCount:
      typeof payload.request_count === 'number' &&
      Number.isFinite(payload.request_count)
        ? payload.request_count
        : null,
    qaTraceId:
      typeof payload.qa_trace_id === 'string' && payload.qa_trace_id
        ? payload.qa_trace_id
        : null,
    // W4.7 冻结字段（可选；缺省 undefined/null，不伪造）
    refusalReason: typeof payload.refusal_reason === 'string' ? payload.refusal_reason : '',
    claimsAvailable:
      typeof payload.claims_available === 'boolean' ? payload.claims_available : null,
    validClaimIds: Array.isArray(payload.valid_claim_ids) ? payload.valid_claim_ids : null,
    evidenceLevel: 'evidence_level' in payload ? payload.evidence_level : undefined,
    inferenceOnly: Boolean(payload.inference_only),
    supportingExcerpt:
      typeof payload.supporting_excerpt === 'string' ? payload.supporting_excerpt : '',
    unresolvedParts: Array.isArray(payload.unresolved_parts) ? payload.unresolved_parts : [],
    questionParts: Array.isArray(payload.question_parts) ? payload.question_parts : [],
    unresolved: Array.isArray(payload.unresolved) ? payload.unresolved : null,
    contextRoles: 'context_roles' in payload ? payload.context_roles : undefined,
    contextRoleSummary:
      'context_role_summary' in payload ? payload.context_role_summary : undefined,
    supplementaryRecall:
      payload.supplementary_recall && typeof payload.supplementary_recall === 'object'
        ? payload.supplementary_recall
        : null,
  }
}

/** 检索 `used` 词表 → 人话（兼容旧词表与 `legacy_*` / `chunk_*` 新词表）；未知不编造。 */
const USED_LABELS = {
  full_context: '全文上下文',
  fts: '词法检索（FTS5）',
  legacy_fts: '词法检索（FTS5）',
  chunk_fts: '词法检索（FTS5）',
  hybrid_rerank: '混合检索（重排）',
  legacy_hybrid_rerank: '混合检索（重排）',
  chunk_hybrid_rerank: '混合检索（重排）',
  hybrid_rrf: '混合检索（RRF）',
  legacy_hybrid_rrf: '混合检索（RRF）',
  chunk_hybrid_rrf: '混合检索（RRF）',
}

export function retrievalUsedLabel(used) {
  return USED_LABELS[String(used || '')] || ''
}

/** 页序（0 起）→ 人读页码（1 起）；显式页码优先，其次由 block_id 推导，否则 null。 */
export function pageOf(blockId, explicitPage) {
  if (Number.isFinite(explicitPage) && explicitPage > 0) return Number(explicitPage)
  const parsed = parseBlockId(blockId)
  return parsed ? parsed.page + 1 : null
}

/** 证据状态：只认后端给的有效枚举；缺省按来源推导（ocr → ocr_unverified，其余 unverified）。 */
export function evidenceStatusOf(status, textSource) {
  if (VALID_STATUS.has(status)) return status
  return textSource === 'ocr' ? 'ocr_unverified' : 'unverified'
}

/**
 * 把一轮回答的出处整理成证据列表。
 * 优先用后端可选字段 `turn.evidence[]`；没有就用 `turn.sources`（block_id 列表）推导，
 * 且**绝不**把没有 `verified_*` 状态的出处标成已核验。
 */
export function normalizeEvidence(turn, { textSource = '' } = {}) {
  const rawEvidence = Array.isArray(turn && turn.evidence) ? turn.evidence : []
  const rawChunks = Array.isArray(turn && turn.chunks) ? turn.chunks : []
  const rawSources = Array.isArray(turn && turn.sources) ? turn.sources : []
  let rows = []

  if (rawEvidence.length) {
    rows = rawEvidence.map((item) => {
      const entry = item && typeof item === 'object' ? item : {}
      const blockId = String(entry.block_id || entry.blockId || entry.id || '')
      return {
        blockId,
        page: pageOf(blockId, entry.page),
        status: evidenceStatusOf(entry.evidence_status || entry.status, textSource),
        source: String(entry.source || ''),
      }
    })
  } else if (rawChunks.length) {
    // 可选新字段 chunks[]（无 evidence[] 时回落；都没有再走旧 sources 兼容路径）
    rows = rawChunks.map((item) => {
      const entry = item && typeof item === 'object' ? item : {}
      const blockId = String(
        entry.legacy_block_id ||
          entry.block_id ||
          entry.blockId ||
          entry.chunk_key ||
          entry.id ||
          '',
      )
      return {
        blockId,
        page: pageOf(blockId, entry.page),
        status: evidenceStatusOf(entry.evidence_status || entry.status, textSource),
        source: String(entry.source_channel || entry.source || ''),
      }
    })
  } else {
    rows = rawSources.map((src) => {
      if (src && typeof src === 'object') {
        const blockId = String(src.block_id || src.blockId || src.id || '')
        return {
          blockId,
          page: pageOf(blockId, src.page),
          status: evidenceStatusOf(src.evidence_status || src.status, textSource),
          source: String(src.source || ''),
        }
      }
      const blockId = String(src || '')
      return {
        blockId,
        page: pageOf(blockId),
        status: evidenceStatusOf('', textSource),
        source: textSource === 'ocr' ? 'ocr' : '',
      }
    })
  }

  return rows
    .filter((row) => row.blockId)
    .map((row) => {
      const meta = EVIDENCE_STATUS[row.status] || EVIDENCE_STATUS.unverified
      return {
        ...row,
        statusLabel: meta.label,
        tone: meta.tone,
        pageLabel: row.page ? `第 ${row.page} 页` : '页码待定',
        sourceLabel: SOURCE_LABELS[row.source] || '',
      }
    })
}

const ANSWER_VIEW = {
  verified: {
    kind: 'verified',
    label: '已核验证据',
    tone: 'ok',
    hint: '出处与核验状态均由后端给出。',
  },
  unverified: {
    kind: 'unverified',
    label: '有出处 · 未核验',
    tone: 'muted',
    hint: '检索到出处不等于答案已被证实：以下出处尚未核验，请点回原文核对。',
  },
  conflict: {
    kind: 'conflict',
    label: '证据存在冲突',
    tone: 'danger',
    hint: '不同来源互相矛盾，请对照原文判断，不要直接采信结论。',
  },
  refused: {
    kind: 'refused',
    label: '无依据拒答',
    tone: 'warn',
    hint: '没有找到可引用的原文出处——这是无依据拒答，不是服务不可用。',
  },
  unavailable: {
    kind: 'unavailable',
    label: '服务不可用',
    tone: 'error',
    hint: '模型或检索服务暂时不可用，这不是「无依据拒答」；可以稍后重试。',
  },
  pending: {
    kind: 'pending',
    label: '生成中',
    tone: 'muted',
    hint: '',
  },
  verification_failed: {
    kind: 'verification_failed',
    label: '引用校验未通过',
    tone: 'danger',
    hint: '回答引用了问题指定之外的表格，已拒绝给出确定答案以避免串表。',
  },
}

/** 推导这一轮回答的展示态（已核验 / 未核验 / 冲突 / 无依据拒答 / 服务不可用）。 */
export function deriveAnswerStatus(turn, { textSource = '', evidence = null } = {}) {
  if (turn && turn.error) return { ...ANSWER_VIEW.unavailable }
  const ev = evidence || normalizeEvidence(turn, { textSource })
  const answer = String((turn && turn.text) || '').trim()
  const explicit = String((turn && turn.answerStatus) || '')

  if (explicit === 'verified') return { ...ANSWER_VIEW.verified }
  if (explicit === 'unverified') return { ...ANSWER_VIEW.unverified }
  if (explicit === 'conflict') return { ...ANSWER_VIEW.conflict }
  if (explicit === 'refused') return { ...ANSWER_VIEW.refused }
  if (explicit === 'unavailable') return { ...ANSWER_VIEW.unavailable }

  const verification = normalizeVerification(turn)
  if (verification && verification.status === 'table_mismatch') {
    return { ...ANSWER_VIEW.verification_failed }
  }

  if (!ev.length) {
    if (!answer) {
      if (turn && turn.done) {
        return {
          ...ANSWER_VIEW.unavailable,
          hint: '服务没有返回答案，这不是「无依据拒答」；可以稍后重试。',
        }
      }
      return { ...ANSWER_VIEW.pending }
    }
    return { ...ANSWER_VIEW.refused }
  }
  if (ev.some((item) => item.status === 'conflict')) {
    return { ...ANSWER_VIEW.conflict }
  }
  const allVerified = ev.every(
    (item) => item.status === 'verified_text' || item.status === 'verified_cross_modal',
  )
  if (allVerified) return { ...ANSWER_VIEW.verified }
  return { ...ANSWER_VIEW.unverified }
}

const FALLBACK_HINTS = {
  embedding_unavailable: '嵌入服务不可用',
  embedding_rate_limited: '嵌入服务限流',
  embedding_timeout: '嵌入服务超时',
  embedding_config_missing: '未配置嵌入模型',
  rerank_unavailable: '重排服务不可用',
  rerank_timeout: '重排服务超时',
  rerank_rate_limited: '重排服务限流',
  visual_unavailable: '未使用视觉补读',
  hybrid_unavailable: '混合检索不可用',
  retrieval_error: '检索服务异常',
  decouple_retrieval_unavailable: '解耦检索服务不可用',
  legacy_adapter_error: '旧检索适配器异常',
  legacy_adapter_failed: '旧检索适配器异常',
  legacy_library_scope_fts_only: '全库范围仅支持词法检索',
}

/** 降级原因 → 人话（不展示内部原始分）。 */
export function fallbackDetail(reason, used) {
  const key = String(reason || '')
  const hint = FALLBACK_HINTS[key] || ''
  const base =
    used === 'hybrid_rrf' || String(used).endsWith('_hybrid_rrf')
      ? '已降级为融合排序（RRF）'
      : '已降级为词法检索（FTS5）'
  return hint ? `${base}（${hint}）` : base
}

/** 推导检索展示态：正常混合检索不吹成「已核验」；降级要如实说降级。 */
export function deriveRetrievalStatus(turn) {
  const retrieval = turn && turn.retrieval
  const mode = String((turn && turn.mode) || '')
  if (!retrieval || typeof retrieval !== 'object') {
    return {
      degraded: false,
      label: '',
      detail: '',
      tone: 'muted',
      mode,
      used: '',
      usedLabel: '',
    }
  }
  const used = String(retrieval.used || '')
  const reason = String(retrieval.fallback_reason || '')
  const usedLabel = retrievalUsedLabel(used)
  if (retrieval.degraded) {
    return {
      degraded: true,
      label: '检索已降级',
      detail: fallbackDetail(reason, used),
      tone: 'warn',
      mode,
      used,
      usedLabel,
      reason,
    }
  }
  if (mode === 'hybrid') {
    return {
      degraded: false,
      label: '混合检索',
      detail: '',
      tone: 'ok',
      mode,
      used,
      usedLabel,
    }
  }
  return {
    degraded: false,
    label: '',
    detail: '',
    tone: 'muted',
    mode,
    used,
    usedLabel,
  }
}

/** 可选新字段 `chunks[]` → 只读摘要（缺失时返回空数组，不编造）。 */
export function normalizeChunks(turn) {
  const raw = Array.isArray(turn && turn.chunks) ? turn.chunks : []
  return raw
    .filter((item) => item && typeof item === 'object')
    .map((item) => {
      const page = Number(item.page)
      return {
        chunkKey: String(item.chunk_key || ''),
        blockId: String(
          item.legacy_block_id || item.block_id || item.chunk_key || '',
        ),
        chunkType: String(item.chunk_type || ''),
        page: Number.isFinite(page) && page > 0 ? page : null,
        tableNumber: item.table_number ? String(item.table_number) : '',
        headingPath: Array.isArray(item.heading_path)
          ? item.heading_path.map(String)
          : [],
        evidenceStatus: String(item.evidence_status || ''),
      }
    })
    .filter((row) => row.chunkKey || row.blockId)
}

/**
 * 可选 `chunks[]` 状态展示（只展示后端真实给出的字段）：
 * `locked` / `revision` / `editable` / `indexState` 仅在响应里确实存在时才带上，
 * 缺失不补默认值（避免把旧响应/未提供字段说成已知状态）。
 */
export function normalizeChunkStatuses(turn) {
  const raw = Array.isArray(turn && turn.chunks) ? turn.chunks : []
  return raw
    .filter((item) => item && typeof item === 'object')
    .map((item) => {
      const page = Number(item.page)
      const row = {
        chunkKey: String(item.chunk_key || ''),
        blockId: String(
          item.legacy_block_id || item.block_id || item.chunk_key || '',
        ),
        chunkType: String(item.chunk_type || ''),
        page: Number.isFinite(page) && page > 0 ? page : null,
        tableNumber: item.table_number ? String(item.table_number) : '',
        evidenceStatus: String(item.evidence_status || ''),
        headingPath: Array.isArray(item.heading_path)
          ? item.heading_path.map(String)
          : [],
      }
      if (typeof item.locked === 'boolean') row.locked = item.locked
      if (typeof item.editable === 'boolean') row.editable = item.editable
      if (typeof item.index_state === 'string' && item.index_state) {
        row.indexState = item.index_state
      }
      if (
        item.revision !== null &&
        item.revision !== undefined &&
        item.revision !== '' &&
        Number.isFinite(Number(item.revision))
      ) {
        row.revision = Number(item.revision)
      }
      return row
    })
    .filter((row) => row.chunkKey || row.blockId)
}

/** 组合视图：组件直接渲染它，纯函数可单测。 */
export function buildAnswerView(turn, { textSource = '' } = {}) {
  const evidence = normalizeEvidence(turn, { textSource })
  return {
    answer: deriveAnswerStatus(turn, { textSource, evidence }),
    retrieval: deriveRetrievalStatus(turn),
    verification: normalizeVerification(turn),
    evidence,
    chunks: normalizeChunks(turn),
    chunkStatuses: normalizeChunkStatuses(turn),
  }
}

/** 阶段1 能力开关（来自 `GET /api/health.features`；缺省一律「未启用」，不猜成已启用）。 */
export const FEATURE_DEFS = [
  { key: 'stage1_hybrid_retrieval', label: '混合检索' },
  { key: 'stage1_evidence_backfill', label: '证据回填' },
  { key: 'stage1_vision_read', label: '视觉补读' },
  { key: 'stage1_structured_parser', label: '可选结构化解析' },
  { key: 'stage1_mcp', label: 'MCP 连接器' },
  { key: 'stage1_zotero', label: 'Zotero 连接器' },
  { key: 'stage1_provider_resilience', label: '模型服务故障兜底' },
  { key: 'stage1_deepseek_json_repair', label: '模型返回格式修复重试' },
]

export function featureStates(features) {
  const flags = features && typeof features === 'object' ? features : {}
  return FEATURE_DEFS.map((def) => {
    const enabled = flags[def.key] === true
    return { ...def, enabled, text: enabled ? '已启用' : '未启用' }
  })
}

const CONNECTOR_STATES = {
  disabled: { label: '未启用', tone: 'muted' },
  not_configured: { label: '未配置', tone: 'muted' },
  unauthorized: { label: '未授权', tone: 'warn' },
  unavailable: { label: '不可用', tone: 'warn' },
  mock: { label: '演示模式（非真实连接）', tone: 'warn' },
  ok: { label: '已连接', tone: 'ok' },
}

/**
 * 连接器错误 → 用户能懂的中文：不外露 `ZOTERO_LOCAL=true` 这类环境变量名或内部接口串。
 */
export function connectorErrorText(value) {
  const raw = String(value || '').trim()
  if (!raw) return ''
  if (/ZOTERO_LOCAL|Zotero 本地 API|开启本地 API/i.test(raw)) {
    return '请确认本机已安装文献管理软件（Zotero 7 或更高版本）并在其设置中开启本地连接'
  }
  return raw
    .replace(/\b[A-Z][A-Z0-9_]{3,}=(?:true|false|\S+)/g, '')
    .replace(/本地 API/g, '本地连接')
    .replace(/\s{2,}/g, ' ')
    .trim()
}

/** 连接器状态文案：mock 永远显式标「非真实连接」，不把未连接装成已连接。 */
export function connectorStatusView(status) {
  const data = status && typeof status === 'object' ? status : {}
  const state = String(data.state || 'unknown')
  const provider = String(data.provider || '')
  const base = CONNECTOR_STATES[state] || { label: '状态未知', tone: 'muted' }
  let label = base.label
  if (state === 'ok' && provider === 'mock') label = 'Mock 模拟（非真实连接）'
  const hints = []
  if (provider === 'mock' && state !== 'mock') hints.push('当前为演示数据，不代表真实连接')
  if (data.last_error) hints.push(connectorErrorText(data.last_error))
  return {
    state,
    provider,
    label,
    tone: base.tone,
    hint: hints.join('；'),
  }
}
