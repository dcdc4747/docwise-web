/**
 * W4.6-1：前端消费 A 冻结字段（§19.6）。
 * 覆盖 answer_status / claims[].support/reason / citation_check / json_status /
 * request_count / qa_trace_id；旧字段兼容；缺字段显示"未返回"不伪造；
 * qa_trace 全文不在产品界面展示（也不写入 turn）。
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
  answerStatusLabel,
  citationStatusLabel,
  claimSupportLabel,
  jsonStatusLabel,
  normalizeDiagnostics,
} from '../src/askDiagnostics'
import { normalizeAskResponse } from '../src/stage1Status'
import {
  agentMessages,
  newThread,
  sendAgent,
  sendAgentStream,
  threadOf,
} from '../src/stores/useAgent'

const FROZEN_TURN = {
  role: 'assistant',
  done: true,
  text: '结构化答案正文',
  question: '这个数值是多少？',
  answerStatus: 'partial',
  claims: [
    {
      claim_id: 'c1',
      text: '数值为 21.35 dB。',
      source_block_ids: ['p0_b1'],
      support: 'supported',
      reason: 'number_and_terms_matched',
    },
    {
      claim_id: 'c2',
      text: '文中还提到另一个数值。',
      source_block_ids: ['p0_b2'],
      support: 'weak',
      reason: 'number_not_in_source',
    },
    {
      claim_id: 'c3',
      text: '无来源断言。',
      source_block_ids: [],
      support: 'unsupported',
      reason: 'no_source',
    },
  ],
  citationCheck: {
    status: 'partial',
    claims: [],
    table_verification: {
      status: 'table_unverified',
      requested_tables: ['E.5'],
      cited_tables: ['E.5'],
      matched_body_tables: [],
    },
    dropped_source_ids: ['p9_b9'],
  },
  jsonStatus: 'repaired',
  requestCount: 2,
  qaTraceId: 'trace-w46-001',
  // 不应被展示/写入 turn 的全文 trace
  qa_trace: {
    trace_id: 'trace-w46-001',
    context_text: 'SHOULD_NOT_SHOW_QA_TRACE_TEXT',
  },
}

const ALL_FROZEN_FIELDS = {
  question: 'q',
  answer_status: 'partial',
  claims: FROZEN_TURN.claims,
  citation_check: FROZEN_TURN.citationCheck,
  json_status: 'repaired',
  request_count: 2,
  qa_trace_id: 'trace-w46-001',
  qa_trace: { trace_id: 'trace-w46-001', context_text: 'SHOULD_NOT_SHOW_QA_TRACE_TEXT' },
}

beforeEach(() => {
  authFetch.mockReset()
  newThread()
})

describe('W4.6 冻结字段文案映射', () => {
  it('answer_status 五枚举与缺失/未知', () => {
    expect(answerStatusLabel('answered')).toBe('已回答（answered）')
    expect(answerStatusLabel('partial')).toBe('部分回答（partial）')
    expect(answerStatusLabel('insufficient_evidence')).toBe('证据不足（insufficient_evidence）')
    expect(answerStatusLabel('no_hit')).toBe('无命中（no_hit）')
    expect(answerStatusLabel('error')).toBe('结构化错误（error）')
    expect(answerStatusLabel('')).toBe('未返回')
    expect(answerStatusLabel('bogus')).toContain('未识别')
  })

  it('claims support / citation_check / json_status 映射与缺失', () => {
    expect(claimSupportLabel('supported')).toBe('已支持（supported）')
    expect(claimSupportLabel('weak')).toBe('弱支持（weak）')
    expect(claimSupportLabel('unsupported')).toBe('不支持（unsupported）')
    expect(claimSupportLabel('')).toBe('未返回')
    expect(citationStatusLabel('supported')).toBe('已支持（supported）')
    expect(citationStatusLabel('partial')).toBe('部分支持（partial）')
    expect(citationStatusLabel('unsupported')).toBe('不支持（unsupported）')
    expect(citationStatusLabel('no_claim')).toBe('无 claim（no_claim）')
    expect(citationStatusLabel('')).toBe('未返回')
    expect(jsonStatusLabel('ok')).toBe('JSON 正常（ok）')
    expect(jsonStatusLabel('repaired')).toBe('JSON 已修复（repaired）')
    expect(jsonStatusLabel('failed')).toBe('JSON 解析/修复失败（failed）')
    expect(jsonStatusLabel('')).toBe('未返回')
  })
})

describe('normalizeDiagnostics 消费冻结字段', () => {
  it('完整冻结字段：answer_status/claims/citation_check/json_status/request_count/qa_trace_id', () => {
    const view = normalizeDiagnostics(FROZEN_TURN)
    expect(view.answerStatus.raw).toBe('partial')
    expect(view.answerStatus.text).toBe('部分回答（partial）')
    expect(view.claims.present).toBe(true)
    expect(view.claims.items).toHaveLength(3)
    expect(view.claims.counts).toEqual({ supported: 1, weak: 1, unsupported: 1 })
    expect(view.claims.items[0]).toMatchObject({
      claimId: 'c1',
      text: '数值为 21.35 dB。',
      sourceBlockIds: ['p0_b1'],
      support: 'supported',
      supportLabel: '已支持（supported）',
      reason: 'number_and_terms_matched',
    })
    expect(view.claims.items[1].supportLabel).toBe('弱支持（weak）')
    expect(view.claims.items[2].supportLabel).toBe('不支持（unsupported）')
    expect(view.citationCheck.present).toBe(true)
    expect(view.citationCheck.statusLabel).toBe('部分支持（partial）')
    expect(view.citationCheck.tableVerificationText).toContain('表格归属未核验')
    expect(view.citationCheck.droppedSourceIds).toEqual(['p9_b9'])
    expect(view.sourceIds.dropped).toContain('p9_b9')
    expect(view.json.jsonStatusText).toBe('JSON 已修复（repaired）')
    expect(view.json.requestCountText).toBe('2 次')
    expect(view.json.qaTraceIdText).toBe('trace-w46-001')
    // qa_trace 全文不进入诊断视图/原始 JSON
    expect(JSON.stringify(view)).not.toContain('SHOULD_NOT_SHOW_QA_TRACE_TEXT')
    expect(JSON.stringify(view.raw)).not.toContain('qa_trace"')
  })

  it('缺字段时全部显示未返回：不伪造 claims/citation/json_status/request_count', () => {
    const view = normalizeDiagnostics({ question: '旧响应问题' })
    expect(view.answerStatus.text).toBe('未返回')
    expect(view.claims.present).toBe(false)
    expect(view.claims.items).toEqual([])
    expect(view.citationCheck.present).toBe(false)
    expect(view.citationCheck.statusLabel).toBe('未返回')
    expect(view.citationCheck.tableVerificationText).toBe('未返回')
    expect(view.json.jsonStatusText).toBe('未返回')
    expect(view.json.requestCount).toBeNull()
    expect(view.json.requestCountText).toBe('未返回')
    expect(view.json.qaTraceId).toBe('')
    expect(view.json.qaTraceIdText).toBe('未返回')
  })

  it('空 claims[] 与缺失 claims 区分；request_count=0 如实显示；answer_status=error 进错误列表', () => {
    const emptyClaims = normalizeDiagnostics({
      question: 'q',
      claims: [],
      request_count: 0,
      answer_status: 'error',
      json_status: 'failed',
    })
    expect(emptyClaims.claims.present).toBe(true)
    expect(emptyClaims.claims.items).toEqual([])
    expect(emptyClaims.json.requestCountText).toBe('0（未调用模型）')
    expect(emptyClaims.errors.map((e) => e.label)).toContain('答案结构化错误')
    expect(emptyClaims.errors.map((e) => e.label)).toContain('JSON 解析/修复失败')
  })

  it('snake_case 字段（/ask 原始响应）同样可被消费', () => {
    const view = normalizeDiagnostics(ALL_FROZEN_FIELDS)
    expect(view.answerStatus.text).toBe('部分回答（partial）')
    expect(view.claims.items).toHaveLength(3)
    expect(view.citationCheck.statusLabel).toBe('部分支持（partial）')
    expect(view.json.jsonStatusText).toBe('JSON 已修复（repaired）')
    expect(view.json.requestCountText).toBe('2 次')
    expect(view.json.qaTraceIdText).toBe('trace-w46-001')
    expect(JSON.stringify(view)).not.toContain('SHOULD_NOT_SHOW_QA_TRACE_TEXT')
  })
})

describe('AskDiagnostics 组件展示冻结字段', () => {
  it('展示 claims/citation_check/answer_status/json_status/request_count/qa_trace_id，不展示 qa_trace 全文', async () => {
    const wrapper = mount(AskDiagnostics, { props: { turn: FROZEN_TURN } })
    const claims = wrapper.findAll('[data-role="diag-claim"]')
    expect(claims).toHaveLength(3)
    expect(claims[0].attributes('data-support')).toBe('supported')
    expect(claims[0].find('[data-role="diag-claim-support"]').text()).toBe('已支持（supported）')
    expect(claims[0].find('[data-role="diag-claim-sources"]').text()).toContain('p0_b1')
    expect(claims[1].find('[data-role="diag-claim-support"]').text()).toBe('弱支持（weak）')
    expect(claims[1].find('[data-role="diag-claim-reason"]').text()).toContain(
      'number_not_in_source',
    )
    expect(claims[2].find('[data-role="diag-claim-support"]').text()).toBe('不支持（unsupported）')
    expect(wrapper.find('[data-role="diag-claims-summary"]').text()).toContain('3 条')
    expect(wrapper.find('[data-role="diag-claims-summary"]').text()).toContain('已支持 1')
    expect(wrapper.find('[data-role="diag-citation-status"]').text()).toBe('部分支持（partial）')
    expect(wrapper.find('[data-role="diag-citation-table"]').text()).toContain('表格归属未核验')
    expect(wrapper.find('[data-role="diag-citation-dropped"]').text()).toContain('p9_b9')
    expect(wrapper.find('[data-role="diag-answer-status"]').text()).toBe('部分回答（partial）')
    expect(wrapper.find('[data-role="diag-json-status"]').text()).toBe('JSON 已修复（repaired）')
    expect(wrapper.find('[data-role="diag-request-count"]').text()).toBe('2 次')
    expect(wrapper.find('[data-role="diag-qa-trace-id"]').text()).toBe('trace-w46-001')
    expect(wrapper.html()).not.toContain('SHOULD_NOT_SHOW_QA_TRACE_TEXT')
    expect(wrapper.find('[data-role="diag-raw"]').text()).not.toContain('"qa_trace":')
    expect(wrapper.find('[data-role="diag-raw"]').text()).toContain('"qa_trace_id":')
  })

  it('旧响应缺新字段时各区块显示未返回，不编造 0/空 claim', () => {
    const wrapper = mount(AskDiagnostics, {
      props: { turn: { question: '旧问题', sources: ['p0_b1'], mode: 'fts' } },
    })
    expect(wrapper.find('[data-role="diag-answer-status"]').text()).toBe('未返回')
    expect(wrapper.find('[data-role="diag-json-status"]').text()).toBe('未返回')
    expect(wrapper.find('[data-role="diag-request-count"]').text()).toBe('未返回')
    expect(wrapper.find('[data-role="diag-qa-trace-id"]').text()).toBe('未返回')
    expect(wrapper.find('[data-role="diag-citation-status"]').text()).toBe('未返回')
    expect(wrapper.find('[data-role="diag-claims-empty"]').text()).toContain('未返回 claims[]')
    expect(wrapper.findAll('[data-role="diag-claim"]')).toHaveLength(0)
  })
})

describe('useAgent / normalizeAskResponse 消费冻结字段（旧字段兼容）', () => {
  it('normalizeAskResponse：新字段消费、旧字段不变、缺失为 null/空', () => {
    const turn = normalizeAskResponse({
      answer: '答',
      source_block_ids: ['p0_b1'],
      mode: 'hybrid',
      retrieval: { used: 'hybrid_rerank', degraded: false },
      ...ALL_FROZEN_FIELDS,
    })
    expect(turn.answer).toBe('答')
    expect(turn.sources).toEqual(['p0_b1'])
    expect(turn.answerStatus).toBe('partial')
    expect(turn.claims).toHaveLength(3)
    expect(turn.citationCheck.status).toBe('partial')
    expect(turn.jsonStatus).toBe('repaired')
    expect(turn.requestCount).toBe(2)
    expect(turn.qaTraceId).toBe('trace-w46-001')
    expect(turn).not.toHaveProperty('qaTrace')

    const legacy = normalizeAskResponse({ answer: '旧', source_block_ids: [] })
    expect(legacy.answerStatus).toBe('')
    expect(legacy.claims).toBeNull()
    expect(legacy.citationCheck).toBeNull()
    expect(legacy.jsonStatus).toBe('')
    expect(legacy.requestCount).toBeNull()
    expect(legacy.qaTraceId).toBeNull()
  })

  it('sendAgent：消费冻结字段、不把 qa_trace 写入 turn；旧响应字段保持缺省', async () => {
    authFetch.mockResolvedValueOnce({
      ok: true,
      status: 200,
      json: async () => ({
        answer: '新答',
        sources: ['p0_b1'],
        mode: 'hybrid',
        ...ALL_FROZEN_FIELDS,
      }),
    })
    await sendAgent('问题', { task_id: 1 })
    const turn = threadOf().messages[threadOf().messages.length - 1]
    expect(turn.text).toBe('新答')
    expect(turn.answerStatus).toBe('partial')
    expect(turn.claims).toHaveLength(3)
    expect(turn.citationCheck.status).toBe('partial')
    expect(turn.jsonStatus).toBe('repaired')
    expect(turn.requestCount).toBe(2)
    expect(turn.qaTraceId).toBe('trace-w46-001')
    expect(turn).not.toHaveProperty('qaTrace')
    expect(JSON.stringify(turn)).not.toContain('SHOULD_NOT_SHOW_QA_TRACE_TEXT')

    authFetch.mockResolvedValueOnce({
      ok: true,
      status: 200,
      json: async () => ({ answer: '旧答', sources: ['p0_b9'], mode: 'fts' }),
    })
    await sendAgent('旧问题', { task_id: 1 })
    const legacy = threadOf().messages[threadOf().messages.length - 1]
    expect(legacy.text).toBe('旧答')
    expect(legacy.answerStatus).toBe('')
    expect(legacy.claims).toBeNull()
    expect(legacy.citationCheck).toBeNull()
    expect(legacy.jsonStatus).toBe('')
    expect(legacy.requestCount).toBeNull()
    expect(legacy.qaTraceId).toBeNull()
  })

  it('sendAgentStream：final 帧消费冻结字段；缺字段保持默认', async () => {
    const encoder = new TextEncoder()
    const frame = {
      type: 'final',
      answer: '流式答',
      sources: ['p0_b1'],
      ...ALL_FROZEN_FIELDS,
    }
    const body = new ReadableStream({
      start(controller) {
        controller.enqueue(encoder.encode(`data: ${JSON.stringify(frame)}\n\n`))
        controller.close()
      },
    })
    authFetch.mockResolvedValueOnce({ ok: true, status: 200, body })
    await sendAgentStream('流式问题', { task_id: 1 })
    const turn = threadOf().messages[threadOf().messages.length - 1]
    expect(turn.text).toBe('流式答')
    expect(turn.answerStatus).toBe('partial')
    expect(turn.claims).toHaveLength(3)
    expect(turn.citationCheck.status).toBe('partial')
    expect(turn.jsonStatus).toBe('repaired')
    expect(turn.requestCount).toBe(2)
    expect(turn.qaTraceId).toBe('trace-w46-001')
    expect(turn).not.toHaveProperty('qaTrace')
    expect(JSON.stringify(turn)).not.toContain('SHOULD_NOT_SHOW_QA_TRACE_TEXT')
  })

  it('AgentChat：助手轮次展示新冻结字段，qa_trace 全文不上屏', async () => {
    agentMessages.value.push({ role: 'user', text: FROZEN_TURN.question })
    agentMessages.value.push({
      ...FROZEN_TURN,
      id: 2,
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
    await wrapper.find('[data-role="ask-diagnostics-summary"]').trigger('click')
    expect(wrapper.find('[data-role="diag-claim"]').exists()).toBe(true)
    expect(wrapper.find('[data-role="diag-answer-status"]').text()).toBe('部分回答（partial）')
    expect(wrapper.find('[data-role="diag-json-status"]').text()).toBe('JSON 已修复（repaired）')
    expect(wrapper.find('[data-role="diag-qa-trace-id"]').text()).toBe('trace-w46-001')
    expect(wrapper.html()).not.toContain('SHOULD_NOT_SHOW_QA_TRACE_TEXT')
  })
})
