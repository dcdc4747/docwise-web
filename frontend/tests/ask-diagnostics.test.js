/**
 * W4.6：问答诊断展示（AskDiagnostics / askDiagnostics 纯函数 / AgentChat 挂载）。
 *
 * 红线：只用现有响应字段，缺字段如实说缺；不伪造候选池、逐候选 rerank 分数、
 * 模型实际 prompt 或 JSON 解析状态；旧响应/空响应不报错、不编数据。
 */

import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../src/auth', () => ({
  authFetch: vi.fn(async () => ({
    ok: true,
    status: 200,
    json: async () => ({
      configured: false,
      key_set: false,
      server_default: false,
      providers: [],
      tier_models: {},
      model: '',
      tier: 'standard',
    }),
  })),
}))

import AgentChat from '../src/components/AgentChat.vue'
import AskDiagnostics from '../src/components/AskDiagnostics.vue'
import {
  composeContextText,
  normalizeCandidate,
  normalizeDiagnostics,
  normalizeStages,
  stageLabel,
} from '../src/askDiagnostics'
import { agentMessages } from '../src/stores/useAgent'

const FULL_TURN = {
  role: 'assistant',
  done: true,
  text: '答案正文',
  question: '文中 AIGC 这一缩写是什么含义？',
  mode: 'hybrid',
  sources: ['p0_b1'],
  dropped: ['p9_b9'],
  retrieval: {
    requested: 'auto',
    used: 'hybrid_rerank',
    degraded: false,
    fallback_reason: null,
    error: null,
    generation: 'g2',
    chunker_version: 'weknora-chunker-2.0.0',
    context_expanded: 1,
    embedding_cache: { cache_hits: 5, cache_misses: 0, query_embed_calls: 1 },
    stages: [
      { name: 'scope', ok: true, n_in: 1, n_out: 0, ms: 1.2 },
      { name: 'fts', ok: true, n_in: 0, n_out: 12, ms: 3.4 },
      {
        name: 'dense',
        ok: true,
        n_in: 40,
        n_out: 30,
        ms: 8.5,
        cache_hits: 5,
        cache_misses: 0,
        query_embed_calls: 1,
      },
      { name: 'rrf', ok: true, n_in: 42, n_out: 8, ms: 0.4 },
      { name: 'rerank', ok: true, n_in: 42, n_out: 8, ms: 120.5 },
      { name: 'parent_expand', ok: true, n_in: 8, n_out: 1, ms: 0.2 },
    ],
  },
  chunks: [
    {
      chunk_key: 'chk2:7:g2:paragraph:1:1:aaaa',
      legacy_block_id: 'p0_b1',
      chunk_type: 'paragraph',
      page: 1,
      heading_path: ['1 Introduction'],
      flags: ['edited'],
      evidence_status: 'verified_text',
      revision: 2,
      generation: 'g2',
      text: 'AIGC means AI generated content.',
      parent_text: 'AIGC means AI generated content. More context here.',
      parent_truncated: false,
    },
    {
      chunk_key: 'chk2:7:g2:table:2:2:bbbb',
      legacy_block_id: 'p1_b2',
      chunk_type: 'table',
      page: 2,
      table_number: 'E.5',
      protected_kinds: ['table'],
      evidence_status: 'unverified',
      text: 'A B 1 2',
      markdown: '| A | B |',
    },
  ],
  evidence: [],
  verification: {
    status: 'table_match',
    requested_tables: ['E.5'],
    cited_tables: ['E.5'],
    matched_body_tables: ['E.5'],
  },
  answerStatus: 'unverified',
  error: '',
  steps: [],
}

beforeEach(() => {
  agentMessages.value.length = 0
})

describe('askDiagnostics 纯函数：现有字段映射', () => {
  it('完整 turn：query/检索/阶段/候选/重排/上下文/来源/JSON/错误都按现有字段映射', () => {
    const view = normalizeDiagnostics(FULL_TURN)
    expect(view.hasAny).toBe(true)
    expect(view.query).toBe('文中 AIGC 这一缩写是什么含义？')
    expect(view.retrieval).toMatchObject({
      present: true,
      requested: 'auto',
      used: 'hybrid_rerank',
      usedLabel: '混合检索（重排）',
      degraded: false,
      generation: 'g2',
      chunkerVersion: 'weknora-chunker-2.0.0',
      contextExpanded: 1,
    })
    expect(view.stages.map((s) => s.name)).toEqual([
      'scope',
      'fts',
      'dense',
      'rrf',
      'rerank',
      'parent_expand',
    ])
    const dense = view.stages.find((s) => s.name === 'dense')
    expect(dense.label).toBe('向量检索（Dense）')
    expect(dense.extras.map((e) => e.key)).toEqual([
      'cache_hits',
      'cache_misses',
      'query_embed_calls',
    ])
    expect(view.rerank).toMatchObject({
      available: true,
      ok: true,
      nIn: 42,
      nOut: 8,
      ms: 120.5,
      hasCandidateScores: false,
    })
    expect(view.rerank.note).toContain('未暴露逐候选重排分数')
    expect(view.candidateSource).toBe('chunks')
    expect(view.candidates).toHaveLength(2)
    expect(view.candidates[0]).toMatchObject({
      rank: 1,
      sourceId: 'p0_b1',
      chunkKey: 'chk2:7:g2:paragraph:1:1:aaaa',
      chunkType: 'paragraph',
      page: 1,
      evidenceStatusLabel: '已核验（文字）',
      revision: 2,
      generation: 'g2',
      hasContext: true,
    })
    expect(view.candidates[0].contextText).toBe(
      'AIGC means AI generated content. More context here.',
    )
    expect(view.candidates[1]).toMatchObject({
      rank: 2,
      sourceId: 'p1_b2',
      chunkType: 'table',
      tableNumber: 'E.5',
      protectedKinds: ['table'],
    })
    expect(view.context.source).toBe('reconstructed')
    expect(view.context.totalChars).toBeGreaterThan(0)
    expect(view.context.note).toContain('重建预览')
    expect(view.context.note).toContain('不等于模型实际收到的完整 prompt')
    expect(view.sourceIds.verified).toEqual(['p0_b1'])
    expect(view.sourceIds.dropped).toEqual(['p9_b9'])
    expect(view.sourceIds.candidateSourceIds).toEqual(['p0_b1', 'p1_b2'])
    expect(view.json.verificationText).toBe('表格引用已核验（table_match）')
    expect(view.json.answerStatus).toBe('unverified')
    expect(view.json.jsonStatusText).toContain('未返回')
    expect(view.errors).toEqual([])
  })

  it('composeContextText 与契约 §16.2 同口径：空 parent / 包含 / 拼接', () => {
    expect(composeContextText({ text: 'base' })).toBe('base')
    expect(
      composeContextText({ text: 'base', parent_text: 'parent base tail' }),
    ).toBe('parent base tail')
    expect(composeContextText({ text: 'base', parent_text: 'extra' })).toBe(
      'base\nextra',
    )
    expect(composeContextText({ text: '  ', parent_text: 'only parent' })).toBe(
      'only parent',
    )
  })

  it('阶段未知名称原样显示、失败阶段/降级/工具失败/引用 mismatch 都进错误列表', () => {
    expect(stageLabel('custom_stage')).toBe('custom_stage')
    const view = normalizeDiagnostics({
      question: 'q',
      error: '模型调用失败',
      retrieval: {
        used: 'fts',
        degraded: true,
        fallback_reason: 'rerank_unavailable',
        error: 'retrieval_boom',
        stages: [
          { name: 'rerank', ok: false, n_in: 4, n_out: 0, ms: 1 },
          { name: 'custom_stage', ok: true, n_in: 1, n_out: 1, ms: 0.1 },
        ],
      },
      verification: { status: 'table_mismatch' },
      steps: [
        { kind: 'tool_result', name: 'search_library', ok: false, excerpt: '工具炸了' },
      ],
    })
    expect(view.stages[1].label).toBe('custom_stage')
    const labels = view.errors.map((e) => e.label)
    expect(labels).toContain('请求 / 模型错误')
    expect(labels).toContain('检索错误')
    expect(labels).toContain('检索降级原因')
    expect(labels).toContain('阶段失败：重排（Rerank）')
    expect(labels).toContain('引用校验未通过')
    expect(labels).toContain('工具失败：search_library')
    expect(view.errors.find((e) => e.label === '检索降级原因').message).toContain(
      'rerank_unavailable',
    )
  })

  it('旧/空响应不编造：缺 stages/候选/上下文/来源时如实给空与说明', () => {
    const empty = normalizeDiagnostics({})
    expect(empty.hasAny).toBe(false)
    expect(empty.candidates).toEqual([])
    expect(empty.stages).toEqual([])
    expect(empty.rerank.available).toBe(false)
    expect(empty.rerank.note).toContain('未返回 rerank 阶段')
    expect(empty.context.source).toBe('none')
    expect(empty.context.note).toContain('无法展示最终上下文')
    expect(empty.json.verificationText).toBe('未返回')
    expect(empty.json.jsonStatusText).toContain('未返回')

    const legacy = normalizeDiagnostics({
      question: '旧问题',
      sources: ['p0_b1'],
      mode: 'fts',
    })
    expect(legacy.hasAny).toBe(true)
    expect(legacy.candidateSource).toBe('none')
    expect(legacy.candidates).toEqual([])
    expect(legacy.sourceIds.verified).toEqual(['p0_b1'])
    expect(legacy.retrieval.present).toBe(false)
  })

  it('evidence[] 兜底：无 chunks 时用 evidence，但没有 text 不伪造上下文', () => {
    const view = normalizeDiagnostics({
      question: 'q',
      evidence: [
        {
          block_id: 'p0_b3',
          chunk_key: 'chk:1',
          chunk_type: 'caption',
          page: 1,
          evidence_status: 'unverified',
        },
      ],
    })
    expect(view.candidateSource).toBe('evidence')
    expect(view.candidates).toHaveLength(1)
    expect(view.candidates[0].sourceId).toBe('p0_b3')
    expect(view.candidates[0].hasText).toBe(false)
    expect(view.candidates[0].hasContext).toBe(false)
    expect(view.context.source).toBe('none')
    expect(view.context.items).toEqual([])
  })

  it('候选逐条 scores/ranks 仅在响应确实给出时才展示（当前缺省不伪造）', () => {
    const plain = normalizeCandidate({ chunk_key: 'k', text: 't' }, 0)
    expect(plain.scores).toEqual({})
    expect(plain.ranks).toEqual({})
    const withScores = normalizeDiagnostics({
      retrieval: {
        used: 'hybrid_rerank',
        stages: [{ name: 'rerank', ok: true, n_in: 2, n_out: 1, ms: 5 }],
      },
      chunks: [
        {
          chunk_key: 'k1',
          legacy_block_id: 'p0_b1',
          text: 't',
          scores: { rerank: 0.91, fts: -2.1 },
          ranks: { rerank: 1 },
        },
      ],
    })
    expect(withScores.rerank.hasCandidateScores).toBe(true)
    expect(withScores.rerank.hasCandidateRanks).toBe(true)
    expect(withScores.candidates[0].scores).toEqual({ rerank: 0.91, fts: -2.1 })
    expect(withScores.candidates[0].ranks).toEqual({ rerank: 1 })
  })

  it('未来字段兼容：context 返回时优先用返回上下文；json_status 返回时展示', () => {
    const view = normalizeDiagnostics({
      question: 'q',
      retrieval: { used: 'chunk_hybrid_rerank' },
      context: {
        items: [{ source_id: 'p0_b1', text: 'exact context', truncated: false }],
        total_chars: 13,
      },
      json_status: { status: 'repaired', repaired: true, error: null },
    })
    expect(view.context.source).toBe('returned')
    expect(view.context.items[0].text).toBe('exact context')
    expect(view.context.totalChars).toBe(13)
    expect(view.json.jsonStatusText).toContain('repaired')
    expect(view.json.jsonStatus.repaired).toBe(true)
  })

  it('normalizeStages 忽略坏项、缺数字不编造、dual_compare 附加字段可读', () => {
    const stages = normalizeStages({
      stages: [
        null,
        { name: 'rerank', ok: false },
        {
          name: 'dual_compare',
          ok: true,
          n_in: 3,
          n_out: 3,
          ms: 2,
          legacy_used: 'hybrid_rerank',
          chunks_degraded: false,
          overlap_keys: ['a', 'b'],
        },
      ],
    })
    expect(stages).toHaveLength(2)
    expect(stages[0]).toMatchObject({
      name: 'rerank',
      ok: false,
      nIn: null,
      nOut: null,
      ms: null,
    })
    expect(stages[1].label).toContain('dual_compare')
    const extras = Object.fromEntries(stages[1].extras.map((e) => [e.key, e.value]))
    expect(extras.legacy_used).toBe('hybrid_rerank')
    expect(extras.chunks_degraded).toBe('否')
    expect(extras.overlap_keys).toBe('a、b')
  })
})

describe('AskDiagnostics 组件', () => {
  it('默认折叠，展开后展示查询/阶段/重排/候选/上下文/来源/JSON/错误', async () => {
    const wrapper = mount(AskDiagnostics, { props: { turn: FULL_TURN } })
    const details = wrapper.find('[data-role="ask-diagnostics"]')
    expect(details.exists()).toBe(true)
    expect(details.element.tagName).toBe('DETAILS')
    expect(details.attributes('open')).toBeUndefined()

    await wrapper.find('[data-role="ask-diagnostics-summary"]').trigger('click')
    expect(wrapper.find('[data-role="diag-query-text"]').text()).toBe(
      '文中 AIGC 这一缩写是什么含义？',
    )
    expect(wrapper.find('[data-role="diag-mode"]').text()).toBe('hybrid_rerank')
    expect(wrapper.find('[data-role="diag-requested"]').text()).toContain('auto')
    expect(wrapper.find('[data-role="diag-generation"]').text()).toContain('g2')
    expect(wrapper.findAll('[data-role="diag-stage"]')).toHaveLength(6)
    expect(wrapper.find('[data-role="diag-rerank"]').text()).toContain('42 → 8')
    expect(wrapper.find('[data-role="diag-rerank"]').text()).toContain('未暴露逐候选重排分数')
    expect(wrapper.findAll('[data-role="diag-candidate"]')).toHaveLength(2)
    expect(wrapper.findAll('[data-role="diag-candidate-source"]').map((n) => n.text())).toEqual([
      'p0_b1',
      'p1_b2',
    ])
    expect(wrapper.findAll('[data-role="diag-candidate-context"]')).toHaveLength(2)
    expect(wrapper.find('[data-role="diag-candidate-context"]').text()).toContain(
      'More context here.',
    )
    expect(wrapper.findAll('[data-role="diag-candidate-context"]')[1].text()).toContain(
      'A B 1 2',
    )
    expect(wrapper.find('[data-role="diag-verified-sources"]').text()).toContain('p0_b1')
    expect(wrapper.find('[data-role="diag-dropped-sources"]').text()).toContain('p9_b9')
    expect(wrapper.find('[data-role="diag-verification"]').text()).toContain(
      '表格引用已核验',
    )
    expect(wrapper.find('[data-role="diag-json-status"]').text()).toContain('未返回')
    expect(wrapper.find('[data-role="diag-no-errors"]').exists()).toBe(true)
  })

  it('有错误时逐条展示；空诊断显示诚实空态', async () => {
    const wrapper = mount(AskDiagnostics, {
      props: {
        turn: {
          question: 'q',
          error: '模型超时',
          retrieval: {
            used: 'fts',
            degraded: true,
            fallback_reason: 'embedding_timeout',
            stages: [{ name: 'dense', ok: false, n_in: 2, n_out: 0, ms: 1 }],
          },
        },
      },
    })
    const errors = wrapper.findAll('[data-role="diag-error"]')
    expect(errors.length).toBeGreaterThanOrEqual(3)
    expect(wrapper.find('[data-role="diag-errors"]').text()).toContain('模型超时')
    expect(wrapper.find('[data-role="diag-errors"]').text()).toContain('embedding_timeout')

    const empty = mount(AskDiagnostics, { props: { turn: { role: 'assistant' } } })
    expect(empty.find('[data-role="diag-empty"]').text()).toContain('没有返回诊断字段')
  })

  it('无 stages/无候选时给出明确缺失提示，不编造', async () => {
    const wrapper = mount(AskDiagnostics, {
      props: { turn: { question: 'q', sources: ['p0_b1'], mode: 'fts' } },
    })
    expect(wrapper.find('[data-role="diag-stages-empty"]').text()).toContain(
      '未返回 retrieval.stages',
    )
    expect(wrapper.find('[data-role="diag-rerank"]').text()).toContain('未返回 rerank 阶段')
    expect(wrapper.find('[data-role="diag-candidates-empty"]').text()).toContain(
      '未返回 chunks[] / evidence[]',
    )
    expect(wrapper.find('[data-role="diag-context-note"]').text()).toContain(
      '无法展示最终上下文',
    )
    expect(wrapper.find('[data-role="diag-verified-sources"]').text()).toContain('p0_b1')
  })
})

describe('AgentChat 集成：诊断默认折叠不抢主线', () => {
  it('助手轮次挂载 AskDiagnostics，既有答案/阶段1状态不受影响', async () => {
    agentMessages.value.push({
      role: 'user',
      text: FULL_TURN.question,
    })
    agentMessages.value.push({
      ...FULL_TURN,
      id: 1,
      thinking: '',
      steps: [],
      usage: null,
      elapsedMs: 12,
      model: 'deepseek-chat',
    })
    const wrapper = mount(AgentChat, { props: { scope: { task_id: 7 } } })
    await flushPromises()
    expect(wrapper.find('.agent-bubble.answer').text()).toContain('答案正文')
    // 第二轮：诊断入口收进「技术详情」，默认主回答区不显示诊断块
    expect(wrapper.find('[data-role="ask-diagnostics"]').exists()).toBe(false)
    await wrapper.find('.agent-detail-toggle').trigger('click')
    expect(wrapper.find('[data-role="ask-diagnostics"]').exists()).toBe(true)
    expect(wrapper.find('[data-role="ask-diagnostics"]').attributes('open')).toBeUndefined()
    expect(wrapper.text()).toContain('诊断信息 · 查询 / 候选 / 重排 / 上下文 / 出处 / 错误')
    // 展开后可看到现有字段渲染
    await wrapper.find('[data-role="ask-diagnostics-summary"]').trigger('click')
    expect(wrapper.find('[data-role="diag-candidate"]').exists()).toBe(true)
  })

  it('错误轮次也展示诊断（含错误信息），不把诊断当答案正文', async () => {
    agentMessages.value.push({
      role: 'assistant',
      text: '',
      question: 'q',
      error: '模型调用失败',
      done: false,
      steps: [],
      sources: [],
      dropped: [],
    })
    const wrapper = mount(AgentChat, { props: { scope: {} } })
    await flushPromises()
    expect(wrapper.find('.agent-error').text()).toContain('模型调用失败')
    expect(wrapper.find('[data-role="ask-diagnostics"]').exists()).toBe(true)
    expect(wrapper.find('[data-role="diag-errors"]').text()).toContain('模型调用失败')
    expect(wrapper.find('.agent-bubble.answer').exists()).toBe(false)
  })
})
