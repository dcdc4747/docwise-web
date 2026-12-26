/**
 * W4 文献库 / 个人中心 / 后台守卫（frontend-upgrade-plan.md §5 F-12/13/16/20/21③）。
 */
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import MeView from '../src/views/MeView.vue'
import ReadHomeView from '../src/views/ReadHomeView.vue'
import TagsView from '../src/views/TagsView.vue'
import TrashView from '../src/views/TrashView.vue'
import { historyError, tasks } from '../src/stores/useTasks'
import { resetKnowledge } from '../src/stores/useKnowledge'

const readSrc = (rel) => readFileSync(resolve(process.cwd(), rel), 'utf8')
const css = readSrc('src/upgrade.css')
const blanked = css.replace(/\/\*[\s\S]*?\*\//g, (m) => ' '.repeat(m.length))

const json = (body, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })

const SESSIONS = [
  {
    id: 11,
    user_agent: 'Chrome',
    created_at: '2026-10-18T00:10:00+00:00',
    last_seen_at: '2026-10-18T00:10:00+00:00',
    expires_at: '2026-11-17T00:10:00+00:00',
    current: true,
  },
  {
    id: 12,
    user_agent: 'Safari',
    created_at: '2026-10-17T09:00:00+00:00',
    last_seen_at: '2026-10-17T09:00:00+00:00',
    expires_at: '2026-11-16T09:00:00+00:00',
    current: false,
  },
]

let wrapper = null

beforeEach(() => {
  localStorage.clear()
  localStorage.setItem('docwise_token', 'test-token')
  resetKnowledge()
  historyError.value = ''
  tasks.value = []
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  vi.unstubAllGlobals()
})

describe('W4：个人中心会话计数（F-13）', () => {
  it('吊销一台后「共 N 台」跟着减，不再与表里行数打架；文案注明有效登录会话', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input, init) => {
        const path = String(input).split('?')[0]
        if (path === '/api/auth/me') return json({ id: 1, username: 'demo', role: 'user' })
        if (path === '/api/me/sessions') return json({ items: SESSIONS, total: 2 })
        if (path === '/api/me/storage') return json({ total_bytes: 0, by_kind: {} })
        if (path === '/api/me/ledger') return json({ items: [] })
        if (path === '/api/me/preferences') return json({ prefs: {} })
        if (path === '/api/me/sessions/12' && init && init.method === 'DELETE') return json({})
        return json({})
      }),
    )
    wrapper = mount(MeView)
    await flushPromises()
    // 个人中心改为单模块切换：会话在「账号安全」里
    await wrapper.findAll('.me-nav-item').find((b) => b.text() === '账号安全').trigger('click')
    await flushPromises()
    expect(wrapper.find('.me-sessions-sum').text()).toContain('共 2 台设备在线')
    expect(wrapper.find('.me-sessions-sum').text()).toContain('有效登录会话')
    const rows = wrapper.findAll('.me-sessions tbody tr')
    const other = rows.find((row) => !row.classes().includes('me-this'))
    await other.find('button').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.me-sessions tbody tr')).toHaveLength(1)
    expect(wrapper.find('.me-sessions-sum').text()).toContain('共 1 台设备在线')
  })

  it('会话错误提示与列表并存（不再把整张表替换成一行错误）', () => {
    const src = readSrc('src/views/MeView.vue')
    expect(src).toMatch(/<HonestNote v-if="errors\.sessions"[\s\S]{0,80}<table v-if="sessions\.length"/)
    expect(src).not.toContain('<table v-else-if="sessions.length"')
    expect(src).toContain('暂无记录')
  })
})

describe('W4：文献库计数与空态（F-12）', () => {
  it('只有进行中任务时，网格空态说明「进行中」而不是让用户清一个不存在的筛选（F-12）', () => {
    const src = readSrc('src/views/LibraryView.vue')
    expect(src).toContain('仅有进行中文献')
    expect(src).toContain('activeTasks.length && !hasFilters')
    expect(src).toContain('没有可读文献')
    // 标题总数口径保持既有用例逐字断言的「我的文献 · N 篇」
    expect(src).toContain('`我的文献 · ${n} 篇`')
  })
})

describe('W4：错误态与空态互斥（F-20）', () => {
  it('标签接口失败：显示错误 + 重试，不显示「还没有标签」', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input) => {
        const path = String(input).split('?')[0]
        if (path === '/api/collections') return json({ items: [] })
        if (path === '/api/tags') return json({}, 500)
        if (path === '/api/smart-collections') return json({ items: [] })
        if (path === '/api/me/overview') return json({ tasks: 0, blocks: 0, materials: 0, citations: 0 })
        return json({})
      }),
    )
    wrapper = mount(TagsView)
    await flushPromises()
    const text = wrapper.text()
    expect(text).toContain('标签列表暂时取不到')
    expect(wrapper.find('.kn-retry').exists()).toBe(true)
    expect(text).not.toContain('还没有标签')
  })

  it('回收站接口失败：显示人话错误 + 重试，不显示「回收站是空的」', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => json({}, 500)),
    )
    wrapper = mount(TrashView)
    await flushPromises()
    const text = wrapper.text()
    expect(text).toContain('服务暂时不可用')
    expect(text).not.toContain('HTTP 500')
    expect(wrapper.find('.kn-retry').exists()).toBe(true)
    expect(text).not.toContain('回收站是空的')
  })

  it('读懂页列表失败：显示错误 + 重试，不显示「还没有文献」', async () => {
    historyError.value = '网络连接中断，请检查网络后重试'
    wrapper = mount(ReadHomeView)
    await flushPromises()
    const text = wrapper.text()
    expect(text).toContain('文献列表暂时取不到')
    expect(text).toContain('重试')
    expect(text).not.toContain('还没有文献')
  })

  it('集合页读取 useKnowledge 的加载错误（不再把失败说成「还没有集合」）', () => {
    const src = readSrc('src/views/CollectionsView.vue')
    expect(src).toContain('knowledgeErrors')
    expect(src).toContain('loadError')
    expect(src).toContain('!loadError')
  })

  it('素材库 / 记忆 / 后台：错误与空态互斥并带重试', () => {
    const mats = readSrc('src/views/MaterialsView.vue')
    expect(mats).toContain('!items.length && !materialsError')
    expect(mats).toContain('mats-retry')
    const mem = readSrc('src/views/MemoryView.vue')
    expect(mem).toContain('!termItems.length && !loading && !error')
    expect(mem).toContain('mem-retry')
    const admin = readSrc('src/components/AdminView.vue')
    expect(admin).toContain('admin-retry')
    expect(admin).toContain('!users.length && !error')
  })
})

describe('W4：手机端溢出（F-21③）', () => {
  it('<720 集合行可换行、个人中心数据列收窄', () => {
    const mediaAt = blanked.lastIndexOf('@media (max-width: 719px)')
    expect(mediaAt).toBeGreaterThan(-1)
    const media = blanked.slice(mediaAt)
    expect(media).toMatch(/\.dw \.kn-row\s*\{[^}]*flex-wrap:\s*wrap/)
    expect(media).toMatch(/\.dw \.kn-row-ops\s*\{[^}]*flex-wrap:\s*wrap/)
    expect(media).toMatch(/\.dw \.me-kind\s*\{[^}]*grid-template-columns:\s*minmax\(0,\s*1fr\)/)
  })
})
