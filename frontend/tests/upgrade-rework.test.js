/**
 * 真机逐页验收返工守卫（A0 集成总控）：
 * - P0 块管理：v2 文档库未建时用旧版块只读兜底（数量与详情一致）
 * - P0 PDF：worker 地址是静态字符串，不是 `?url` 导入的模块对象
 * - P1 计数：文献库 12 篇 vs 概览 16 篇 / 待读 16 条 → 前端按列表口径扣掉回收站后重算
 * - P1 外露：个人中心 / 后台不再出现服务器绝对路径、脚本名、SQLite 语句
 * - P2 详情 Esc、筛选单一空态、页签不裁切且吸顶
 */
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import TaskPanels from '../src/components/TaskPanels.vue'
import { loadKnowledge, overview, resetKnowledge, smartCollections } from '../src/stores/useKnowledge'
import { panel } from '../src/stores/useLibrary'
import { pdfWorkerUrl } from '../src/pdfLoader'
import { parseBlockId } from '../src/blockLabel'

const readSrc = (rel) => readFileSync(resolve(process.cwd(), rel), 'utf8')
const json = (status, body) => ({
  ok: status < 400,
  status,
  json: async () => body,
  text: async () => JSON.stringify(body),
})

beforeEach(() => {
  localStorage.clear()
  localStorage.setItem('docwise_token', 'test-token')
  resetKnowledge()
})

afterEach(() => {
  panel.value = null
  vi.unstubAllGlobals()
})

describe('P0 返工：PDF worker 与块管理兜底', () => {
  it('pdf.js workerSrc 是字符串静态地址（不能再是 ?url 导入的模块对象）', () => {
    expect(typeof pdfWorkerUrl()).toBe('string')
    expect(pdfWorkerUrl()).toContain('pdfjs/pdf.worker.min.mjs')
    const src = readSrc('src/pdfLoader.js')
    expect(src).not.toMatch(/import\(['"]pdfjs-dist\/build\/pdf\.worker\.min\.mjs\?url['"]\)/)
    expect(src).toContain('pdfjs.GlobalWorkerOptions.workerSrc = PDF_WORKER_URL')
    const vite = readSrc('vite.config.js')
    expect(vite).toContain('pdfjs/pdf.worker.min.mjs')
  })

  it('块管理：v2 文档库不可用时用旧版块只读兜底，数量与详情同源', () => {
    const wk = readSrc('src/views/WeKnoraView.vue')
    expect(wk).toContain(':legacy-blocks="legacyBlocks"')
    expect(wk).toContain(':legacy-document-id="readerCtx ? String(readerCtx.taskId) : \'\'"')
    expect(wk).toContain('apiJson(`/api/tasks/${readerCtx.taskId}`)')
    const panelSrc = readSrc('src/components/ChunkAdminPanel.vue')
    expect(panelSrc).toContain('data-role="chunk-legacy"')
    expect(panelSrc).toContain('旧版块 {{ legacyCount }} 块（只读）')
    // 只在 document_not_found 且编号吻合时兜底，别的错误/改了编号不串显旧块
    expect(panelSrc).toContain("listErrorCode.value !== 'document_not_found'")
    expect(panelSrc).toContain('wanted === own')
    expect(panelSrc).toContain('与「详情」同源')
    expect(parseBlockId('p0_b0')).toEqual({ page: 0, index: 0 })
  })
})

describe('P1 返工：计数口径（12/16 与待读）', () => {
  it('概览篇数扣掉回收站任务；内置「待读/在读/已读」按列表实际条数重算', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url) => {
        const path = String(url).split('?')[0]
        const query = String(url).split('?')[1] || ''
        if (path.endsWith('/api/collections')) return json(200, { items: [] })
        if (path.endsWith('/api/tags')) return json(200, { items: [] })
        if (path.endsWith('/api/smart-collections')) {
          return json(200, {
            items: [
              { id: 1, name: '待读', builtin: true, count: 16, query: { all: [{ field: 'reading_status', op: 'eq', value: 'todo' }] } },
              { id: 2, name: '在读', builtin: true, count: 0, query: { all: [{ field: 'reading_status', op: 'eq', value: 'reading' }] } },
              { id: 3, name: '在手边', builtin: false, count: 5, query: { all: [{ field: 'tag', op: 'eq', value: 'x' }, { field: 'status', op: 'eq', value: 'completed' }] } },
            ],
          })
        }
        if (path.endsWith('/api/me/overview')) return json(200, { tasks: 16, archived_tasks: 39, blocks: 2834, materials: 7, citations: 6 })
        if (path.endsWith('/api/tasks')) {
          if (query.includes('trashed=true')) {
            return json(200, [1, 2, 3, 4].map((id) => ({ id, deleted_at: '2026-11-16T16:55:44Z' })))
          }
          if (query.includes('reading_status=todo')) {
            return json(200, Array.from({ length: 12 }, (_, i) => ({ id: 100 + i, deleted_at: null })))
          }
          if (query.includes('reading_status=reading')) return json(200, [])
        }
        return json(404, { detail: '没这条' })
      }),
    )
    await loadKnowledge()
    expect(overview.value.tasks).toBe(12)
    const todo = smartCollections.value.find((it) => it.name === '待读')
    expect(todo.count).toBe(12)
    // 复杂规则算不了就保持后端给的原值，不瞎改
    const custom = smartCollections.value.find((it) => it.name === '在手边')
    expect(custom.count).toBe(5)
  })

  it('筛选空态只由筛选条说一次：空库卡与上传卡都在「有筛选」时让位', () => {
    const src = readSrc('src/views/LibraryView.vue')
    expect(src).toContain('(libraryEmpty && !hasFilters) || showUpload')
    expect(src).toContain('libraryEmpty && !hasFilters')
    expect(src).toContain('!(hasFilters && libraryTotal > 0)')
    expect(src).toContain('v-else-if="taskCards.length"')
  })
})

describe('P1 返工：内部路径 / 脚本 / 环境外露', () => {
  it('个人中心不摆服务器绝对路径、备份脚本路径与 SQLite 语句', () => {
    const me = readSrc('src/views/MeView.vue')
    expect(me).not.toContain('storage.location')
    expect(me).not.toContain('backup_db.py')
    expect(me).not.toContain('VACUUM INTO')
    expect(me).toContain('本机数据目录')
  })

  it('后台提示不出现仓库脚本路径', () => {
    const admin = readSrc('src/components/AdminView.vue')
    expect(admin).not.toContain('reset_password.py')
    expect(admin).toContain('请管理员在后台重置')
  })
})

describe('P2 返工：详情 Esc / 页签样式', () => {
  it('详情弹层按 Esc 关闭（不需要点关闭按钮）', async () => {
    panel.value = 'feedback'
    const wrapper = mount(TaskPanels)
    expect(wrapper.find('.confirm-mask').exists()).toBe(true)
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await flushPromises()
    expect(panel.value).toBeFalsy()
    wrapper.unmount()
  })

  it('助手页签在 340px 内放得下（收紧间距）且滚动时吸顶', () => {
    const css = readSrc('src/upgrade.css')
    expect(css).toContain('[UP-REWORK]')
    expect(css).toMatch(/\.dw \.wr-helper \.tabs[\s\S]{0,120}gap: 2px/)
    expect(css).toMatch(/\.dw \.assist-pane > \.tabs[\s\S]{0,160}position: sticky/)
    // 页签作为列向 flex 子项不许被超长内容挤扁（否则只露上半截）
    expect(css).toMatch(/\.dw \.assist-pane > \.tabs\s*\{[\s\S]{0,80}flex: 0 0 auto/)
  })
})
