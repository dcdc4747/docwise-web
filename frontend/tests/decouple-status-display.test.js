/**
 * W4-D1：前端消费可选 verification 三态 / retrieval 状态 / evidence[]·chunks[] 状态展示。
 *
 * 红线：只展示后端真实给出的字段；旧响应（没有这些可选字段）行为不变、不伪造。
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
import Stage1AnswerStatus from '../src/components/Stage1AnswerStatus.vue'
import { agentMessages, newThread, sendAgent, sendAgentStream, threadOf } from '../src/stores/useAgent'
import {
  buildAnswerView,
  deriveAnswerStatus,
  deriveRetrievalStatus,
  normalizeAskResponse,
  normalizeChunkStatuses,
  normalizeVerification,
} from '../src/stage1Status'

describe('normalizeVerification（/ask 三态）', () => {
  it('三种状态映射为真实文案与语气；缺省/非法返回 null', () => {
    const match = normalizeVerification({
      verification: {
        status: 'table_match',
        requested_tables: ['E.5'],
        cited_tables: ['E.5'],
        matched_body_tables: ['E.5'],
      },
    })
    expect(match).toMatchObject({
      status: 'table_match',
      label: '表格引用已核验',
      tone: 'ok',
      requestedTables: ['E.5'],
      citedTables: ['E.5'],
      matchedBodyTables: ['E.5'],
      answerReplaced: false,
    })
    const unverified = normalizeVerification({
      verification: { status: 'table_unverified', requested_tables: ['E.5'] },
    })
    expect(unverified).toMatchObject({
      status: 'table_unverified',
      label: '表格归属未核验',
      tone: 'warn',
      citedTables: [],
      matchedBodyTables: [],
    })
    const mismatch = normalizeVerification({
      verification: {
        status: 'table_mismatch',
        requested_tables: ['E.5'],
        cited_tables: ['E.6'],
      },
    })
    expect(mismatch).toMatchObject({
      status: 'table_mismatch',
      label: '引用校验未通过',
      tone: 'danger',
      answerReplaced: true,
    })
    expect(normalizeVerification({})).toBeNull()
    expect(normalizeVerification({ verification: null })).toBeNull()
    expect(normalizeVerification({ verification: { status: 'bogus' } })).toBeNull()
    expect(normalizeVerification(null)).toBeNull()
  })

  it('table_mismatch 时回答态标「引用校验未通过」，不显示成已核验', () => {
    const view = deriveAnswerStatus({
      text: '【引用校验未通过】…',
      sources: [],
      done: true,
      verification: { status: 'table_mismatch', requested_tables: ['E.5'] },
    })
    expect(view.kind).toBe('verification_failed')
    expect(view.label).toBe('引用校验未通过')
    expect(view.tone).toBe('danger')

    const match = deriveAnswerStatus({
      text: '答',
      sources: ['p0_b1'],
      verification: { status: 'table_match' },
    })
    expect(match.kind).toBe('unverified')
  })
})

describe('normalizeAskResponse（/ask 响应 → 前端轮次，兼容旧字段）', () => {
  it('旧响应字段齐全：answer/source_block_ids/mode/retrieval；可选字段缺省不伪造', () => {
    const turn = normalizeAskResponse({
      answer: '答',
      source_block_ids: ['p0_b1'],
      mode: 'fts',
      retrieval: { requested: 'auto', used: 'fts', degraded: false },
    })
    expect(turn).toMatchObject({
      text: '答',
      answer: '答',
      sources: ['p0_b1'],
      mode: 'fts',
      verification: null,
      evidence: [],
      chunks: [],
    })
    expect(turn.retrieval.used).toBe('fts')
  })

  it('新响应消费可选 verification/evidence/chunks；sources 回退兼容', () => {
    const turn = normalizeAskResponse({
      answer: '答',
      sources: ['p0_b1'],
      mode: 'hybrid',
      verification: { status: 'table_match', requested_tables: ['E.5'] },
      evidence: [{ block_id: 'p0_b1' }],
      chunks: [{ chunk_key: 'chk:1', legacy_block_id: 'p0_b1' }],
    })
    expect(turn.sources).toEqual(['p0_b1'])
    expect(turn.verification.status).toBe('table_match')
    expect(turn.evidence).toHaveLength(1)
    expect(turn.chunks).toHaveLength(1)
    expect(normalizeAskResponse(null)).toBeNull()
  })
})

describe('retrieval used/degraded/fallback_reason 展示', () => {
  it('used 词表映射人话（含 legacy_*/chunk_*）；degraded 仍走降级文案', () => {
    const legacy = deriveRetrievalStatus({
      mode: 'hybrid',
      retrieval: { used: 'legacy_hybrid_rerank', degraded: false },
    })
    expect(legacy.degraded).toBe(false)
    expect(legacy.usedLabel).toBe('混合检索（重排）')

    const chunks = deriveRetrievalStatus({
      mode: 'fts',
      retrieval: { used: 'chunk_fts', degraded: false },
    })
    expect(chunks.usedLabel).toBe('词法检索（FTS5）')

    const degraded = deriveRetrievalStatus({
      mode: 'fts',
      retrieval: {
        used: 'legacy_hybrid_rrf',
        degraded: true,
        fallback_reason: 'legacy_adapter_error',
      },
    })
    expect(degraded.degraded).toBe(true)
    expect(degraded.usedLabel).toBe('混合检索（RRF）')
    expect(degraded.detail).toContain('旧检索适配器异常')

    expect(deriveRetrievalStatus({}).usedLabel).toBe('')
    expect(deriveRetrievalStatus({ retrieval: { used: 'unknown_x' } }).usedLabel).toBe('')
  })
})

describe('normalizeChunkStatuses（只展示真实字段）', () => {
  it('缺失的 locked/revision/indexState 不补默认值；存在的如实带上', () => {
    const rows = normalizeChunkStatuses({
      chunks: [
        {
          chunk_key: 'chk:1:paragraph:1:1:aaaa',
          legacy_block_id: 'p0_b1',
          chunk_type: 'paragraph',
          page: 1,
          evidence_status: 'unverified',
        },
        {
          chunk_key: 'chk:1:table_row:2:2:bbbb',
          chunk_type: 'table_row',
          page: 2,
          table_number: 'E.5',
          evidence_status: 'ocr_unverified',
          locked: true,
          editable: false,
          revision: 3,
          index_state: 'stale',
        },
      ],
    })
    expect(rows).toHaveLength(2)
    expect('locked' in rows[0]).toBe(false)
    expect('revision' in rows[0]).toBe(false)
    expect('indexState' in rows[0]).toBe(false)
    expect(rows[1]).toMatchObject({
      chunkType: 'table_row',
      page: 2,
      tableNumber: 'E.5',
      evidenceStatus: 'ocr_unverified',
      locked: true,
      editable: false,
      revision: 3,
      indexState: 'stale',
    })
  })
})

describe('Stage1AnswerStatus 组件展示', () => {
  it('旧响应（无 verification/chunks/retrieval）行为不变：不显示新块', () => {
    const wrapper = mount(Stage1AnswerStatus, {
      props: { turn: { text: '答案', sources: ['p2_b4'], done: true } },
    })
    expect(wrapper.find('[data-role="table-verification"]').exists()).toBe(false)
    expect(wrapper.find('[data-role="chunk-status"]').exists()).toBe(false)
    expect(wrapper.find('[data-role="retrieval-status"]').exists()).toBe(false)
    expect(wrapper.find('[data-role="retrieval-degraded"]').exists()).toBe(false)
    expect(wrapper.find('.st1-status-label').text()).toBe('有出处 · 未核验')
  })

  it('table_match：显示已核验三态块与真实表号', () => {
    const wrapper = mount(Stage1AnswerStatus, {
      props: {
        turn: {
          text: '答',
          sources: ['p0_b2'],
          done: true,
          verification: {
            status: 'table_match',
            requested_tables: ['E.5'],
            cited_tables: ['E.5'],
            matched_body_tables: ['E.5'],
          },
        },
      },
    })
    const box = wrapper.find('[data-role="table-verification"]')
    expect(box.exists()).toBe(true)
    expect(box.attributes('data-status')).toBe('table_match')
    expect(box.text()).toContain('表格引用已核验')
    expect(box.text()).toContain('指定：Table E.5')
    expect(box.text()).toContain('引用：Table E.5')
    expect(box.text()).toContain('命中表体：Table E.5')
  })

  it('table_unverified：显示未核验提示，不伪造命中表体', () => {
    const wrapper = mount(Stage1AnswerStatus, {
      props: {
        turn: {
          text: '见 Table E.5。',
          sources: ['p0_b1'],
          done: true,
          verification: {
            status: 'table_unverified',
            requested_tables: ['E.5'],
            cited_tables: ['E.5'],
            matched_body_tables: [],
          },
        },
      },
    })
    const box = wrapper.find('[data-role="table-verification"]')
    expect(box.attributes('data-status')).toBe('table_unverified')
    expect(box.text()).toContain('表格归属未核验')
    expect(box.text()).not.toContain('命中表体：')
  })

  it('table_mismatch：答案态标引用校验未通过并显示拒绝提示', () => {
    const wrapper = mount(Stage1AnswerStatus, {
      props: {
        turn: {
          text: '【引用校验未通过】…',
          sources: [],
          done: true,
          verification: {
            status: 'table_mismatch',
            requested_tables: ['E.5'],
            cited_tables: ['E.5', 'E.6'],
            matched_body_tables: [],
          },
        },
      },
    })
    expect(wrapper.find('.st1-answer').attributes('data-answer-kind')).toBe(
      'verification_failed',
    )
    expect(wrapper.find('.st1-status-label').text()).toBe('引用校验未通过')
    const box = wrapper.find('[data-role="table-verification"]')
    expect(box.attributes('data-status')).toBe('table_mismatch')
    expect(box.text()).toContain('引用：Table E.5 / Table E.6')
  })

  it('正常检索展示 used 人话；降级只显示降级提示', () => {
    const normal = mount(Stage1AnswerStatus, {
      props: {
        turn: {
          text: '答',
          sources: ['p0_b1'],
          done: true,
          mode: 'hybrid',
          retrieval: { used: 'hybrid_rerank', degraded: false },
        },
      },
    })
    const line = normal.find('[data-role="retrieval-status"]')
    expect(line.exists()).toBe(true)
    expect(line.text()).toContain('混合检索（重排）')
    expect(normal.find('[data-role="retrieval-degraded"]').exists()).toBe(false)

    const degraded = mount(Stage1AnswerStatus, {
      props: {
        turn: {
          text: '答',
          sources: ['p0_b1'],
          done: true,
          mode: 'fts',
          retrieval: {
            used: 'fts',
            degraded: true,
            fallback_reason: 'embedding_timeout',
          },
        },
      },
    })
    expect(degraded.find('[data-role="retrieval-status"]').exists()).toBe(false)
    expect(degraded.find('[data-role="retrieval-degraded"]').text()).toContain(
      '嵌入服务超时',
    )
  })

  it('chunks[] 状态展示：只渲染真实字段（含 locked/revision/indexState）', () => {
    const wrapper = mount(Stage1AnswerStatus, {
      props: {
        turn: {
          text: '答',
          sources: ['p0_b1'],
          done: true,
          chunks: [
            {
              chunk_key: 'chk:1:paragraph:1:1:aaaa',
              legacy_block_id: 'p0_b1',
              chunk_type: 'paragraph',
              page: 1,
              evidence_status: 'unverified',
            },
            {
              chunk_key: 'chk:1:table_row:2:2:bbbb',
              chunk_type: 'table_row',
              page: 2,
              table_number: 'E.5',
              evidence_status: 'ocr_unverified',
              locked: true,
              revision: 3,
              index_state: 'stale',
            },
          ],
        },
      },
    })
    const items = wrapper.findAll('[data-role="chunk-status"] .st1-chunk-item')
    expect(items).toHaveLength(2)
    expect(items[0].text()).toContain('paragraph')
    expect(items[0].text()).toContain('第 1 页')
    expect(items[0].text()).toContain('未核验')
    expect(items[0].find('.st1-chunk-lock').exists()).toBe(false)
    expect(items[0].find('.st1-chunk-rev').exists()).toBe(false)
    expect(items[0].find('.st1-chunk-index').exists()).toBe(false)

    expect(items[1].attributes('data-chunk-type')).toBe('table_row')
    expect(items[1].text()).toContain('Table E.5')
    expect(items[1].text()).toContain('第 2 页')
    expect(items[1].text()).toContain('OCR 未核验')
    expect(items[1].text()).toContain('已锁定')
    expect(items[1].text()).toContain('修订 3')
    expect(items[1].text()).toContain('索引 stale')
  })
})

describe('useAgent 消费可选字段与旧字段兼容', () => {
  beforeEach(() => {
    newThread()
    authFetch.mockReset()
  })

  it('sendAgent：消费 verification/evidence/chunks；source_block_ids 兼容旧字段名', async () => {
    authFetch.mockResolvedValueOnce({
      ok: true,
      status: 200,
      json: async () => ({
        answer: '答',
        source_block_ids: ['p0_b1'],
        mode: 'fts',
        retrieval: { used: 'fts', degraded: false },
        verification: {
          status: 'table_unverified',
          requested_tables: ['E.5'],
          cited_tables: ['E.5'],
          matched_body_tables: [],
        },
        evidence: [{ block_id: 'p0_b1', page: 1, evidence_status: 'unverified' }],
        chunks: [{ chunk_key: 'chk:1', legacy_block_id: 'p0_b1' }],
      }),
    })
    await sendAgent('问题', { task_id: 1 })
    const turn = threadOf().messages[threadOf().messages.length - 1]
    expect(turn.text).toBe('答')
    expect(turn.sources).toEqual(['p0_b1'])
    expect(turn.verification.status).toBe('table_unverified')
    expect(turn.evidence).toHaveLength(1)
    expect(turn.chunks).toHaveLength(1)

    authFetch.mockResolvedValueOnce({
      ok: true,
      status: 200,
      json: async () => ({ answer: '旧答', sources: ['p0_b9'], mode: 'fts' }),
    })
    await sendAgent('旧问题', { task_id: 1 })
    const legacy = threadOf().messages[threadOf().messages.length - 1]
    expect(legacy.verification).toBeNull()
    expect(legacy.chunks).toEqual([])
    expect(legacy.evidence).toEqual([])
    expect(legacy.sources).toEqual(['p0_b9'])
  })

  it('sendAgentStream：final 帧消费 verification 与 source_block_ids 兼容', async () => {
    const encoder = new TextEncoder()
    const finalFrame = {
      type: 'final',
      answer: '流式答',
      source_block_ids: ['p0_b1'],
      dropped_sources: [],
      verification: {
        status: 'table_match',
        requested_tables: ['E.5'],
        cited_tables: ['E.5'],
        matched_body_tables: ['E.5'],
      },
      retrieval: { used: 'legacy_hybrid_rerank', degraded: false },
      evidence: [{ block_id: 'p0_b1' }],
      chunks: [{ chunk_key: 'chk:1', legacy_block_id: 'p0_b1' }],
    }
    const body = new ReadableStream({
      start(controller) {
        controller.enqueue(encoder.encode(`data: ${JSON.stringify(finalFrame)}\n\n`))
        controller.close()
      },
    })
    authFetch.mockResolvedValueOnce({ ok: true, status: 200, body })
    await sendAgentStream('流式问题', { task_id: 1 })
    const turn = threadOf().messages[threadOf().messages.length - 1]
    expect(turn.text).toBe('流式答')
    expect(turn.sources).toEqual(['p0_b1'])
    expect(turn.verification.status).toBe('table_match')
    expect(turn.retrieval.used).toBe('legacy_hybrid_rerank')
    expect(turn.evidence).toHaveLength(1)
    expect(turn.chunks).toHaveLength(1)
  })
})

describe('AgentChat 集成展示', () => {
  beforeEach(() => {
    agentMessages.value.length = 0
  })

  it('轮次带 verification/chunks 时渲染校验三态与块状态；无字段时不渲染', async () => {
    agentMessages.value.push({
      role: 'assistant',
      text: '答',
      thinking: '',
      steps: [],
      sources: ['p0_b1'],
      dropped: [],
      usage: null,
      error: '',
      done: true,
      mode: 'fts',
      retrieval: { used: 'chunk_fts', degraded: false },
      verification: {
        status: 'table_unverified',
        requested_tables: ['E.5'],
        cited_tables: ['E.5'],
        matched_body_tables: [],
      },
      evidence: [],
      chunks: [
        {
          chunk_key: 'chk:1:caption:1:1:aaaa',
          legacy_block_id: 'p0_b1',
          chunk_type: 'caption',
          page: 1,
          evidence_status: 'unverified',
        },
      ],
      answerStatus: '',
    })
    const wrapper = mount(AgentChat, {
      props: { scope: { task_id: 1 }, textSource: 'text-layer' },
    })
    await flushPromises()
    expect(wrapper.find('[data-role="table-verification"]').attributes('data-status')).toBe(
      'table_unverified',
    )
    expect(wrapper.find('[data-role="chunk-status"]').exists()).toBe(true)
    expect(wrapper.find('[data-role="retrieval-status"]').text()).toContain(
      '词法检索（FTS5）',
    )
  })
})
