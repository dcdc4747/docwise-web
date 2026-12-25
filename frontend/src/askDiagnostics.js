/**
 * 问答诊断展示的纯函数（W4.6 D 组）。
 *
 * 红线：**只用现有响应字段，缺什么就如实说缺什么**——
 * - 不伪造候选池、逐候选 rerank 分数、模型实际 prompt 或 JSON 解析状态；
 * - 最终上下文若响应未单独返回，只按 `chunks[]/evidence[]` 的 `text/parent_text`
 *   按契约 §16.2 同口径**重建预览**，并明确标注"重建，不等于模型实际 prompt"；
 * - 未来 A 批准的新字段（`retrieval.candidates` / `context` / `json_status` 等）
 *   存在时优先消费，缺省保持旧响应行为不变。
 */

import {
  evidenceStatusLabel,
  fallbackDetail,
  normalizeVerification,
  retrievalUsedLabel,
} from './stage1Status'

export const STAGE_LABELS = {
  scope: '作用域',
  fts: '词法检索（FTS5）',
  dense: '向量检索（Dense）',
  rrf: 'RRF 融合',
  rerank: '重排（Rerank）',
  parent_expand: '父块展开',
  dual_compare: '影子对比（dual_compare）',
}

const STAGE_EXTRA_LABELS = {
  cache_hits: '缓存命中',
  cache_misses: '缓存未命中',
  query_embed_calls: '查询嵌入调用',
  legacy_used: 'legacy used',
  legacy_degraded: 'legacy 降级',
  legacy_fallback_reason: 'legacy 降级原因',
  legacy_hits: 'legacy 命中数',
  chunks_used: 'chunks used',
  chunks_degraded: 'chunks 降级',
  chunks_fallback_reason: 'chunks 降级原因',
  chunks_error: 'chunks 错误',
  chunks_hits: 'chunks 命中数',
  overlap_key_count: '重叠 chunk 数',
  overlap_legacy_block_count: '重叠旧块数',
  overlap_keys: '重叠键',
}

const STAGE_BASE_KEYS = new Set(['name', 'ok', 'n_in', 'n_out', 'ms'])

export const ANSWER_STATUS_LABELS = {
  answered: '已回答',
  partial: '部分回答',
  insufficient_evidence: '证据不足',
  no_hit: '无命中',
  error: '结构化错误',
}

export const CLAIM_SUPPORT_LABELS = {
  supported: '已支持',
  weak: '弱支持',
  unsupported: '不支持',
}

export const CITATION_STATUS_LABELS = {
  supported: '已支持',
  partial: '部分支持',
  unsupported: '不支持',
  no_claim: '无 claim',
}

export const JSON_STATUS_LABELS = {
  ok: 'JSON 正常',
  repaired: 'JSON 已修复',
  failed: 'JSON 解析/修复失败',
}

/** W4.7 拒答原因（前端按现有字段推导；后端 refusal_reason 缺失时才使用）。 */
export const REFUSAL_REASON_LABELS = {
  not_refusal: '非拒答',
  no_hit: '无命中（未调用模型）',
  structured_error: '结构化错误（JSON 失败 / 空答案）',
  no_valid_claim: '证据不足：无有效 claim',
  claims_unsupported: '证据不足：claims 均不被支持',
  model_insufficient: '证据不足：模型声明证据不足或校验判定',
  partial: '部分回答（未拒答）',
  unknown: '未返回 answer_status，无法判断',
}

/** W4.7 冻结 `refusal_reason` 枚举（后端权威）。 */
export const BACKEND_REFUSAL_REASON_LABELS = {
  none: '非拒答',
  no_hit: '无命中',
  model_insufficient: '模型判证据不足',
  no_valid_claim: '无有效 claim',
  claims_unsupported: 'claims 均不支持',
  recall_exhausted: '补召回后仍证据不足',
  structured_error: '结构化错误',
  table_mismatch: '表号引用冲突',
}

export function refusalReasonLabel(code) {
  const key = String(code || '')
  if (!key) return '未返回'
  return BACKEND_REFUSAL_REASON_LABELS[key]
    ? `${BACKEND_REFUSAL_REASON_LABELS[key]}（${key}）`
    : `未识别的 refusal_reason：${key}`
}

export const EVIDENCE_LEVEL_LABELS = {
  strong: '强支持',
  weak: '弱支持',
  none: '无有效证据',
}

export function evidenceLevelLabel(level) {
  const key = String(level || '')
  if (!key) return '未返回'
  return EVIDENCE_LEVEL_LABELS[key]
    ? `${EVIDENCE_LEVEL_LABELS[key]}（${key}）`
    : `未识别的证据强度：${key}`
}

export const CONTEXT_ROLE_LABELS = {
  focus: '锚点',
  direct: '直接证据',
  relation: '关系补充',
  parent: '父块',
  neighbor: '邻居',
}

export const CONTEXT_ROLE_ORDER = ['focus', 'direct', 'relation', 'parent', 'neighbor']

export const UNRESOLVED_KIND_LABELS = {
  table: '表格',
  figure: '图',
  formula: '公式',
  subquestion: '子问题',
  other: '其他',
}

export const UNRESOLVED_REASON_LABELS = {
  ref_not_in_context: '显式引用未在上下文命中',
  model_unresolved: '模型标注未解决',
}

export const SUPPLEMENTARY_OUTCOME_LABELS = {
  added: '已补充新增命中',
  no_change: '补召回后无新增',
  failed: '补召回失败',
  skipped: '跳过',
}

export const SUPPLEMENTARY_TRIGGER_LABELS = {
  missing_explicit_refs: '缺显式表/图/公式引用',
  duplicate_crowding: '重复块挤占',
  'missing_explicit_refs+duplicate_crowding': '缺显式引用 + 重复块挤占',
}

export const SUPPLEMENTARY_REASON_LABELS = {
  not_supported_in_agent_chain: 'Agent 链路不支持补召回',
  no_hit: '无命中',
}

/**
 * 按现有字段推导拒答原因（**推导值，不是后端权威枚举**）：
 * - `no_hit` / `error` / `insufficient_evidence` / `partial` / `answered`；
 * - `insufficient_evidence` 再按 claims 细分：无 claims、全 unsupported、其余归模型/校验判定。
 * 缺 `answer_status` 时返回 `unknown`，不猜测。
 */
export function deriveRefusalReason(input) {
  const src = input && typeof input === 'object' ? input : {}
  const status = String(src.answerStatus || '')
  const claims = Array.isArray(src.claims) ? src.claims : null
  const jsonStatus = String(src.jsonStatus || '')
  const requestCount =
    typeof src.requestCount === 'number' && Number.isFinite(src.requestCount)
      ? src.requestCount
      : null
  const retrieval = src.retrieval && typeof src.retrieval === 'object' ? src.retrieval : null
  const retrievalBits = []
  if (retrieval) {
    if (retrieval.degraded) {
      retrievalBits.push(`检索降级（${retrieval.fallback_reason || '未给原因'}）`)
    }
    if (retrieval.error) retrievalBits.push(`检索错误：${retrieval.error}`)
  }
  const suffix = retrievalBits.length ? `；${retrievalBits.join('；')}` : ''
  const base = (code, detail) => ({
    code,
    label: REFUSAL_REASON_LABELS[code] || REFUSAL_REASON_LABELS.unknown,
    detail: `${detail}${suffix}`,
    derived: true,
  })

  if (!status) {
    return base(
      'unknown',
      '响应未返回 answer_status（旧响应，或 Agent 链路尚未透出结构化字段）；拒答原因需后端 refusal_reason 字段',
    )
  }
  if (status === 'no_hit') {
    return base(
      'no_hit',
      requestCount === 0
        ? 'answer_status=no_hit 且 request_count=0：上下文无 direct 证据，未调用模型'
        : 'answer_status=no_hit：上下文无 direct 证据',
    )
  }
  if (status === 'error' || jsonStatus === 'failed') {
    return base(
      'structured_error',
      `answer_status=${status}${jsonStatus ? ` / json_status=${jsonStatus}` : ''}：模型输出未通过结构化解析或为空`,
    )
  }
  if (status === 'insufficient_evidence') {
    if (claims === null) {
      return base(
        'model_insufficient',
        'answer_status=insufficient_evidence；claims 未返回，无法进一步细分（模型声明证据不足或校验判定）',
      )
    }
    if (!claims.length) {
      return base('no_valid_claim', 'answer_status=insufficient_evidence 且 claims 为空：无有效 claim')
    }
    const unsupported = claims.filter((item) => item && item.support === 'unsupported').length
    if (unsupported === claims.length) {
      return base(
        'claims_unsupported',
        `answer_status=insufficient_evidence 且 ${claims.length} 条 claims 全部 unsupported`,
      )
    }
    return base(
      'model_insufficient',
      `answer_status=insufficient_evidence（claims ${claims.length} 条，其中 unsupported ${unsupported} 条）：模型声明证据不足或校验判定`,
    )
  }
  if (status === 'partial') {
    const weak = claims ? claims.filter((item) => item && item.support === 'weak').length : 0
    const unsupported = claims
      ? claims.filter((item) => item && item.support === 'unsupported').length
      : 0
    return base(
      'partial',
      `answer_status=partial：部分回答${claims ? `（弱支持 ${weak} 条 / 不支持 ${unsupported} 条）` : ''}`,
    )
  }
  if (status === 'answered') {
    return base('not_refusal', 'answer_status=answered：已回答，非拒答')
  }
  return {
    code: 'unknown',
    label: `未识别的 answer_status：${status}`,
    detail: `后端返回了未识别的 answer_status=${status}`,
    derived: true,
  }
}

export function answerStatusLabel(status) {
  const key = String(status || '')
  if (!key) return '未返回'
  return ANSWER_STATUS_LABELS[key] ? `${ANSWER_STATUS_LABELS[key]}（${key}）` : `未识别的答案状态：${key}`
}

export function claimSupportLabel(support) {
  const key = String(support || '')
  if (!key) return '未返回'
  return CLAIM_SUPPORT_LABELS[key] ? `${CLAIM_SUPPORT_LABELS[key]}（${key}）` : `未识别的支持状态：${key}`
}

export function citationStatusLabel(status) {
  const key = String(status || '')
  if (!key) return '未返回'
  return CITATION_STATUS_LABELS[key]
    ? `${CITATION_STATUS_LABELS[key]}（${key}）`
    : `未识别的引用校验状态：${key}`
}

export function jsonStatusLabel(status) {
  const key = String(status || '')
  if (!key) return '未返回'
  return JSON_STATUS_LABELS[key] ? `${JSON_STATUS_LABELS[key]}（${key}）` : `未识别的 JSON 状态：${key}`
}

export function stageLabel(name) {
  const key = String(name || '')
  return STAGE_LABELS[key] || key || '未命名阶段'
}

function asStringList(value) {
  if (!Array.isArray(value)) return []
  return value.map((item) => String(item ?? '')).filter(Boolean)
}

function uniqueStrings(list) {
  const out = []
  const seen = new Set()
  for (const item of list) {
    if (!item || seen.has(item)) continue
    seen.add(item)
    out.push(item)
  }
  return out
}

function normalizeWs(value) {
  return String(value ?? '')
    .replace(/\s+/g, ' ')
    .trim()
}

/**
 * 与 `api_adapter.compose_hit_context` 同口径的上下文重建（契约 §16.2）：
 * parent 为空 → text；parent 规范化后包含 text → parent；否则 text + "\n" + parent。
 */
export function composeContextText(row) {
  const source = row && typeof row === 'object' ? row : {}
  const base = String(source.text ?? '').trim()
  const parent = String(source.parent_text ?? '').trim()
  if (!parent) return base
  const normBase = normalizeWs(base)
  const normParent = normalizeWs(parent)
  if (normBase && normParent.includes(normBase)) return parent
  if (!base) return parent
  return `${base}\n${parent}`
}

function extraEntriesOf(stage) {
  const entries = []
  if (!stage || typeof stage !== 'object') return entries
  for (const [key, value] of Object.entries(stage)) {
    if (STAGE_BASE_KEYS.has(key)) continue
    if (value === undefined || value === null || value === '') continue
    const label = STAGE_EXTRA_LABELS[key] || key
    const text = Array.isArray(value)
      ? value.map((item) => String(item)).join('、')
      : typeof value === 'boolean'
        ? value
          ? '是'
          : '否'
        : String(value)
    entries.push({ key, label, value: text })
  }
  return entries
}

export function normalizeStages(retrieval) {
  const raw =
    retrieval && Array.isArray(retrieval.stages) ? retrieval.stages : []
  return raw
    .filter((stage) => stage && typeof stage === 'object')
    .map((stage, index) => {
      const name = String(stage.name || `stage_${index + 1}`)
      const nIn = Number(stage.n_in)
      const nOut = Number(stage.n_out)
      const ms = Number(stage.ms)
      return {
        name,
        label: stageLabel(name),
        ok: stage.ok !== false,
        nIn: Number.isFinite(nIn) ? nIn : null,
        nOut: Number.isFinite(nOut) ? nOut : null,
        ms: Number.isFinite(ms) ? ms : null,
        extras: extraEntriesOf(stage),
      }
    })
}

function normalizeScores(row) {
  const scores = row && typeof row.scores === 'object' && row.scores ? row.scores : null
  const ranks = row && typeof row.ranks === 'object' && row.ranks ? row.ranks : null
  const out = {}
  if (scores) {
    for (const [key, value] of Object.entries(scores)) {
      if (typeof value === 'number' && Number.isFinite(value)) out[key] = value
    }
  }
  const outRanks = {}
  if (ranks) {
    for (const [key, value] of Object.entries(ranks)) {
      if (typeof value === 'number' && Number.isFinite(value)) outRanks[key] = value
    }
  }
  return { scores: out, ranks: outRanks }
}

export function normalizeCandidate(row, index = 0) {
  const item = row && typeof row === 'object' ? row : {}
  const sourceId = String(
    item.legacy_block_id || item.block_id || item.chunk_key || '',
  )
  const chunkKey = String(item.chunk_key || '')
  const text = typeof item.text === 'string' ? item.text : ''
  const markdown = typeof item.markdown === 'string' ? item.markdown : ''
  const parentText = typeof item.parent_text === 'string' ? item.parent_text : ''
  const contextText = composeContextText(item)
  const pageValue = Number(item.page)
  const { scores, ranks } = normalizeScores(item)
  const flags = asStringList(item.flags)
  const protectedKinds = asStringList(item.protected_kinds)
  const headingPath = asStringList(item.heading_path)
  return {
    rank: index + 1,
    sourceId,
    chunkKey,
    chunkType: String(item.chunk_type || ''),
    page: Number.isFinite(pageValue) && pageValue > 0 ? pageValue : null,
    tableNumber: item.table_number ? String(item.table_number) : '',
    headingPath,
    flags,
    protectedKinds,
    evidenceStatus: String(item.evidence_status || ''),
    evidenceStatusLabel: evidenceStatusLabel(item.evidence_status),
    sourceChannel: String(item.source_channel || item.source || ''),
    revision:
      item.revision === null || item.revision === undefined || item.revision === ''
        ? null
        : Number.isFinite(Number(item.revision))
          ? Number(item.revision)
          : null,
    generation: item.generation ? String(item.generation) : '',
    chunkerVersion: item.chunker_version ? String(item.chunker_version) : '',
    logicalKey: item.logical_key ? String(item.logical_key) : '',
    nodeId: item.node_id ? String(item.node_id) : '',
    parentText,
    parentTruncated: typeof item.parent_truncated === 'boolean' ? item.parent_truncated : null,
    parentPage:
      item.parent_page === null || item.parent_page === undefined
        ? null
        : Number.isFinite(Number(item.parent_page))
          ? Number(item.parent_page)
          : null,
    text,
    markdown,
    contextText,
    hasContext: Boolean(contextText),
    hasText: Boolean(text),
    scores,
    ranks,
    sourceLocator:
      item.source_locator && typeof item.source_locator === 'object'
        ? item.source_locator
        : null,
  }
}

function normalizeClaims(raw) {
  if (!Array.isArray(raw)) return null
  return raw
    .filter((item) => item && typeof item === 'object')
    .map((item) => {
      const support = String(item.support || '')
      const evidenceLevel = String(item.evidence_level || item.evidenceLevel || '')
      return {
        claimId: String(item.claim_id || item.claimId || ''),
        text: typeof item.text === 'string' ? item.text : '',
        sourceBlockIds: asStringList(item.source_block_ids || item.sourceBlockIds),
        support,
        supportLabel: claimSupportLabel(support),
        evidenceLevel,
        evidenceLevelLabel: evidenceLevel ? evidenceLevelLabel(evidenceLevel) : '未返回',
        reason: typeof item.reason === 'string' ? item.reason : '',
        termCoverage:
          item.term_coverage !== null &&
          item.term_coverage !== undefined &&
          Number.isFinite(Number(item.term_coverage))
            ? Number(item.term_coverage)
            : null,
        hasSupport: Boolean(support),
      }
    })
}

function normalizeDroppedDetails(raw) {
  if (!Array.isArray(raw)) return []
  return raw
    .filter((item) => item && typeof item === 'object')
    .map((item) => ({
      sourceId: String(item.source_id || item.sourceId || ''),
      reason: String(item.reason || ''),
      from: String(item.from || ''),
    }))
    .filter((item) => item.sourceId)
}

function normalizeCitationCheck(raw) {
  if (!raw || typeof raw !== 'object') return null
  const status = String(raw.status || '')
  const tableVerification =
    raw.table_verification && typeof raw.table_verification === 'object'
      ? raw.table_verification
      : null
  let tableText = '未返回'
  if (tableVerification) {
    const tableStatus = String(tableVerification.status || '')
    if (tableStatus) {
      const normalized = normalizeVerification({ verification: tableVerification })
      tableText = normalized
        ? `${normalized.label}（${tableStatus}）`
        : `未识别的表号校验状态：${tableStatus}`
    } else {
      tableText = JSON.stringify(tableVerification)
    }
  }
  return {
    status,
    statusLabel: citationStatusLabel(status),
    claims: normalizeClaims(raw.claims),
    tableVerification,
    tableVerificationText: tableText,
    droppedSourceIds: asStringList(raw.dropped_source_ids || raw.droppedSourceIds),
    dropped: normalizeDroppedDetails(raw.dropped),
  }
}

function normalizeContextRoles(raw) {
  if (!Array.isArray(raw)) return null
  return raw
    .filter((item) => item && typeof item === 'object')
    .map((item) => {
      const role = String(item.role || '')
      return {
        sourceId: String(item.source_id || item.sourceId || ''),
        role,
        roleLabel: CONTEXT_ROLE_LABELS[role] || role || '未标注角色',
        relation: item.relation ? String(item.relation) : '',
        chars: Number.isFinite(Number(item.chars)) ? Number(item.chars) : null,
        truncated: Boolean(item.truncated),
        reasons: asStringList(item.reasons),
      }
    })
}

function normalizeRoleSummary(rawSummary, roleItems) {
  const source = rawSummary && typeof rawSummary === 'object' ? rawSummary : null
  const counts = {}
  for (const role of CONTEXT_ROLE_ORDER) {
    const value = source ? Number(source[role]) : NaN
    if (source && Number.isFinite(value)) {
      counts[role] = value
    } else {
      counts[role] = roleItems.filter((item) => item.role === role).length
    }
  }
  return counts
}

function normalizeUnresolved(raw) {
  if (!Array.isArray(raw)) return null
  return raw
    .filter((item) => item && typeof item === 'object')
    .map((item) => {
      const kind = String(item.kind || 'other')
      const reason = String(item.reason || '')
      return {
        kind,
        kindLabel: UNRESOLVED_KIND_LABELS[kind] || kind || '其他',
        value: typeof item.value === 'string' ? item.value : String(item.value ?? ''),
        reason,
        reasonLabel: UNRESOLVED_REASON_LABELS[reason] || reason || '未标注原因',
      }
    })
}

function normalizeRecallSide(raw) {
  const side = raw && typeof raw === 'object' ? raw : {}
  const hits = Number(side.hits)
  const contextChars = Number(side.context_chars ?? side.contextChars)
  return {
    hits: Number.isFinite(hits) ? hits : null,
    sourceIds: asStringList(side.source_ids || side.sourceIds),
    addedSourceIds: asStringList(side.added_source_ids || side.addedSourceIds),
    contextChars: Number.isFinite(contextChars) ? contextChars : null,
  }
}

function normalizeSupplementaryRecall(raw) {
  if (!raw || typeof raw !== 'object') return null
  const outcome = String(raw.outcome || '')
  const trigger = raw.trigger ? String(raw.trigger) : ''
  const reason = raw.reason ? String(raw.reason) : ''
  return {
    attempted: Boolean(raw.attempted),
    trigger,
    triggerLabel: trigger
      ? SUPPLEMENTARY_TRIGGER_LABELS[trigger] || trigger
      : '无触发',
    before: normalizeRecallSide(raw.before),
    after: normalizeRecallSide(raw.after),
    outcome,
    outcomeLabel: SUPPLEMENTARY_OUTCOME_LABELS[outcome] || outcome || '未返回',
    reason,
    reasonLabel: reason ? SUPPLEMENTARY_REASON_LABELS[reason] || reason : '',
  }
}

function normalizeReturnedContext(rawContext) {
  if (!rawContext || typeof rawContext !== 'object') return null
  const items = Array.isArray(rawContext.items) ? rawContext.items : []
  const normalized = items
    .filter((item) => item && typeof item === 'object')
    .map((item, index) => {
      const text = String(item.text ?? '')
      return {
        rank: index + 1,
        sourceId: String(item.source_id || item.sourceId || item.block_id || ''),
        text,
        chars: text.length,
        truncated: Boolean(item.truncated),
      }
    })
  return {
    items: normalized,
    totalChars: Number.isFinite(Number(rawContext.total_chars))
      ? Number(rawContext.total_chars)
      : normalized.reduce((sum, item) => sum + item.chars, 0),
    raw: rawContext,
  }
}

/**
 * 把一轮问答（`useAgent` 的 turn 或 `/ask` 响应）归一成诊断视图。
 * 缺失字段全部保持 `null`/空数组/空串，由组件显示"未返回"。
 */
export function normalizeDiagnostics(turn) {
  const t = turn && typeof turn === 'object' ? turn : {}
  const retrieval =
    t.retrieval && typeof t.retrieval === 'object' ? t.retrieval : null
  const stages = normalizeStages(retrieval)
  const chunks = Array.isArray(t.chunks) ? t.chunks : []
  const evidence = Array.isArray(t.evidence) ? t.evidence : []
  const rawCandidates = chunks.length ? chunks : evidence
  const candidateSource = chunks.length
    ? 'chunks'
    : evidence.length
      ? 'evidence'
      : 'none'
  const candidates = rawCandidates
    .filter((item) => item && typeof item === 'object')
    .map((item, index) => normalizeCandidate(item, index))

  const rerankStage = stages.find((stage) => stage.name === 'rerank') || null
  const hasRerankScores = candidates.some(
    (item) => item.scores && typeof item.scores.rerank === 'number',
  )
  const hasCandidateRanks = candidates.some(
    (item) => item.ranks && Object.keys(item.ranks).length > 0,
  )

  const rawContext =
    t.context && typeof t.context === 'object'
      ? t.context
      : retrieval && retrieval.context && typeof retrieval.context === 'object'
        ? retrieval.context
        : null
  const returnedContext = normalizeReturnedContext(rawContext)
  const reconstructedItems = candidates
    .filter((item) => item.contextText)
    .map((item) => ({
      rank: item.rank,
      sourceId: item.sourceId,
      text: item.contextText,
      chars: item.contextText.length,
      truncated: item.parentTruncated === true,
    }))
  const contextItems = returnedContext
    ? returnedContext.items
    : reconstructedItems
  const contextTotalChars = returnedContext
    ? returnedContext.totalChars
    : reconstructedItems.reduce((sum, item) => sum + item.chars, 0)
  const contextSource = returnedContext
    ? 'returned'
    : reconstructedItems.length
      ? 'reconstructed'
      : 'none'

  const verification = normalizeVerification(t)
  const rawVerification =
    t.verification && typeof t.verification === 'object' ? t.verification : null
  const rawVerificationStatus = rawVerification
    ? String(rawVerification.status || '')
    : ''
  const answerStatusRaw =
    typeof t.answerStatus === 'string'
      ? t.answerStatus
      : typeof t.answer_status === 'string'
        ? t.answer_status
        : ''
  const answerStatusText = answerStatusLabel(answerStatusRaw)
  const claims = normalizeClaims(t.claims)
  const rawCitationCheck =
    t.citationCheck && typeof t.citationCheck === 'object'
      ? t.citationCheck
      : t.citation_check && typeof t.citation_check === 'object'
        ? t.citation_check
        : null
  const citationCheck = normalizeCitationCheck(rawCitationCheck)
  const citationDropped = citationCheck ? citationCheck.droppedSourceIds : []
  const rawJsonStatus =
    t.jsonStatus !== undefined && t.jsonStatus !== null
      ? t.jsonStatus
      : t.json_status
  const jsonStatus = rawJsonStatus !== undefined ? rawJsonStatus : null
  const jsonStatusString = typeof jsonStatus === 'string' ? jsonStatus : ''
  const rawRequestCount =
    t.requestCount !== undefined ? t.requestCount : t.request_count
  const requestCount =
    typeof rawRequestCount === 'number' && Number.isFinite(rawRequestCount)
      ? rawRequestCount
      : null
  const rawQaTraceId = t.qaTraceId !== undefined ? t.qaTraceId : t.qa_trace_id
  const qaTraceId =
    typeof rawQaTraceId === 'string' && rawQaTraceId.trim()
      ? rawQaTraceId.trim()
      : ''

  const verifiedSources = uniqueStrings([
    ...asStringList(t.sources),
    ...asStringList(t.source_block_ids),
  ])
  const droppedSources = uniqueStrings([
    ...asStringList(t.dropped),
    ...asStringList(t.dropped_sources),
    ...citationDropped,
  ])
  const candidateSourceIds = uniqueStrings(
    candidates.map((item) => item.sourceId),
  )

  const errors = []
  const seenErrors = new Set()
  const addError = (source, label, message) => {
    const text = String(message || '').trim()
    if (!text) return
    const key = `${source}|${label}|${text}`
    if (seenErrors.has(key)) return
    seenErrors.add(key)
    errors.push({ source, label, message: text })
  }
  if (typeof t.error === 'string' && t.error.trim()) {
    addError('turn', '请求 / 模型错误', t.error)
  }
  if (retrieval && typeof retrieval.error === 'string' && retrieval.error.trim()) {
    addError('retrieval', '检索错误', retrieval.error)
  }
  if (retrieval && retrieval.fallback_reason) {
    const reason = String(retrieval.fallback_reason)
    const used = String(retrieval.used || '')
    addError(
      'retrieval',
      '检索降级原因',
      `${fallbackDetail(reason, used)}（${reason}）`,
    )
  }
  for (const stage of stages) {
    if (stage.ok) continue
    const detail = stage.extras.length
      ? stage.extras.map((item) => `${item.label}=${item.value}`).join('；')
      : 'ok=false'
    addError('stage', `阶段失败：${stage.label}`, detail)
  }
  if (verification && verification.status === 'table_mismatch') {
    addError('verification', '引用校验未通过', verification.hint)
  }
  if (answerStatusRaw === 'error') {
    addError(
      'answer',
      '答案结构化错误',
      'answer_status=error（JSON 解析/修复失败或结构化错误）',
    )
  }
  if (jsonStatusString === 'failed') {
    addError('json', 'JSON 解析/修复失败', 'json_status=failed')
  }
  if (Array.isArray(t.steps)) {
    for (const step of t.steps) {
      if (!step || step.kind !== 'tool_result' || step.ok !== false) continue
      addError(
        'tool',
        `工具失败：${String(step.name || '未知工具')}`,
        step.excerpt || '工具返回失败',
      )
    }
  }

  const embeddingCache =
    retrieval &&
    retrieval.embedding_cache &&
    typeof retrieval.embedding_cache === 'object'
      ? retrieval.embedding_cache
      : null
  const embeddingEntries = embeddingCache
    ? Object.entries(embeddingCache).filter(
        ([, value]) => value !== null && value !== undefined && value !== '',
      )
    : []

  const used = retrieval ? String(retrieval.used || '') : ''
  const requested = retrieval ? String(retrieval.requested || '') : ''
  const fallbackReason = retrieval ? String(retrieval.fallback_reason || '') : ''
  const retrievalError = retrieval ? String(retrieval.error || '') : ''
  const contextExpanded =
    retrieval &&
    retrieval.context_expanded !== null &&
    retrieval.context_expanded !== undefined &&
    Number.isFinite(Number(retrieval.context_expanded))
      ? Number(retrieval.context_expanded)
      : null

  // W4.7 冻结字段（snake_case 来自 /ask 与 Agent 投影；camelCase 来自 useAgent turn）
  const rawRefusalReason =
    typeof t.refusalReason === 'string' && t.refusalReason
      ? t.refusalReason
      : typeof t.refusal_reason === 'string' && t.refusal_reason
        ? t.refusal_reason
        : ''
  const claimsAvailableRaw =
    typeof t.claimsAvailable === 'boolean'
      ? t.claimsAvailable
      : typeof t.claims_available === 'boolean'
        ? t.claims_available
        : null
  const claimsAgentUnavailable = claimsAvailableRaw === false
  const refusal = rawRefusalReason
    ? {
        code: rawRefusalReason,
        label: refusalReasonLabel(rawRefusalReason),
        detail: `后端 refusal_reason=${rawRefusalReason}（权威枚举）`,
        derived: false,
        source: 'backend',
      }
    : deriveRefusalReason({
        answerStatus: answerStatusRaw,
        claims,
        citationCheck,
        jsonStatus: jsonStatusString,
        requestCount,
        retrieval,
      })

  const rawEvidenceLevel =
    t.evidenceLevel !== undefined ? t.evidenceLevel : t.evidence_level
  const rawInferenceOnly =
    t.inferenceOnly !== undefined ? t.inferenceOnly : t.inference_only
  const inferenceOnly = rawInferenceOnly === true
  let evidenceLevelView
  if (typeof rawEvidenceLevel === 'string' && rawEvidenceLevel) {
    evidenceLevelView = {
      present: true,
      level: rawEvidenceLevel,
      label: evidenceLevelLabel(rawEvidenceLevel),
      text: evidenceLevelLabel(rawEvidenceLevel),
      agentUnavailable: false,
      note: inferenceOnly
        ? '仅弱支持（inference_only=true）：答案属推断，需对照原文'
        : '证据强度来自后端 evidence_level（strong/weak/none）；逐条 claim 见 claims[].evidence_level',
    }
  } else if (claimsAgentUnavailable) {
    evidenceLevelView = {
      present: false,
      level: null,
      label: '未返回',
      text: 'Agent 链路不产出证据强度（仅 /ask 提供）',
      agentUnavailable: true,
      note: 'Agent 链路是工具调用式问答，不做 claim 级证据分级（evidence_level=null 属如实语义）',
    }
  } else {
    evidenceLevelView = {
      present: false,
      level: null,
      label: '未返回',
      text: rawEvidenceLevel === null ? '未返回（null）' : '未返回',
      agentUnavailable: false,
      note: '响应未返回 evidence_level（旧响应）；不伪造证据强度',
    }
  }

  const rawContextRoles =
    t.contextRoles !== undefined ? t.contextRoles : t.context_roles
  const contextRoleItems = normalizeContextRoles(rawContextRoles)
  const rawRoleSummary =
    t.contextRoleSummary !== undefined
      ? t.contextRoleSummary
      : t.context_role_summary
  const roleSummaryCounts = normalizeRoleSummary(rawRoleSummary, contextRoleItems || [])
  const contextRoleSummaryEntries = CONTEXT_ROLE_ORDER.map((role) => ({
    role,
    label: CONTEXT_ROLE_LABELS[role] || role,
    count: roleSummaryCounts[role],
  }))
  const contextRoleSummaryText = contextRoleSummaryEntries
    .map((entry) => `${entry.label} ${entry.count}`)
    .join(' · ')
  const contextRolesView = contextRoleItems
    ? {
        present: true,
        agentUnavailable: false,
        items: contextRoleItems,
        summary: roleSummaryCounts,
        summaryEntries: contextRoleSummaryEntries,
        summaryText: contextRoleSummaryText,
        text: contextRoleItems.length
          ? `${contextRoleItems.length} 块：${contextRoleSummaryText}`
          : `无上下文角色块（${contextRoleSummaryText}）`,
      }
    : claimsAgentUnavailable
      ? {
          present: false,
          agentUnavailable: true,
          items: [],
          summary: null,
          summaryEntries: [],
          summaryText: '',
          text: 'Agent 链路不产出上下文角色（仅 /ask 提供）',
        }
      : {
          present: false,
          agentUnavailable: false,
          items: [],
          summary: null,
          summaryEntries: [],
          summaryText: '',
          text: '未返回',
        }

  const evidenceStatusCounts = new Map()
  let evidenceStatusMissing = 0
  for (const cand of candidates) {
    if (!cand.evidenceStatus) {
      evidenceStatusMissing += 1
      continue
    }
    evidenceStatusCounts.set(
      cand.evidenceStatus,
      (evidenceStatusCounts.get(cand.evidenceStatus) || 0) + 1,
    )
  }
  const evidenceStatusEntries = [...evidenceStatusCounts.entries()].map(([status, count]) => ({
    status,
    label: evidenceStatusLabel(status) || `未识别的证据状态：${status}`,
    count,
  }))

  const claimItems = claims || []
  const rawValidClaimIds =
    t.validClaimIds !== undefined ? t.validClaimIds : t.valid_claim_ids
  const validClaimIdList = Array.isArray(rawValidClaimIds)
    ? uniqueStrings(asStringList(rawValidClaimIds))
    : null
  const validClaimIdSet = new Set(validClaimIdList || [])
  const validClaimItems =
    validClaimIdList !== null
      ? claimItems.filter((item) => validClaimIdSet.has(item.claimId))
      : []
  const validClaimSourceIds = uniqueStrings(
    validClaimItems.flatMap((item) => item.sourceBlockIds),
  )
  const validClaimSourcesKnown = candidateSourceIds.length
    ? validClaimSourceIds.filter((id) => candidateSourceIds.includes(id))
    : []
  const validClaimSourcesUnknown = candidateSourceIds.length
    ? validClaimSourceIds.filter((id) => !candidateSourceIds.includes(id))
    : []
  let validClaimsSummaryText
  let validClaimsEmptyText
  let validClaimsPresent = false
  let validClaimsAgentUnavailable = false
  if (claimsAgentUnavailable) {
    validClaimsAgentUnavailable = true
    validClaimsSummaryText = 'Agent 链路不产出有效 claims（仅 /ask 提供）'
    validClaimsEmptyText = 'Agent 链路不产出结构化 claims（claims_available=false，仅 /ask 提供）'
  } else if (claims === null) {
    validClaimsSummaryText = '未返回 claims[]'
    validClaimsEmptyText = '未返回 claims[]'
  } else if (validClaimIdList === null) {
    validClaimsSummaryText = '未返回 valid_claim_ids（旧响应不推断）'
    validClaimsEmptyText = '未返回 valid_claim_ids（旧响应不推断有效 claims）'
  } else {
    validClaimsPresent = true
    validClaimsSummaryText = `有效 ${validClaimItems.length} 条（valid_claim_ids=${validClaimIdList.length}）· claims 共 ${claimItems.length} 条`
    validClaimsEmptyText = '有效 claims 为 0（valid_claim_ids 为空）'
  }

  const unresolvedItems = normalizeUnresolved(t.unresolved)
  const unresolvedView = unresolvedItems
    ? {
        present: true,
        items: unresolvedItems,
        text: unresolvedItems.length ? `${unresolvedItems.length} 项未解决` : '无未解决项',
      }
    : {
        present: false,
        items: [],
        text: '未返回（旧响应未返回 unresolved）',
      }

  const rawSupplementaryRecall =
    t.supplementaryRecall !== undefined
      ? t.supplementaryRecall
      : t.supplementary_recall
  const supplementaryRecall = normalizeSupplementaryRecall(rawSupplementaryRecall)
  let supplementaryRecallView
  if (supplementaryRecall) {
    const agentSkipped =
      supplementaryRecall.outcome === 'skipped' &&
      supplementaryRecall.reason === 'not_supported_in_agent_chain'
    let summaryText
    if (agentSkipped) {
      summaryText = 'Agent 链路不执行作答前补召回（skipped：not_supported_in_agent_chain）'
    } else if (supplementaryRecall.outcome === 'skipped') {
      summaryText = `未执行（skipped${supplementaryRecall.reason ? `：${supplementaryRecall.reason}` : ''}）`
    } else {
      summaryText = `${supplementaryRecall.attempted ? '已尝试' : '未尝试'} · 触发：${supplementaryRecall.triggerLabel} · 结果：${supplementaryRecall.outcomeLabel}（${supplementaryRecall.outcome || '未返回'}）`
    }
    supplementaryRecallView = {
      present: true,
      agentUnavailable: agentSkipped,
      ...supplementaryRecall,
      summaryText,
    }
  } else {
    supplementaryRecallView = {
      present: false,
      agentUnavailable: false,
      summaryText: '未返回',
    }
  }

  const rawSupportingExcerpt =
    typeof t.supportingExcerpt === 'string'
      ? t.supportingExcerpt
      : typeof t.supporting_excerpt === 'string'
        ? t.supporting_excerpt
        : ''
  const rawUnresolvedParts = Array.isArray(t.unresolvedParts)
    ? t.unresolvedParts
    : Array.isArray(t.unresolved_parts)
      ? t.unresolved_parts
      : []
  const rawQuestionParts = Array.isArray(t.questionParts)
    ? t.questionParts
    : Array.isArray(t.question_parts)
      ? t.question_parts
      : []

  const hasAny = Boolean(
    retrieval ||
      chunks.length ||
      evidence.length ||
      verifiedSources.length ||
      droppedSources.length ||
      errors.length ||
      verification ||
      rawVerification ||
      answerStatusRaw ||
      claims !== null ||
      citationCheck ||
      jsonStatus ||
      requestCount !== null ||
      qaTraceId ||
      rawRefusalReason ||
      claimsAvailableRaw !== null ||
      rawEvidenceLevel !== undefined ||
      rawContextRoles !== undefined ||
      rawValidClaimIds !== undefined ||
      unresolvedItems !== null ||
      supplementaryRecall !== null ||
      (Array.isArray(t.steps) && t.steps.length),
  )

  const jsonStatusText = jsonStatusString
    ? jsonStatusLabel(jsonStatusString)
    : jsonStatus && typeof jsonStatus === 'object'
      ? JSON.stringify(jsonStatus)
      : '未返回'
  const verificationText = verification
    ? `${verification.label}（${verification.status}）`
    : rawVerificationStatus
      ? `未识别的校验状态：${rawVerificationStatus}`
      : '未返回'
  const citationCheckText = citationCheck
    ? citationCheck.statusLabel
    : '未返回'
  const citationTableText = citationCheck
    ? citationCheck.tableVerificationText
    : '未返回'
  const requestCountText =
    requestCount === null
      ? '未返回'
      : requestCount === 0
        ? '0（未调用模型）'
        : `${requestCount} 次`
  const qaTraceIdText = qaTraceId || '未返回'

  return {
    query: String(t.question || ''),
    hasAny,
    retrieval: {
      present: Boolean(retrieval),
      requested,
      used,
      usedLabel: retrievalUsedLabel(used),
      degraded: Boolean(retrieval && retrieval.degraded),
      fallbackReason,
      error: retrievalError,
      generation: retrieval && retrieval.generation ? String(retrieval.generation) : '',
      chunkerVersion:
        retrieval && retrieval.chunker_version
          ? String(retrieval.chunker_version)
          : '',
      contextExpanded,
      embeddingEntries: embeddingEntries.map(([key, value]) => ({
        key,
        value: typeof value === 'boolean' ? (value ? '是' : '否') : String(value),
      })),
    },
    stages,
    rerank: {
      stage: rerankStage,
      available: Boolean(rerankStage),
      ok: rerankStage ? rerankStage.ok : null,
      nIn: rerankStage ? rerankStage.nIn : null,
      nOut: rerankStage ? rerankStage.nOut : null,
      ms: rerankStage ? rerankStage.ms : null,
      hasCandidateScores: hasRerankScores,
      hasCandidateRanks,
      note: rerankStage
        ? hasRerankScores
          ? '候选逐条重排分数来自响应 scores.rerank'
          : '响应未暴露逐候选重排分数/名次（仅阶段计数；如需逐条请等 A 批准 proposal）'
        : '响应未返回 rerank 阶段（可能是 FTS / 降级路径）',
    },
    candidateSource,
    candidates,
    context: {
      source: contextSource,
      items: contextItems,
      totalChars: contextTotalChars,
      contextExpanded,
      note:
        contextSource === 'returned'
          ? '最终上下文来自响应返回的 context 字段'
          : contextSource === 'reconstructed'
            ? '按 chunks[]/evidence[] 的 text/parent_text 重建预览（契约 §16.2 同口径）；不等于模型实际收到的完整 prompt'
            : '响应未返回 chunks[]/evidence[] 文本，无法展示最终上下文',
    },
    sourceIds: {
      verified: verifiedSources,
      dropped: droppedSources,
      citationDropped,
      candidateSourceIds,
      candidateSource,
    },
    answerStatus: {
      raw: answerStatusRaw,
      label: answerStatusText,
      text: answerStatusText,
    },
    claims: {
      present: claims !== null,
      available: claimsAvailableRaw !== false,
      agentUnavailable: claimsAgentUnavailable,
      items: claims || [],
      counts: {
        supported: (claims || []).filter((c) => c.support === 'supported').length,
        weak: (claims || []).filter((c) => c.support === 'weak').length,
        unsupported: (claims || []).filter((c) => c.support === 'unsupported').length,
      },
    },
    citationCheck: {
      present: Boolean(citationCheck),
      status: citationCheck ? citationCheck.status : '',
      statusLabel: citationCheckText,
      tableVerificationText: citationTableText,
      droppedSourceIds: citationDropped,
      dropped: citationCheck ? citationCheck.dropped : [],
      claims: citationCheck ? citationCheck.claims : null,
      raw: rawCitationCheck,
    },
    json: {
      verification,
      rawVerificationStatus,
      verificationText,
      answerStatus: answerStatusRaw,
      answerStatusLabel: answerStatusText,
      answerStatusText,
      claims,
      citationCheck,
      citationCheckText,
      citationTableText,
      jsonStatus,
      jsonStatusText,
      requestCount,
      requestCountText,
      qaTraceId,
      qaTraceIdText,
      note:
        '旧 verification 形状不变；新增 answer_status / claims / citation_check / json_status / request_count / qa_trace_id 缺失时显示"未返回"；qa_trace 全文不在产品界面展示',
    },
    errors,
    w47: {
      refusal,
      evidenceLevel: evidenceLevelView,
      inferenceOnly,
      contextRoles: contextRolesView,
      evidenceStatus: {
        entries: evidenceStatusEntries,
        missingCount: evidenceStatusMissing,
        present: evidenceStatusEntries.length > 0,
        summaryText: evidenceStatusEntries.length
          ? evidenceStatusEntries.map((entry) => `${entry.label} × ${entry.count}`).join('；')
          : '未返回',
        note: '现有 evidence_status 分布（文字核验/视觉/OCR 等）；W4.7 证据强度看 evidence_level，上下文角色看 context_roles',
      },
      validClaims: {
        present: validClaimsPresent,
        agentUnavailable: validClaimsAgentUnavailable,
        missing: !validClaimsPresent && !validClaimsAgentUnavailable,
        items: validClaimItems,
        counts: { valid: validClaimItems.length },
        summaryText: validClaimsSummaryText,
        emptyText: validClaimsEmptyText,
        sourceIds: validClaimSourceIds,
        knownSourceIds: validClaimSourcesKnown,
        unknownSourceIds: validClaimSourcesUnknown,
      },
      unresolved: unresolvedView,
      supplementaryRecall: supplementaryRecallView,
      note: 'W4.7 冻结字段：refusal_reason（权威）优先，缺失才前端推导并标 derived；evidence_level 为证据强度，context_roles 为上下文角色；有效 claims 读 valid_claim_ids；supplementary_recall 为作答前补召回；Agent 链路 claims_available=false / evidence_level=null / context_roles=null / skipped 属如实语义。',
    },
    raw: {
      retrieval,
      chunks,
      evidence,
      verification: rawVerification,
      sources: verifiedSources,
      dropped: droppedSources,
      answer_status: answerStatusRaw,
      refusal_reason: rawRefusalReason || null,
      claims,
      claims_available: claimsAvailableRaw,
      valid_claim_ids: validClaimIdList,
      evidence_level: rawEvidenceLevel === undefined ? null : rawEvidenceLevel,
      inference_only: rawInferenceOnly === undefined ? null : Boolean(rawInferenceOnly),
      supporting_excerpt: rawSupportingExcerpt,
      unresolved_parts: rawUnresolvedParts,
      question_parts: rawQuestionParts,
      unresolved: unresolvedItems,
      context_roles: contextRoleItems,
      context_role_summary: rawRoleSummary ?? null,
      supplementary_recall: supplementaryRecall,
      citation_check: rawCitationCheck,
      json_status: jsonStatus,
      request_count: requestCount,
      qa_trace_id: qaTraceId || null,
      error: typeof t.error === 'string' ? t.error : '',
    },
  }
}

export function prettyDiagnosticsJson(view) {
  try {
    return JSON.stringify(view && view.raw ? view.raw : {}, null, 2)
  } catch {
    return ''
  }
}
