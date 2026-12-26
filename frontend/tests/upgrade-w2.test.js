/**
 * W2 问答 + 证据守卫（frontend-upgrade-plan.md §5 F-14/15/16/18/20）。
 */
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../src/auth', () => ({ authFetch: vi.fn() }))

import { authFetch } from '../src/auth'
import AgentChat from '../src/components/AgentChat.vue'
import {
  agentMessages,
  newThread,
  sendAgentStream,
} from '../src/stores/useAgent'
import { SERVER_TEXT } from '../src/userError'

const readSrc = (rel) => readFileSync(resolve(process.cwd(), rel), 'utf8')

const CONFIG = {
  configured: false,
  key_set: false,
  server_default: false,
  providers: [{ id: 'deepseek', name: 'DeepSeek', base_url: 'https://api.deepseek.com/v1' }],
  tier_models: { deepseek: { standard: 'deepseek-chat' } },
  model: '',
  tier: 'standard',
}

function ok(body) {
  return { ok: true, status: 200, json: async () => body }
}

beforeEach(() => {
  authFetch.mockReset()
  authFetch.mockImplementation(async (url) => {
    if (url.startsWith('/api/agent/config')) return ok(CONFIG)
    if (url.startsWith('/api/agent/scenes')) return ok({ scenes: [] })
    return ok({})
  })
  newThread()
  agentMessages.value.length = 0
})

describe('W2：空态快捷问题真的能发出去（F-20）', () => {
  it('点第一条快捷问题 → 生成用户消息并请求 /api/agent/chat/stream', async () => {
    const wrapper = mount(AgentChat, { props: { scope: { task_id: 9 } } })
    await flushPromises()
    const btn = wrapper.find('.agent-quick button')
    expect(btn.exists()).toBe(true)
    const text = btn.text()
    await btn.trigger('click')
    await flushPromises()
    expect(agentMessages.value.some((m) => m.role === 'user' && m.text === text)).toBe(true)
    expect(authFetch.mock.calls.some(([url]) => url === '/api/agent/chat/stream')).toBe(true)
  })
})

describe('W2：轨迹编号按用户消息计（C-07）', () => {
  it('两轮对话的轨迹标 Q1 / Q2，不再按 messages 下标出现 Q2 / Q4', async () => {
    agentMessages.value.push(
      { role: 'user', text: '问题一' },
      {
        role: 'assistant',
        text: '答一',
        steps: [{ kind: 'tool_call', name: 'search_library', args: {} }],
        sources: [],
        dropped: [],
        done: true,
      },
      { role: 'user', text: '问题二' },
      {
        role: 'assistant',
        text: '答二',
        steps: [{ kind: 'tool_call', name: 'read_blocks', args: {} }],
        sources: [],
        dropped: [],
        done: true,
      },
    )
    const wrapper = mount(AgentChat, { props: { scope: {} } })
    await flushPromises()
    const traceBtn = wrapper.findAll('.agent-views button').find((b) => b.text().includes('轨迹'))
    await traceBtn.trigger('click')
    const heads = wrapper.findAll('.agent-trace-q').map((el) => el.text().replace(/\s+/g, ' '))
    expect(heads[0]).toContain('Q1')
    expect(heads[0]).toContain('问题一')
    expect(heads[1]).toContain('Q2')
    expect(heads[1]).toContain('问题二')
  })
})

describe('W2：thinking-only 不显示「过程 0 步」', () => {
  it('只有思考没有工具调用 → 收起行写「思考过程」', async () => {
    agentMessages.value.push({
      role: 'assistant',
      text: '答',
      thinking: '先想一想…',
      steps: [],
      sources: [],
      dropped: [],
      done: true,
    })
    const wrapper = mount(AgentChat, { props: { scope: {} } })
    await flushPromises()
    const head = wrapper.find('.agent-trace-head')
    expect(head.exists()).toBe(true)
    expect(head.text()).toContain('思考过程')
    expect(head.text()).not.toContain('0 步')
  })
})

describe('W2：useAgent 错误人话化（F-16）', () => {
  it('500 空体 → 服务暂时不可用，不出现 HTTP 500', async () => {
    authFetch.mockImplementation(async (url) => {
      if (url === '/api/agent/chat/stream') {
        return { ok: false, status: 500, json: async () => ({}) }
      }
      return ok(CONFIG)
    })
    await sendAgentStream('问一下', {})
    const turn = agentMessages.value.find((m) => m.role === 'assistant')
    expect(turn.error).toBe(SERVER_TEXT)
    expect(turn.error).not.toContain('HTTP')
  })

  it('网络断（TypeError: Failed to fetch）→ 网络连接中断', async () => {
    authFetch.mockImplementation(async (url) => {
      if (url === '/api/agent/chat/stream') throw new TypeError('Failed to fetch')
      return ok(CONFIG)
    })
    await sendAgentStream('问一下', {})
    const turn = agentMessages.value.find((m) => m.role === 'assistant')
    expect(turn.error).toContain('网络连接中断')
    expect(turn.error).not.toContain('Failed to fetch')
  })
})

describe('W2：诊断面板空 trigger / 页码（F-14 / F-15）', () => {
  it('AskDiagnostics 不再把空 trigger 显示成字面 null；页码走 pageLabel', () => {
    const src = readSrc('src/components/AskDiagnostics.vue')
    expect(src).toContain("trigger || '—'")
    expect(src).not.toContain("trigger || 'null'")
    expect(src).toContain('pageLabel(cand.page)')
    expect(src).not.toContain('第 {{ cand.page }} 页')
  })
})
