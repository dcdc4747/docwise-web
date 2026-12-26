/**
 * W1 阅读 + 块管理守卫（frontend-upgrade-plan.md §5 F-01/02/07/08/09/10/14/17）。
 */
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../src/auth', () => ({
  authFetch: vi.fn(),
  urlWithTicket: (url) => url,
}))

import { authFetch } from '../src/auth'
import ChunkAdminPanel from '../src/components/ChunkAdminPanel.vue'
import WeKnoraView from '../src/views/WeKnoraView.vue'
import {
  clearReaderContext,
  readReaderContext,
  rememberReaderContext,
} from '../src/upgradeContext'
import { NETWORK_TEXT, SERVER_TEXT } from '../src/userError'
import * as reader from '../src/stores/useReader'

const readSrc = (rel) => readFileSync(resolve(process.cwd(), rel), 'utf8')
const css = readSrc('src/upgrade.css')
const blanked = css.replace(/\/\*[\s\S]*?\*\//g, (m) => ' '.repeat(m.length))

function ok(body, status = 200) {
  return { ok: true, status, json: async () => body }
}
function fail(body, status) {
  return { ok: false, status, json: async () => body }
}

beforeEach(() => {
  authFetch.mockReset()
  clearReaderContext()
})
afterEach(() => {
  clearReaderContext()
  vi.unstubAllGlobals()
})

describe('W1：右栏裁切与分隔条（F-01 / F-02）', () => {
  it('只有当前激活页签是问答时才锁右栏滚动；其余页签可滚有内边距', () => {
    expect(blanked).toContain('.dw .tabbody:has(> .tabpane.on .agent-pane)')
    expect(blanked).toContain('.dw .tabbody:has(.agent-pane) {')
    const baseAt = blanked.indexOf('.dw .tabbody:has(.agent-pane) {')
    const baseBody = css.slice(blanked.indexOf('{', baseAt) + 1, blanked.indexOf('}', baseAt))
    expect(baseBody).toMatch(/overflow:\s*auto/)
    expect(baseBody).toMatch(/padding:\s*14px/)
    const activeAt = blanked.indexOf('.dw .tabbody:has(> .tabpane.on .agent-pane)')
    const activeBody = css.slice(blanked.indexOf('{', activeAt) + 1, blanked.indexOf('}', activeAt))
    expect(activeBody).toMatch(/overflow:\s*hidden/)
    expect(blanked).toContain(':not(:has(.agent-pane))')
  })

  it('1024–1099 抽屉档隐藏无效分隔条', () => {
    const at = blanked.indexOf('@media (min-width: 1024px) and (max-width: 1099px)')
    expect(at).toBeGreaterThan(-1)
    const block = blanked.slice(at)
    expect(block).toMatch(/\.dw \.reader-body > \.splitter\s*\{[^}]*display:\s*none/)
  })

  it('ReadView 恢复/缩放时按视口 clamp 助手宽度，并监听 resize', () => {
    const read = readSrc('src/views/ReadView.vue')
    expect(read).toContain('onAssistResize')
    expect(read).toContain("window.addEventListener('resize', onAssistResize)")
    expect(read).toContain("window.removeEventListener('resize', onAssistResize)")
    // 旧算法只扣 640、不扣左栏
    expect(read).not.toContain('window.innerWidth - 640')
    expect(read).toContain('viewport - railW - 520')
  })
})

describe('W1：块管理上下文（F-07 / F-08）', () => {
  it('upgradeContext 读写清：非法 taskId 不记、损坏值返回 null', () => {
    expect(readReaderContext()).toBeNull()
    rememberReaderContext({ taskId: 0, filename: 'x' })
    expect(readReaderContext()).toBeNull()
    rememberReaderContext({ taskId: 12, filename: 'paper.pdf' })
    expect(readReaderContext()).toEqual({ taskId: 12, filename: 'paper.pdf', from: 'read' })
    clearReaderContext()
    expect(readReaderContext()).toBeNull()
    sessionStorage.setItem('docwise_upgrade_ctx', '{broken')
    expect(readReaderContext()).toBeNull()
  })

  it('阅读页点「块管理」前先记上下文，再 navigate(weknora)', () => {
    const read = readSrc('src/views/ReadView.vue')
    const at = read.indexOf('function goWeKnora')
    expect(at).toBeGreaterThan(-1)
    const body = read.slice(at, at + 400)
    expect(body.indexOf('rememberReaderContext')).toBeGreaterThan(-1)
    expect(body.indexOf('rememberReaderContext')).toBeLessThan(body.indexOf("navigate('weknora')"))
  })

  it('带上下文进块管理：自动带入文档编号、回显文献名；返回回原阅读页', async () => {
    rememberReaderContext({ taskId: 7, filename: 'paper.pdf' })
    authFetch.mockImplementation(async (url) => {
      if (url.startsWith('/api/chunks?')) {
        return ok({ items: [], next_cursor: null, generation: 'g2' })
      }
      if (url.startsWith('/api/vision/ingest-jobs')) return ok({ items: [], next_cursor: null })
      return fail({ detail: '未预期' }, 500)
    })
    window.history.replaceState(null, '', '#/weknora')
    const wrapper = mount(WeKnoraView)
    await flushPromises()
    expect(wrapper.find('[data-role="wk-current-document"]').text()).toContain('paper.pdf')
    expect(wrapper.find('[data-role="wk-current-document"]').text()).toContain('7')
    expect(authFetch.mock.calls.some(([url]) => url.startsWith('/api/chunks?document_id=7'))).toBe(
      true,
    )
    await wrapper.find('[data-role="wk-back"]').trigger('click')
    expect(window.location.hash).toBe('#/read/7')
  })

  it('没有上下文时：不自动请求、返回仍回库页', async () => {
    window.history.replaceState(null, '', '#/weknora')
    const wrapper = mount(WeKnoraView)
    await flushPromises()
    expect(authFetch).not.toHaveBeenCalled()
    expect(wrapper.find('[data-role="wk-back"]').text()).toContain('我的论文')
    await wrapper.find('[data-role="wk-back"]').trigger('click')
    expect(window.location.hash).toBe('#/')
  })
})

describe('W1：块列表计数与空态文案（F-09）', () => {
  const CHUNK = {
    document_id: 7,
    chunk_key: 'chk2:7:g2:paragraph:1:1:aaaa1111',
    chunk_type: 'paragraph',
    page: 1,
    ordinal: 1,
    text: '原始段落',
    markdown: '原始段落',
    revision: 1,
    status: 'active',
    locked: false,
    index_state: 'fresh',
  }

  it('「本页 N 块」+ 还有下一页 / 已到末页，不再把本页说成总数', async () => {
    authFetch.mockImplementation(async (url) => {
      if (url.startsWith('/api/chunks?')) {
        return ok({ items: [CHUNK, { ...CHUNK, chunk_key: 'k2' }], next_cursor: 'c2', generation: 'g2' })
      }
      return ok({ items: [] })
    })
    const wrapper = mount(ChunkAdminPanel, { props: { documentId: 7 } })
    await flushPromises()
    const count = wrapper.find('[data-role="chunk-count"]').text().replace(/\s+/g, ' ')
    expect(count).toContain('本页 2 块')
    expect(count).toContain('还有下一页')
    expect(count).not.toContain('共 2 块')
    // 未选文档提示里的按钮名与页面实际按钮一致
    const panel = mount(ChunkAdminPanel, { props: { documentId: '' } })
    expect(panel.find('[data-role="chunk-need-document"]').text()).toContain('应用文档编号')
    expect(panel.text()).not.toContain('点「加载」')
  })
})

describe('W1：目录计数与页码口径（F-10 / F-14）', () => {
  it('目录只计可跳转条目，并单独说明不可跳条目', () => {
    const read = readSrc('src/views/ReadView.vue')
    expect(read).toContain('tocJumpCount')
    expect(read).toContain('tocDeadCount')
    expect(read).not.toContain('目录 · {{ tocItems.length }} 节')
    expect(read).toContain('pageLabel(item.page === null')
    // 不再用 `第 ${item.page + 1} 页` 裸拼
    expect(read).not.toMatch(/item\.page\s*\+\s*1\s*\}\}\s*页/)
  })

  it('ChunkAdminPanel 页码走 pageLabel，缺页码不出现「? 页 / null 页」', () => {
    const src = readSrc('src/components/ChunkAdminPanel.vue')
    expect(src).toContain('pageLabel(item.page)')
    expect(src).toContain('pageLabel(detail.page)')
    expect(src).not.toContain('第 {{ item.page')
  })
})

describe('W1：错误人话接入（F-16 / F-17）', () => {
  it('fetchTaskDetail：500 空体 → 服务暂时不可用；网络断 → 网络连接中断', async () => {
    reader.taskDetailError.value = ''
    authFetch.mockResolvedValueOnce(fail({}, 500))
    expect(await reader.fetchTaskDetail(3)).toBeNull()
    expect(reader.taskDetailError.value).toBe(SERVER_TEXT)

    authFetch.mockRejectedValueOnce(new TypeError('Failed to fetch'))
    expect(await reader.fetchTaskDetail(3)).toBeNull()
    expect(reader.taskDetailError.value).toBe(NETWORK_TEXT)
  })

  it('loadUnderstanding：500 → 人话，不出现 HTTP 500', async () => {
    authFetch.mockResolvedValueOnce(fail({}, 500))
    await reader.loadUnderstanding(3)
    expect(reader.understandingStatus.value).toBe('failed')
    expect(reader.understandingError.value).toBe(SERVER_TEXT)
    expect(reader.understandingError.value).not.toContain('HTTP')
  })

  it('saveBlockEdit：500 空体 → 没存上 + 人话 + 还是原来那一版', async () => {
    reader.currentTask.value = { id: 3, filename: 'x.pdf' }
    reader.blocks.value = [{ block_id: 'p0_b1', text: 'a', translated: '旧译文' }]
    reader.editedBlockIds.value = new Set()
    authFetch.mockResolvedValueOnce(fail({}, 500))
    const failure = await reader.saveBlockEdit('p0_b1', '新译文')
    expect(failure).toContain('没存上')
    expect(failure).toContain(SERVER_TEXT)
    expect(failure).not.toContain('HTTP')
    expect(reader.blocks.value[0].translated).toBe('旧译文')
  })

  it('weknoraText.errorText：5xx 不直出原文；4xx 给中文且不附英文错误码', async () => {
    const { errorText } = await import('../src/weknoraText')
    expect(errorText({ status: 500, errorCode: 'internal_error', detail: 'Internal Server Error' })).toBe(
      SERVER_TEXT,
    )
    const msg = errorText({
      status: 409,
      errorCode: 'revision_conflict',
      detail: '修订号已变化，请刷新后重试',
    })
    expect(msg).toContain('修订号已变化')
    expect(msg).not.toContain('revision_conflict')
  })
})
