/**
 * W4.7 诊断展示：拒答原因（现有字段推导）/ 证据状态分布 / 有效 claims /
 * unresolved / 补召回前后差异。只消费现有字段；缺失项显示"未返回"，不伪造。
 */

import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import AskDiagnostics from '../src/components/AskDiagnostics.vue'
import {
  deriveRefusalReason,
  normalizeDiagnostics,
  REFUSAL_REASON_LABELS,
} from '../src/askDiagnostics'

const BASE_TURN = {
  role: 'assistant',
  done: true,
  question: '这个表格里的数值是多少？',
  answerStatus: 'insufficient_evidence',
  claims: [
    {
      claim_id: 'c1',
      text: '数值为 0.805。',
      source_block_ids: ['p0_b1'],
      support: 'supported',
      reason: 'supported',
    },
    {
      claim_id: 'c2',
      text: '另一处数值为 1.2。',
      source_block_ids: ['p0_b2', 'p9_b9'],
      support: 'weak',
      reason: 'number_not_in_source',
    },
    {
      claim_id: 'c3',
      text: '无来源断言。',
      source_block_ids: [],
      support: 'unsupported',
      reason: 'no_valid_source',
    },
  ],
  citationCheck: {
    status: 'partial',
    claims: [],
    table_verification: null,
    dropped_source_ids: ['p9_b9'],
  },
  jsonStatus: 'ok',
  requestCount: 1,
  qaTraceId: 'trace-w47-001',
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
      text: '另一处数值为 1.2。',
      evidence_status: 'ocr_unverified',
    },
    {
      chunk_key: 'k3',
      legacy_block_id: 'p0_b3',
      text: '没有证据状态标注的块。',
    },
  ],
}

describe('W4.7 拒答原因推导（现有字段，非权威枚举）', () => {
  it('no_hit / error / json failed', () => {
    const noHit = deriveRefusalReason({ answerStatus: 'no_hit', requestCount: 0 })
    expect(noHit.code).toBe('no_hit')
    expect(noHit.label).toBe(REFUSAL_REASON_LABELS.no_hit)
    expect(noHit.detail).toContain('request_count=0')

    const err = deriveRefusalReason({ answerStatus: 'error', jsonStatus: 'failed' })
    expect(err.code).toBe('structured_error')
    expect(err.detail).toContain('json_status=failed')

    const jsonFail = deriveRefusalReason({ answerStatus: 'answered', jsonStatus: 'failed' })
    expect(jsonFail.code).toBe('structured_error')
  })

  it('insufficient_evidence 按 claims 细分', () => {
    const noClaims = deriveRefusalReason({ answerStatus: 'insufficient_evidence', claims: [] })
    expect(noClaims.code).toBe('no_valid_claim')

    const allBad = deriveRefusalReason({
      answerStatus: 'insufficient_evidence',
      claims: [{ support: 'unsupported' }, { support: 'unsupported' }],
    })
    expect(allBad.code).toBe('claims_unsupported')
    expect(allBad.detail).toContain('2 条 claims 全部 unsupported')

    const mixed = deriveRefusalReason({
      answerStatus: 'insufficient_evidence',
      claims: [{ support: 'supported' }, { support: 'unsupported' }],
    })
    expect(mixed.code).toBe('model_insufficient')

    const missingClaims = deriveRefusalReason({ answerStatus: 'insufficient_evidence' })
    expect(missingClaims.code).toBe('model_insufficient')
    expect(missingClaims.detail).toContain('claims 未返回')
  })

  it('partial / answered / 缺失与未知状态', () => {
    const partial = deriveRefusalReason({
      answerStatus: 'partial',
      claims: [{ support: 'weak' }, { support: 'unsupported' }, { support: 'supported' }],
    })
    expect(partial.code).toBe('partial')
    expect(partial.detail).toContain('弱支持 1 条')

    expect(deriveRefusalReason({ answerStatus: 'answered' }).code).toBe('not_refusal')

    const unknown = deriveRefusalReason({})
    expect(unknown.code).toBe('unknown')
    expect(unknown.label).toContain('未返回 answer_status')

    const bogus = deriveRefusalReason({ answerStatus: 'weird' })
    expect(bogus.code).toBe('unknown')
    expect(bogus.label).toContain('未识别的 answer_status')
  })

  it('检索降级/错误作为补充信息拼到 detail，不改变原因码', () => {
    const res = deriveRefusalReason({
      answerStatus: 'insufficient_evidence',
      claims: [],
      retrieval: { degraded: true, fallback_reason: 'embedding_timeout', error: 'dense failed' },
    })
    expect(res.code).toBe('no_valid_claim')
    expect(res.detail).toContain('embedding_timeout')
    expect(res.detail).toContain('dense failed')
  })
})

describe('normalizeDiagnostics 的 W4.7 视图', () => {
  it('拒答原因 / 证据状态分布 / 有效 claims 计数与来源', () => {
    const view = normalizeDiagnostics(BASE_TURN)
    expect(view.w47.refusal.code).toBe('model_insufficient')
    expect(view.w47.refusal.derived).toBe(true)

    const grades = Object.fromEntries(
      view.w47.evidenceGrades.entries.map((entry) => [entry.status, entry.count]),
    )
    expect(grades).toEqual({ verified_text: 1, ocr_unverified: 1 })
    expect(view.w47.evidenceGrades.missingCount).toBe(1)
    expect(view.w47.evidenceGrades.summaryText).toContain('已核验（文字） × 1')
    expect(view.w47.evidenceGrades.note).toContain('不是 W4.7 上下文角色分级')

    expect(view.w47.validClaims.counts).toEqual({ valid: 1, weak: 1, unsupported: 1 })
    expect(view.w47.validClaims.summaryText).toContain('有效 1 条')
    expect(view.w47.validClaims.sourceIds).toEqual(['p0_b1'])
    expect(view.w47.validClaims.knownSourceIds).toEqual(['p0_b1'])
    expect(view.w47.validClaims.unknownSourceIds).toEqual([])
  })

  it('有效 claim 引用不在候选列表时如实标出', () => {
    const view = normalizeDiagnostics({
      ...BASE_TURN,
      claims: [
        {
          claim_id: 'c1',
          text: '断言',
          source_block_ids: ['p0_b1', 'p8_b8'],
          support: 'supported',
          reason: 'supported',
        },
      ],
    })
    expect(view.w47.validClaims.sourceIds).toEqual(['p0_b1', 'p8_b8'])
    expect(view.w47.validClaims.knownSourceIds).toEqual(['p0_b1'])
    expect(view.w47.validClaims.unknownSourceIds).toEqual(['p8_b8'])
  })

  it('无 claims / 无 evidence_status 时保持缺失，不伪造', () => {
    const view = normalizeDiagnostics({
      question: 'q',
      answerStatus: 'insufficient_evidence',
      sources: ['p0_b1'],
    })
    expect(view.w47.validClaims.present).toBe(false)
    expect(view.w47.validClaims.summaryText).toBe('未返回 claims[]')
    expect(view.w47.validClaims.items).toEqual([])
    expect(view.w47.evidenceGrades.present).toBe(false)
    expect(view.w47.evidenceGrades.summaryText).toBe('未返回')
    expect(view.w47.unresolved.present).toBe(false)
    expect(view.w47.unresolved.text).toContain('未返回')
    expect(view.w47.supplementalRecall.present).toBe(false)
    expect(view.w47.supplementalRecall.text).toContain('未返回')
  })

  it('旧响应缺 answer_status 时拒答原因显示无法判断', () => {
    const view = normalizeDiagnostics({ question: 'q', sources: ['p0_b1'] })
    expect(view.w47.refusal.code).toBe('unknown')
    expect(view.w47.refusal.label).toContain('未返回 answer_status')
  })
})

describe('AskDiagnostics 组件 W4.7 区块', () => {
  it('默认折叠；展开后展示五项诊断且缺失项如实标注', async () => {
    const wrapper = mount(AskDiagnostics, { props: { turn: BASE_TURN } })
    const details = wrapper.find('[data-role="ask-diagnostics"]')
    expect(details.attributes('open')).toBeUndefined()

    await wrapper.find('[data-role="ask-diagnostics-summary"]').trigger('click')
    expect(wrapper.find('[data-role="diag-w47"]').exists()).toBe(true)
    expect(wrapper.find('[data-role="diag-refusal-reason"]').text()).toBe(
      '证据不足：模型声明证据不足或校验判定',
    )
    expect(wrapper.find('[data-role="diag-refusal-detail"]').text()).toContain(
      'answer_status=insufficient_evidence',
    )
    const gradeText = wrapper.find('[data-role="diag-evidence-grades"]').text()
    expect(gradeText).toContain('已核验（文字） × 1')
    expect(gradeText).toContain('OCR 未核验 × 1')
    expect(wrapper.find('[data-role="diag-evidence-grade-note"]').text()).toContain(
      'direct/relation/parent/neighbor',
    )
    expect(wrapper.find('[data-role="diag-valid-claims"]').text()).toContain('有效 1 条')
    expect(wrapper.findAll('[data-role="diag-valid-claim"]')).toHaveLength(1)
    expect(wrapper.find('[data-role="diag-valid-claim-sources"]').text()).toContain('p0_b1')
    expect(wrapper.find('[data-role="diag-unresolved"]').text()).toContain('未返回')
    expect(wrapper.find('[data-role="diag-supplemental-recall"]').text()).toContain('未返回')
    expect(wrapper.find('[data-role="diag-w47-note"]').text()).toContain('待 A 冻结新字段')
  })

  it('无 claims 时有效 claims 显示缺失，不显示空列表', async () => {
    const wrapper = mount(AskDiagnostics, {
      props: {
        turn: {
          question: 'q',
          answerStatus: 'no_hit',
          requestCount: 0,
          sources: [],
        },
      },
    })
    await wrapper.find('[data-role="ask-diagnostics-summary"]').trigger('click')
    expect(wrapper.find('[data-role="diag-refusal-reason"]').text()).toBe(
      '无命中（未调用模型）',
    )
    expect(wrapper.find('[data-role="diag-valid-claims"]').text()).toBe('未返回 claims[]')
    expect(wrapper.find('[data-role="diag-valid-claim"]').exists()).toBe(false)
    expect(wrapper.find('[data-role="diag-valid-claim-sources"]').exists()).toBe(false)
    expect(wrapper.find('[data-role="diag-evidence-grades"]').text()).toBe('未返回')
  })

  it('claims 存在但无 supported 时显示 0 条与空态提示', async () => {
    const wrapper = mount(AskDiagnostics, {
      props: {
        turn: {
          question: 'q',
          answerStatus: 'insufficient_evidence',
          claims: [
            {
              claim_id: 'c1',
              text: '无法回答。',
              source_block_ids: [],
              support: 'unsupported',
              reason: 'no_valid_source',
            },
          ],
        },
      },
    })
    await wrapper.find('[data-role="ask-diagnostics-summary"]').trigger('click')
    expect(wrapper.find('[data-role="diag-refusal-reason"]').text()).toBe(
      '证据不足：claims 均不被支持',
    )
    expect(wrapper.find('[data-role="diag-valid-claims"]').text()).toContain('有效 0 条')
    expect(wrapper.find('[data-role="diag-valid-claims-empty"]').text()).toContain(
      '有效 claims 为 0',
    )
  })
})
