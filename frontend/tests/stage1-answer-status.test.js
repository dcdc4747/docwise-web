/**
 * 阶段1 证据/降级状态组件测试（D5）：展示证据来源、页码、状态、检索降级、拒答/不可用区分。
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
import Stage1AnswerStatus from '../src/components/Stage1AnswerStatus.vue'
import { agentMessages } from '../src/stores/useAgent'

describe('Stage1AnswerStatus（证据状态 / 页码 / 降级）', () => {
  it('未核验出处：显示页码与「未核验」，不显示成已核验', () => {
    const wrapper = mount(Stage1AnswerStatus, {
      props: { turn: { text: '答案', sources: ['p2_b4'], done: true } },
    })
    expect(wrapper.find('.st1-status-label').text()).toBe('有出处 · 未核验')
    expect(wrapper.find('.st1-answer').attributes('data-answer-kind')).toBe('unverified')
    const item = wrapper.find('.st1-evidence-item')
    expect(item.attributes('data-status')).toBe('unverified')
    expect(item.text()).toContain('第 3 页')
    expect(item.text()).toContain('未核验')
  })

  it('后端给 verified 证据状态才显示「已核验证据」并带来源', () => {
    const wrapper = mount(Stage1AnswerStatus, {
      props: {
        turn: {
          text: '答案',
          done: true,
          sources: ['p0_b1'],
          evidence: [
            {
              block_id: 'p0_b1',
              page: 1,
              evidence_status: 'verified_text',
              source: 'text-layer',
            },
          ],
        },
      },
    })
    expect(wrapper.find('.st1-status-label').text()).toBe('已核验证据')
    expect(wrapper.find('.st1-evidence-item').attributes('data-status')).toBe('verified_text')
    expect(wrapper.find('.st1-evidence-item').text()).toContain('文字层')
  })

  it('扫描件（textSource=ocr）的出处按 OCR 未核验展示', () => {
    const wrapper = mount(Stage1AnswerStatus, {
      props: {
        turn: { text: '答案', sources: ['p1_b2'], done: true },
        textSource: 'ocr',
      },
    })
    const item = wrapper.find('.st1-evidence-item')
    expect(item.attributes('data-status')).toBe('ocr_unverified')
    expect(item.text()).toContain('OCR 未核验')
    expect(item.text()).toContain('OCR')
  })

  it('冲突证据 / 视觉补读状态有独立标记', () => {
    const conflict = mount(Stage1AnswerStatus, {
      props: {
        turn: {
          text: '答案',
          done: true,
          sources: ['p0_b1', 'p0_b2'],
          evidence: [
            { block_id: 'p0_b1', evidence_status: 'conflict' },
            { block_id: 'p0_b2', evidence_status: 'visual_only', source: 'vision' },
          ],
        },
      },
    })
    expect(conflict.find('.st1-status-label').text()).toBe('证据存在冲突')
    const statuses = conflict.findAll('.st1-evidence-item').map((el) => el.attributes('data-status'))
    expect(statuses).toEqual(['conflict', 'visual_only'])
    expect(conflict.text()).toContain('仅视觉补读')

  })

  it('无依据拒答与服务不可用文案区分', () => {
    const refused = mount(Stage1AnswerStatus, {
      props: { turn: { text: '文本中没有相关信息。', sources: [], done: true } },
    })
    expect(refused.find('.st1-answer').attributes('data-answer-kind')).toBe('refused')
    expect(refused.find('.st1-status-label').text()).toBe('无依据拒答')
    expect(refused.text()).toContain('不是服务不可用')

    const down = mount(Stage1AnswerStatus, {
      props: { turn: { text: '', sources: [], error: '模型服务限流了' } },
    })
    expect(down.find('.st1-answer').attributes('data-answer-kind')).toBe('unavailable')
    expect(down.find('.st1-status-label').text()).toBe('服务不可用')
    expect(down.text()).toContain('不是「无依据拒答」')
  })

  it('检索降级时显示降级提示（含原因），不展示内部原始分', () => {
    const wrapper = mount(Stage1AnswerStatus, {
      props: {
        turn: {
          text: '答案',
          sources: ['p0_b1'],
          done: true,
          mode: 'fts',
          retrieval: {
            requested: 'auto',
            used: 'fts',
            degraded: true,
            fallback_reason: 'embedding_unavailable',
            scores: { rerank: 0.987, dense: 0.81 },
          },
        },
      },
    })
    const banner = wrapper.find('[data-role="retrieval-degraded"]')
    expect(banner.exists()).toBe(true)
    expect(banner.text()).toContain('检索已降级')
    expect(banner.text()).toContain('FTS5')
    expect(banner.text()).toContain('嵌入服务不可用')
    expect(wrapper.text()).not.toContain('0.987')
  })

  it('正常混合检索不显示降级，也不把答案吹成已核验', () => {
    const wrapper = mount(Stage1AnswerStatus, {
      props: {
        turn: {
          text: '答案',
          sources: ['p0_b1'],
          done: true,
          mode: 'hybrid',
          retrieval: { requested: 'auto', used: 'hybrid_rerank', degraded: false },
        },
      },
    })
    expect(wrapper.find('[data-role="retrieval-degraded"]').exists()).toBe(false)
    expect(wrapper.find('.st1-status-label').text()).toBe('有出处 · 未核验')
  })

  it('页码解析不出写「页码待定」，不裸露块编号', () => {
    const wrapper = mount(Stage1AnswerStatus, {
      props: { turn: { text: '答案', sources: ['odd-block'], done: true } },
    })
    expect(wrapper.find('.st1-evidence-page').text()).toBe('页码待定')
    expect(wrapper.text()).not.toContain('odd-block')
  })
})

describe('AgentChat 集成阶段1展示态', () => {
  beforeEach(() => {
    agentMessages.value.length = 0
  })

  it('收尾后的回答渲染证据状态与降级提示', async () => {
    agentMessages.value.push({
      role: 'assistant',
      text: '库里有 2 篇相关文献。',
      thinking: '',
      steps: [],
      sources: ['p0_b3'],
      dropped: [],
      usage: null,
      error: '',
      done: true,
      mode: 'fts',
      retrieval: { used: 'fts', degraded: true, fallback_reason: 'embedding_timeout' },
      evidence: [],
      answerStatus: '',
    })
    const wrapper = mount(AgentChat, { props: { scope: { task_id: 1 }, textSource: 'text-layer' } })
    await flushPromises()
    expect(wrapper.find('.st1-answer').exists()).toBe(true)
    expect(wrapper.find('.st1-status-label').text()).toBe('有出处 · 未核验')
    expect(wrapper.find('[data-role="retrieval-degraded"]').text()).toContain('嵌入服务超时')
  })

  it('出错的一轮标「服务不可用」而不是无依据拒答', async () => {
    agentMessages.value.push({
      role: 'assistant',
      text: '',
      thinking: '',
      steps: [],
      sources: [],
      dropped: [],
      usage: null,
      error: '模型服务限流了，等一会再试。',
      done: false,
    })
    const wrapper = mount(AgentChat, { props: { scope: { task_id: 1 } } })
    await flushPromises()
    expect(wrapper.find('.agent-error').exists()).toBe(true)
    expect(wrapper.find('.st1-answer').attributes('data-answer-kind')).toBe('unavailable')
    expect(wrapper.find('.st1-status-label').text()).toBe('服务不可用')
  })
})
