/**
 * W4.7 冻结字段诊断展示（按 A 裁决 W4_7_D_adjudication.md）：
 * - P1 refusal_reason 优先，缺失才前端推导并标 derived；
 * - P2 evidence_level（strong/weak/none）+ claims[].evidence_level + context_roles/context_role_summary；
 * - P3 valid_claim_ids + citation_check.dropped {source_id,reason,from}；
 * - P4 unresolved [{kind,value,reason}]；空=无未解决项，缺失=未返回；
 * - P5 supplementary_recall（作答前补召回），Agent skipped 如实展示；
 * - Agent 链路 claims_available=false / evidence_level=null / context_roles=null 如实语义，不显示 0 条。
 */

import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../src/auth', () => ({
  authFetch: vi.fn(async () => ({
    ok: false,
    status: 404,
    json: async () => ({}),
  })),
}))

import { authFetch } from '../src/auth'
import AgentChat from '../src/components/AgentChat.vue'
import AskDiagnostics from '../src/components/AskDiagnostics.vue'
import {
  deriveRefusalReason,
  normalizeDiagnostics,
  refusalReasonLabel,
} from '../src/askDiagnostics'
import { normalizeAskResponse } from '../src/stage1Status'
import { agentMessages, newThread, sendAgent, threadOf } from '../src/stores/useAgent'

const ASK_TURN = {
  role: 'assistant',
  done: true,
  question: '表 A.1 的数值和结论是什么？',
  answerStatus: 'partial',
  refusalReason: 'none',
  claims: [
    {
      claim_id: 'c1',
      text: '数值为 0.805。',
      source_block_ids: ['p0_b1'],
      support: 'supported',
      evidence_level: 'strong',
      reason: 'number_and_terms_matched',
    },
    {
      claim_id: 'c2',
      text: '作者认为该结果稳健。',
      source_block_ids: ['p0_b2', 'p9_b9'],
      support: 'weak',
      evidence_level: 'weak',
      reason: 'term_overlap_only',
    },
    {
      claim_id: 'c3',
      text: '另一处无来源断言。',
      source_block_ids: [],
      support: 'unsupported',
      evidence_level: 'none',
      reason: 'no_valid_source',
    },
  ],
  claimsAvailable: true,
  validClaimIds: ['c1', 'c2'],
  evidenceLevel: 'weak',
  inferenceOnly: true,
  citationCheck: {
    status: 'partial',
    claims: [],
    table_verification: null,
    dropped_source_ids: ['p9_b9'],
    dropped: [{ source_id: 'p9_b9', reason: 'not_in_context', from: 'claim:c2' }],
  },
  jsonStatus: 'ok',
  requestCount: 1,
  qaTraceId: 'trace-w47-ask',
  contextRoles: [
    {
      source_id: 'p0_b1',
      role: 'direct',
      relation: null,
      chars: 120,
      truncated: false,
      reasons: [],
    },
    {
      source_id: 'p1_b2',
      role: 'relation',
      relation: 'table_caption',
      chars: 40,
      truncated: false,
      reasons: ['table_caption'],
    },
  ],
  contextRoleSummary: { focus: 0, direct: 1, relation: 1, parent: 0, neighbor: 0 },
  unresolved: [
    { kind: 'table', value: 'Table A.1', reason: 'ref_not_in_context' },
    { kind: 'subquestion', value: '未答出样本量', reason: 'model_unresolved' },
  ],
  supplementaryRecall: {
    attempted: true,
    trigger: 'missing_explicit_refs',
    before: { hits: 8, source_ids: ['p0_b1'], context_chars: 6000 },
    after: {
      hits: 9,
      source_ids: ['p0_b1', 'p1_b2'],
      added_source_ids: ['p1_b2'],
      context_chars: 6800,
    },
    outcome: 'added',
    reason: null,
  },
  chunks: [
    {
      chunk_key: 'k1',
      legacy_block_id: 'p0_b1',
      text: '数值为 0.805。',
      evidence_status: 'verified_text',
    },
    {
      chunk_key: 'k2',
      legacy_block_id: 'p0_b2',
      text: '作者认为该结果稳健。',
      evidence_status: 'ocr_unverified',
    },
  ],
}

const AGENT_TURN = {
  role: 'assistant',
  done: true,
  question: '这个表格里的数值是多少？',
  text: '模型工具调用式回答',
  answerStatus: 'insufficient_evidence',
  refusalReason: 'model_insufficient',
  claims: [],
  claimsAvailable: false,
  validClaimIds: [],
  evidenceLevel: null,
  inferenceOnly: false,
  supportingExcerpt: '',
  unresolvedParts: [],
  questionParts: [],
  unresolved: [],
  contextRoles: null,
  contextRoleSummary: null,
  supplementaryRecall: {
    attempted: false,
    trigger: null,
    before: { hits: 0, source_ids: [], context_chars: 0 },
    after: { hits: 0, source_ids: [], added_source_ids: [], context_chars: 0 },
    outcome: 'skipped',
    reason: 'not_supported_in_agent_chain',
  },
  citationCheck: {
    status: 'no_claim',
    claims: [],
    table_verification: null,
    dropped_source_ids: ['p9_b9'],
    dropped: [{ source_id: 'p9_b9', reason: 'not_in_context', from: 'top' }],
  },
  jsonStatus: 'ok',
  requestCount: 2,
  qaTraceId: null,
}

beforeEach(() => {
  authFetch.mockReset()
  newThread()
})

describe('P1 refusal_reason（后端权威优先，缺失才推导）', () => {
  it('8 枚举 + none 文案映射', () => {
    expect(refusalReasonLabel('none')).toBe('非拒答（none）')
    expect(refusalReasonLabel('no_hit')).toBe('无命中（no_hit）')
    expect(refusalReasonLabel('model_insufficient')).toBe('模型判证据不足（model_insufficient）')
    expect(refusalReasonLabel('no_valid_claim')).toBe('无有效 claim（no_valid_claim）')
    expect(refusalReasonLabel('claims_unsupported')).toBe('claims 均不支持（claims_unsupported）')
    expect(refusalReasonLabel('recall_exhausted')).toBe('补召回后仍证据不足（recall_exhausted）')
    expect(refusalReasonLabel('structured_error')).toBe('结构化错误（structured_error）')
    expect(refusalReasonLabel('table_mismatch')).toBe('表号引用冲突（table_mismatch）')
    expect(refusalReasonLabel('')).toBe('未返回')
    expect(refusalReasonLabel('bogus')).toContain('未识别')
  })

  it('后端 refusal_reason 存在时直接采用（derived=false），不再推导', () => {
    const view = normalizeDiagnostics({
      question: 'q',
      answerStatus: 'insufficient_evidence',
      claims: [],
      refusalReason: 'recall_exhausted',
    })
    expect(view.w47.refusal.code).toBe('recall_exhausted')
    expect(view.w47.refusal.label).toBe('补召回后仍证据不足（recall_exhausted）')
    expect(view.w47.refusal.derived).toBe(false)
    expect(view.w47.refusal.detail).toContain('后端 refusal_reason=recall_exhausted')
  })

  it('后端字段缺失（旧响应）才用前端推导并标 derived=true', () => {
    const view = normalizeDiagnostics({
      question: 'q',
      answerStatus: 'no_hit',
      requestCount: 0,
      claims: [],
    })
    expect(view.w47.refusal.code).toBe('no_hit')
    expect(view.w47.refusal.derived).toBe(true)
    expect(deriveRefusalReason({ answerStatus: 'error' }).code).toBe('structured_error')
    expect(deriveRefusalReason({ answerStatus: 'answered' }).code).toBe('not_refusal')
    expect(deriveRefusalReason({}).code).toBe('unknown')
  })
})

describe('P2 证据强度与上下文角色', () => {
  it('evidence_level / inference_only / claims[].evidence_level / context_roles', () => {
    const view = normalizeDiagnostics(ASK_TURN)
    expect(view.w47.evidenceLevel.present).toBe(true)
    expect(view.w47.evidenceLevel.level).toBe('weak')
    expect(view.w47.evidenceLevel.text).toBe('弱支持（weak）')
    expect(view.w47.evidenceLevel.note).toContain('inference_only=true')
    expect(view.w47.inferenceOnly).toBe(true)

    expect(view.claims.items[0].evidenceLevel).toBe('strong')
    expect(view.claims.items[0].evidenceLevelLabel).toBe('强支持（strong）')
    expect(view.claims.items[1].evidenceLevelLabel).toBe('弱支持（weak）')
    expect(view.claims.items[2].evidenceLevelLabel).toBe('无有效证据（none）')

    expect(view.w47.contextRoles.present).toBe(true)
    expect(view.w47.contextRoles.summary).toEqual({
      focus: 0,
      direct: 1,
      relation: 1,
      parent: 0,
      neighbor: 0,
    })
    expect(view.w47.contextRoles.summaryEntries).toHaveLength(5)
    expect(view.w47.contextRoles.items[0]).toMatchObject({
      sourceId: 'p0_b1',
      role: 'direct',
      roleLabel: '直接证据',
    })
    expect(view.w47.contextRoles.items[1].relation).toBe('table_caption')
    expect(view.w47.contextRoles.text).toContain('2 块')
  })

  it('Agent 链路 evidence_level=null / context_roles=null 如实显示不产出', () => {
    const view = normalizeDiagnostics(AGENT_TURN)
    expect(view.w47.evidenceLevel.agentUnavailable).toBe(true)
    expect(view.w47.evidenceLevel.text).toBe('Agent 链路不产出证据强度（仅 /ask 提供）')
    expect(view.w47.contextRoles.agentUnavailable).toBe(true)
    expect(view.w47.contextRoles.text).toBe('Agent 链路不产出上下文角色（仅 /ask 提供）')
    expect(view.w47.evidenceStatus.present).toBe(false)
  })

  it('旧响应缺 evidence_level/context_roles 显示未返回', () => {
    const view = normalizeDiagnostics({ question: 'q', sources: ['p0_b1'] })
    expect(view.w47.evidenceLevel.present).toBe(false)
    expect(view.w47.evidenceLevel.text).toBe('未返回')
    expect(view.w47.contextRoles.present).toBe(false)
    expect(view.w47.contextRoles.text).toBe('未返回')
  })
})

describe('P3 有效 claims 与 citation_check.dropped', () => {
  it('按 valid_claim_ids 选有效 claims（含 weak），来源已知/未知区分', () => {
    const view = normalizeDiagnostics(ASK_TURN)
    expect(view.w47.validClaims.present).toBe(true)
    expect(view.w47.validClaims.items.map((c) => c.claimId)).toEqual(['c1', 'c2'])
    expect(view.w47.validClaims.counts.valid).toBe(2)
    expect(view.w47.validClaims.summaryText).toContain('有效 2 条')
    expect(view.w47.validClaims.summaryText).toContain('valid_claim_ids=2')
    expect(view.w47.validClaims.sourceIds).toEqual(['p0_b1', 'p0_b2', 'p9_b9'])
    expect(view.w47.validClaims.knownSourceIds).toEqual(['p0_b1', 'p0_b2'])
    expect(view.w47.validClaims.unknownSourceIds).toEqual(['p9_b9'])
  })

  it('valid_claim_ids 为空数组是 0 条；缺失 valid_claim_ids 不自行按 support 推断', () => {
    const zero = normalizeDiagnostics({ ...ASK_TURN, validClaimIds: [] })
    expect(zero.w47.validClaims.present).toBe(true)
    expect(zero.w47.validClaims.items).toEqual([])
    expect(zero.w47.validClaims.summaryText).toContain('有效 0 条')

    const legacy = normalizeDiagnostics({
      question: 'q',
      claims: ASK_TURN.claims,
      answerStatus: 'partial',
    })
    expect(legacy.w47.validClaims.present).toBe(false)
    expect(legacy.w47.validClaims.summaryText).toBe('未返回 valid_claim_ids（旧响应不推断）')
    expect(legacy.w47.validClaims.items).toEqual([])
  })

  it('Agent claims_available=false 显示不产出，不显示 0 条', () => {
    const view = normalizeDiagnostics(AGENT_TURN)
    expect(view.claims.present).toBe(true)
    expect(view.claims.agentUnavailable).toBe(true)
    expect(view.w47.validClaims.agentUnavailable).toBe(true)
    expect(view.w47.validClaims.present).toBe(false)
    expect(view.w47.validClaims.summaryText).toBe('Agent 链路不产出有效 claims（仅 /ask 提供）')
  })

  it('citation_check.dropped 展示 {source_id,reason,from} 并兼容旧 dropped_source_ids', () => {
    const view = normalizeDiagnostics(ASK_TURN)
    expect(view.citationCheck.droppedSourceIds).toEqual(['p9_b9'])
    expect(view.citationCheck.dropped).toEqual([
      { sourceId: 'p9_b9', reason: 'not_in_context', from: 'claim:c2' },
    ])
    const legacy = normalizeDiagnostics({
      question: 'q',
      citation_check: { status: 'partial', dropped_source_ids: ['p1_b1'] },
    })
    expect(legacy.citationCheck.droppedSourceIds).toEqual(['p1_b1'])
    expect(legacy.citationCheck.dropped).toEqual([])
  })
})

describe('P4 unresolved 与 P5 supplementary_recall', () => {
  it('unresolved 有值按 kind/value/reason 展示；空数组=无未解决项；缺失=未返回', () => {
    const withItems = normalizeDiagnostics(ASK_TURN)
    expect(withItems.w47.unresolved.present).toBe(true)
    expect(withItems.w47.unresolved.text).toBe('2 项未解决')
    expect(withItems.w47.unresolved.items[0]).toMatchObject({
      kind: 'table',
      kindLabel: '表格',
      value: 'Table A.1',
      reason: 'ref_not_in_context',
      reasonLabel: '显式引用未在上下文命中',
    })
    expect(withItems.w47.unresolved.items[1].reasonLabel).toBe('模型标注未解决')

    const empty = normalizeDiagnostics({ ...ASK_TURN, unresolved: [] })
    expect(empty.w47.unresolved.present).toBe(true)
    expect(empty.w47.unresolved.items).toEqual([])
    expect(empty.w47.unresolved.text).toBe('无未解决项')

    const missing = normalizeDiagnostics({ question: 'q', sources: ['p0_b1'] })
    expect(missing.w47.unresolved.present).toBe(false)
    expect(missing.w47.unresolved.text).toContain('未返回')
  })

  it('supplementary_recall 冻结子结构展示（attempted/trigger/before/after/outcome/reason）', () => {
    const view = normalizeDiagnostics(ASK_TURN)
    const supp = view.w47.supplementaryRecall
    expect(supp.present).toBe(true)
    expect(supp.attempted).toBe(true)
    expect(supp.trigger).toBe('missing_explicit_refs')
    expect(supp.triggerLabel).toBe('缺显式表/图/公式引用')
    expect(supp.before).toMatchObject({ hits: 8, sourceIds: ['p0_b1'], contextChars: 6000 })
    expect(supp.after).toMatchObject({
      hits: 9,
      addedSourceIds: ['p1_b2'],
      contextChars: 6800,
    })
    expect(supp.outcome).toBe('added')
    expect(supp.outcomeLabel).toBe('已补充新增命中')
    expect(supp.summaryText).toContain('已尝试')
    expect(supp.summaryText).toContain('缺显式表/图/公式引用')
  })

  it('Agent skipped 与 no_hit skipped 如实展示；缺失=未返回', () => {
    const agent = normalizeDiagnostics(AGENT_TURN)
    expect(agent.w47.supplementaryRecall.present).toBe(true)
    expect(agent.w47.supplementaryRecall.agentUnavailable).toBe(true)
    expect(agent.w47.supplementaryRecall.summaryText).toBe(
      'Agent 链路不执行作答前补召回（skipped：not_supported_in_agent_chain）',
    )
    expect(agent.w47.supplementaryRecall.reasonLabel).toBe('Agent 链路不支持补召回')

    const noHit = normalizeDiagnostics({
      question: 'q',
      answerStatus: 'no_hit',
      refusalReason: 'no_hit',
      supplementaryRecall: {
        attempted: false,
        trigger: null,
        before: { hits: 0, source_ids: [], context_chars: 0 },
        after: { hits: 0, source_ids: [], added_source_ids: [], context_chars: 0 },
        outcome: 'skipped',
        reason: 'no_hit',
      },
    })
    expect(noHit.w47.supplementaryRecall.summaryText).toBe('未执行（skipped：no_hit）')

    const missing = normalizeDiagnostics({ question: 'q', sources: ['p0_b1'] })
    expect(missing.w47.supplementaryRecall.present).toBe(false)
    expect(missing.w47.supplementaryRecall.summaryText).toBe('未返回')
  })
})

describe('AskDiagnostics 组件 W4.7 区块', () => {
  it('默认折叠；展开后展示 /ask 冻结字段与 dropped 明细', async () => {
    const wrapper = mount(AskDiagnostics, { props: { turn: ASK_TURN } })
    const details = wrapper.find('[data-role="ask-diagnostics"]')
    expect(details.attributes('open')).toBeUndefined()

    await wrapper.find('[data-role="ask-diagnostics-summary"]').trigger('click')
    expect(wrapper.find('[data-role="diag-refusal-reason"]').text()).toBe('非拒答（none）')
    expect(wrapper.find('[data-role="diag-refusal-detail"]').text()).toContain(
      '后端 refusal_reason=none',
    )
    expect(wrapper.find('[data-role="diag-evidence-level"]').text()).toBe('弱支持（weak）')
    expect(wrapper.find('[data-role="diag-evidence-level-note"]').text()).toContain(
      'inference_only=true',
    )
    expect(wrapper.find('[data-role="diag-inference-only"]').text()).toContain('仅弱支持')
    expect(wrapper.find('[data-role="diag-context-role-summary"]').text()).toContain('直接证据 1')
    expect(wrapper.findAll('[data-role="diag-context-role"]')).toHaveLength(2)
    expect(wrapper.find('[data-role="diag-context-role"]').text()).toContain('p0_b1')
    expect(wrapper.find('[data-role="diag-evidence-status"]').text()).toContain(
      '已核验（文字） × 1',
    )
    expect(wrapper.find('[data-role="diag-valid-claims"]').text()).toContain('有效 2 条')
    expect(wrapper.findAll('[data-role="diag-valid-claim"]')).toHaveLength(2)
    expect(wrapper.find('[data-role="diag-valid-claim-sources"]').text()).toContain('p9_b9')
    expect(wrapper.find('[data-role="diag-valid-claim-sources"]').text()).toContain(
      '其中不在候选列表：p9_b9',
    )
    expect(wrapper.find('[data-role="diag-unresolved"]').text()).toBe('2 项未解决')
    expect(wrapper.findAll('[data-role="diag-unresolved-item"]')).toHaveLength(2)
    expect(wrapper.find('[data-role="diag-unresolved-list"]').text()).toContain('Table A.1')
    expect(wrapper.find('[data-role="diag-supplementary-recall"]').text()).toContain(
      '已尝试',
    )
    expect(wrapper.find('[data-role="diag-supplementary-recall-detail"]').text()).toContain(
      'p1_b2',
    )
    expect(wrapper.find('[data-role="diag-citation-dropped-detail"]').text()).toContain(
      'reason=not_in_context',
    )
    expect(wrapper.find('[data-role="diag-citation-dropped-detail"]').text()).toContain(
      'from=claim:c2',
    )
    // claims 卡片带 claim 级 evidence_level
    expect(wrapper.findAll('[data-role="diag-claim-evidence-level"]')).toHaveLength(3)
    expect(wrapper.find('[data-role="diag-claim-evidence-level"]').text()).toBe('强支持（strong）')
  })

  it('Agent 投影：不显示 0 条/未返回，如实显示链路不产出', async () => {
    const wrapper = mount(AskDiagnostics, { props: { turn: AGENT_TURN } })
    await wrapper.find('[data-role="ask-diagnostics-summary"]').trigger('click')
    expect(wrapper.find('[data-role="diag-refusal-reason"]').text()).toBe(
      '模型判证据不足（model_insufficient）',
    )
    expect(wrapper.find('[data-role="diag-claims-summary"]').text()).toContain(
      'Agent 链路不产出结构化 claims（claims_available=false，仅 /ask 提供）',
    )
    expect(wrapper.find('[data-role="diag-claims-summary"]').text()).not.toContain('0 条')
    expect(wrapper.find('[data-role="diag-claims-empty"]').text()).toContain(
      'claims_available=false',
    )
    expect(wrapper.find('[data-role="diag-evidence-level"]').text()).toBe(
      'Agent 链路不产出证据强度（仅 /ask 提供）',
    )
    expect(wrapper.find('[data-role="diag-context-role-summary"]').text()).toBe(
      'Agent 链路不产出上下文角色（仅 /ask 提供）',
    )
    expect(wrapper.find('[data-role="diag-valid-claims"]').text()).toBe(
      'Agent 链路不产出有效 claims（仅 /ask 提供）',
    )
    expect(wrapper.find('[data-role="diag-valid-claims-empty"]').text()).toContain(
      'claims_available=false',
    )
    expect(wrapper.find('[data-role="diag-unresolved"]').text()).toBe('无未解决项')
    expect(wrapper.find('[data-role="diag-supplementary-recall"]').text()).toBe(
      'Agent 链路不执行作答前补召回（skipped：not_supported_in_agent_chain）',
    )
    expect(wrapper.find('[data-role="diag-supplementary-recall-detail"]').text()).toContain(
      'not_supported_in_agent_chain',
    )
    expect(wrapper.find('[data-role="diag-citation-dropped-detail"]').text()).toContain(
      'from=top',
    )
    expect(wrapper.find('[data-role="diag-claim"]').exists()).toBe(false)
  })

  it('旧响应缺 W4.7 字段：保持未返回，不伪造', async () => {
    const wrapper = mount(AskDiagnostics, {
      props: { turn: { question: '旧问题', sources: ['p0_b1'], mode: 'fts' } },
    })
    await wrapper.find('[data-role="ask-diagnostics-summary"]').trigger('click')
    expect(wrapper.find('[data-role="diag-refusal-reason"]').text()).toContain('未返回 answer_status')
    expect(wrapper.find('[data-role="diag-evidence-level"]').text()).toBe('未返回')
    expect(wrapper.find('[data-role="diag-context-role-summary"]').text()).toBe('未返回')
    expect(wrapper.find('[data-role="diag-valid-claims"]').text()).toBe('未返回 claims[]')
    expect(wrapper.find('[data-role="diag-unresolved"]').text()).toContain('未返回')
    expect(wrapper.find('[data-role="diag-supplementary-recall"]').text()).toBe('未返回')
  })
})

describe('useAgent / normalizeAskResponse 消费 W4.7 字段', () => {
  it('normalizeAskResponse 消费 W4.7 字段，缺失保持 undefined/null', () => {
    const turn = normalizeAskResponse({
      answer: '答',
      source_block_ids: ['p0_b1'],
      answer_status: 'partial',
      refusal_reason: 'none',
      claims: ASK_TURN.claims,
      claims_available: true,
      valid_claim_ids: ['c1', 'c2'],
      evidence_level: 'weak',
      inference_only: true,
      unresolved: ASK_TURN.unresolved,
      context_roles: ASK_TURN.contextRoles,
      context_role_summary: ASK_TURN.contextRoleSummary,
      supplementary_recall: ASK_TURN.supplementaryRecall,
    })
    expect(turn.refusalReason).toBe('none')
    expect(turn.claimsAvailable).toBe(true)
    expect(turn.validClaimIds).toEqual(['c1', 'c2'])
    expect(turn.evidenceLevel).toBe('weak')
    expect(turn.inferenceOnly).toBe(true)
    expect(turn.unresolved).toHaveLength(2)
    expect(turn.contextRoles).toHaveLength(2)
    expect(turn.contextRoleSummary.direct).toBe(1)
    expect(turn.supplementaryRecall.outcome).toBe('added')

    const legacy = normalizeAskResponse({ answer: '旧', source_block_ids: [] })
    expect(legacy.refusalReason).toBe('')
    expect(legacy.claimsAvailable).toBeNull()
    expect(legacy.validClaimIds).toBeNull()
    expect(legacy.evidenceLevel).toBeUndefined()
    expect(legacy.unresolved).toBeNull()
    expect(legacy.contextRoles).toBeUndefined()
    expect(legacy.supplementaryRecall).toBeNull()
  })

  it('sendAgent（Agent 链路）保留 claims_available=false / null / skipped 语义', async () => {
    const payload = {
      answer: 'Agent 答',
      sources: [],
      answer_status: AGENT_TURN.answerStatus,
      refusal_reason: AGENT_TURN.refusalReason,
      claims: [],
      claims_available: false,
      valid_claim_ids: [],
      evidence_level: null,
      inference_only: false,
      supporting_excerpt: '',
      unresolved_parts: [],
      question_parts: [],
      unresolved: [],
      context_roles: null,
      context_role_summary: null,
      supplementary_recall: AGENT_TURN.supplementaryRecall,
      citation_check: AGENT_TURN.citationCheck,
      json_status: 'ok',
      request_count: 2,
      qa_trace_id: null,
    }
    authFetch.mockResolvedValueOnce({
      ok: true,
      status: 200,
      json: async () => payload,
    })
    await sendAgent('问题', { task_id: 1 })
    const turn = threadOf().messages[threadOf().messages.length - 1]
    expect(turn.answerStatus).toBe('insufficient_evidence')
    expect(turn.refusalReason).toBe('model_insufficient')
    expect(turn.claims).toEqual([])
    expect(turn.claimsAvailable).toBe(false)
    expect(turn.validClaimIds).toEqual([])
    expect(turn.evidenceLevel).toBeNull()
    expect(turn.contextRoles).toBeNull()
    expect(turn.contextRoleSummary).toBeNull()
    expect(turn.supplementaryRecall.outcome).toBe('skipped')
    const view = normalizeDiagnostics(turn)
    expect(view.w47.evidenceLevel.agentUnavailable).toBe(true)
    expect(view.w47.contextRoles.agentUnavailable).toBe(true)
  })

  it('AgentChat：助手轮次展示 W4.7 诊断，默认折叠', async () => {
    agentMessages.value.push({ role: 'user', text: AGENT_TURN.question })
    agentMessages.value.push({
      ...AGENT_TURN,
      id: 3,
      thinking: '',
      steps: [],
      usage: null,
      elapsedMs: 10,
      model: 'deepseek-flash',
    })
    const wrapper = mount(AgentChat, { props: { scope: { task_id: 7 } } })
    await flushPromises()
    // 第二轮：诊断入口收进「技术详情」
    await wrapper.find('.agent-detail-toggle').trigger('click')
    expect(wrapper.find('[data-role="ask-diagnostics"]').attributes('open')).toBeUndefined()
    await wrapper.find('[data-role="ask-diagnostics-summary"]').trigger('click')
    expect(wrapper.find('[data-role="diag-w47"]').exists()).toBe(true)
    expect(wrapper.find('[data-role="diag-refusal-reason"]').text()).toContain(
      'model_insufficient',
    )
    expect(wrapper.find('[data-role="diag-supplementary-recall"]').text()).toContain('skipped')
  })
})
