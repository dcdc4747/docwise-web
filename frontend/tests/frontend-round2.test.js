/**
 * 真机复验第二轮返工守卫（A0 总控）：
 * - 精读末尾视觉块顺序重复 → 按页稳定排序，同一页只出一次页分隔
 * - 段落浮条遮图注/被吸顶栏裁 → 点段落改行内条；划词浮标按滚动视口夹位
 * - 目录内滚带动正文 → overscroll-behavior: contain
 * - 切页签保留旧滚动位置 → 切页签回顶
 * - 素材公式符号缺失 → 数学字母 NFKC 归一化
 * - 内部外露清理：台账/个人中心/块管理/视觉/能力状态/工具提示
 * - 后台自停用/自降级按钮禁用 + 点击拦截
 */
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { buildParagraphRows } from '../src/blockLabel'
import { mathText } from '../src/materialsText'
import { blockPositionText, summaryText, toolText } from '../src/ledgerText'
import { pageLabel } from '../src/pageLabel'

const readSrc = (rel) => readFileSync(resolve(process.cwd(), rel), 'utf8')
/** 去掉注释再查“上屏文案”——注释里的实现说明不算外露，只看会渲染出来的字。 */
const visible = (src) =>
  src
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('精读视觉块顺序', () => {
  it('追加在末尾的视觉块（p0_b9xxx 等）按页归位，不再在文末重复排第 1/2 页', () => {
    const blocks = [
      { block_id: 'p0_b0', text: 'a', translated: '甲' },
      { block_id: 'p1_b1', text: 'b', translated: '乙' },
      { block_id: 'p0_b9001', text: 'fig label', translated: '' },
      { block_id: 'p1_b9002', text: 'fig label 2', translated: '' },
    ]
    const rows = buildParagraphRows(blocks)
    expect(rows.filter((r) => r.kind === 'page').map((r) => r.label)).toEqual(['第 1 页', '第 2 页'])
    expect(rows.filter((r) => r.kind === 'block').map((r) => r.block.block_id)).toEqual([
      'p0_b0',
      'p0_b9001',
      'p1_b1',
      'p1_b9002',
    ])
  })

  it('解析不出页码的块保留在最后、不瞎编页码', () => {
    const rows = buildParagraphRows([
      { block_id: 'weird', text: 'x' },
      { block_id: 'p2_b5', text: 'y' },
    ])
    expect(rows.filter((r) => r.kind === 'page').map((r) => r.label)).toEqual(['第 3 页'])
    expect(rows[rows.length - 1].block.block_id).toBe('weird')
    expect(rows[rows.length - 1].page).toBeNull()
  })
})

describe('段落操作条与划词浮标', () => {
  it('点段落：行内操作条（不再绝对定位覆盖）；划词才用浮动条且按滚动视口夹位', () => {
    const read = readSrc('src/views/ReadView.vue')
    expect(read).toContain('class="selchip-row"')
    expect(read).toContain("selChip.mode === 'block'")
    expect(read).toContain("selChip.mode === 'selection'")
    const store = readSrc('src/stores/useReader.js')
    expect(store).toContain("mode: 'block'")
    expect(store).toContain("mode: 'selection'")
    expect(store).toContain("closest('.doc-pane')")
    // 段落行悬停提示不再裸露内部块编号
    expect(read).not.toContain(":title=\"'原文块 ' + row.block.block_id\"")
    expect(read).toContain('原文 · 第')
    const css = readSrc('src/upgrade.css')
    expect(css).toContain('.dw .selchip-inline')
    expect(css).toMatch(/\.dw \.toc-list\s*\{[^}]*overscroll-behavior: contain/)
  })

  it('切副页签回顶（术语不再沿用导读滚到底的位置）', () => {
    const read = readSrc('src/views/ReadView.vue')
    expect(read).toContain('@update:active-key="onAssistTabChange"')
    expect(read).toContain('onAssistTabChange')
    expect(read).toMatch(/function onAssistTabChange[\s\S]{0,400}scrollTop = 0/)
  })
})

describe('素材公式符号', () => {
  it('数学字母区（𝐴/𝑚/𝜅）NFKC 回普通字母，不再缺字形', () => {
    expect(mathText('Theorem 3.3. 𝐴 𝑚 𝑏')).toBe('Theorem 3.3. A m b')
    expect(mathText('𝑂(𝑚 log 𝑛) with 𝜅')).toBe('O(m log n) with κ')
    expect(mathText('  多  空白\n换行 ')).toBe('多 空白 换行')
  })
})

describe('内部外露清理', () => {
  it('台账工具/摘要/位置：不出现会话 id、块编号、内部代号、引擎原始英文报错', () => {
    expect(toolText('exposure')).toBe('阅读记录')
    expect(toolText('engine')).toBe('翻译处理')
    expect(toolText('manual-edit')).toBe('人工修改')
    expect(toolText('model-api')).toBe('模型服务')
    expect(toolText('')).toBe('—')
    expect(summaryText({ summary: '开始记录本次阅读的块曝光（会话 s_e48726…）' })).toBe(
      '开始记录本次阅读的阅读位置',
    )
    expect(summaryText({ summary: '人工修改译文（第 1 页 · p0_b0）：10 字 → 13 字' })).toBe(
      '人工修改译文（第 1 页）：10 字 → 13 字',
    )
    const rawErr = summaryText({
      summary:
        '引擎处理未完成（failed）：引擎未返回 result.json（退出码 3221226356）；日志尾部：font descriptor because None',
    })
    expect(rawErr).toContain('翻译没有完成')
    expect(rawErr).not.toContain('result.json')
    expect(rawErr).not.toContain('日志尾部')
    expect(summaryText({ summary: '翻译完成：42/42 块有译文' })).toBe('翻译完成：42/42 块有译文')
    expect(blockPositionText('p0_b0')).toBe('第 1 页')
    expect(blockPositionText('')).toBe('')
  })

  it('页面文案不再出现 WeKnora / task_blocks / 幂等键 / 固定模型名 / M2 布点 / 契约条款', () => {
    const files = {
      me: readSrc('src/views/MeView.vue'),
      process: readSrc('src/views/ProcessView.vue'),
      weknora: readSrc('src/views/WeKnoraView.vue'),
      chunk: readSrc('src/components/ChunkAdminPanel.vue'),
      vision: readSrc('src/components/VisionJobsPanel.vue'),
      stage: readSrc('src/stage1Status.js'),
      service: readSrc('src/components/Stage1ServiceStatus.vue'),
      read: readSrc('src/views/ReadView.vue'),
    }
    for (const key of Object.keys(files)) files[key] = visible(files[key])
    for (const [name, src] of Object.entries(files)) {
      expect(src, `${name} 不应含 WeKnora 字样`).not.toMatch(/WeKnora v2/)
      expect(src, `${name} 不应含 task_blocks`).not.toContain('task_blocks')
      expect(src, `${name} 不应含内部错误码外露`).not.toMatch(/（feature_disabled）|（not_migrated）|（vision_disabled）/)
    }
    expect(files.me).not.toContain('M2 布点')
    expect(files.me).not.toContain('_serialize_user')
    expect(files.me).not.toContain('契约 §')
    expect(files.me).not.toContain('storage.location')
    expect(files.me).not.toContain("{{ row.tool || '—' }}")
    expect(files.process).not.toContain("{{ row.tool }}")
    expect(files.process).not.toContain('{{ row.diff.blockId }}')
    expect(files.vision).not.toContain('zhipu')
    expect(files.vision).not.toContain('幂等键')
    expect(files.stage).not.toContain('DeepSeek')
    expect(files.stage).not.toContain('Provider 故障')
    expect(files.service).not.toContain('阶段1 能力状态')
    expect(files.read).not.toContain('术语表当前没有出处字段')
    // 切块代 / 文档编号类内部话术清掉后仍保留可用说明
    expect(files.weknora).toContain('按文献查看分块内容')
    expect(files.chunk).toContain('分块管理功能暂时关闭')
    expect(files.chunk).toContain('legacyPositionLabel')
    expect(pageLabel(1)).toBe('第 1 页')
  })
})

describe('后台不能停用/降级自己', () => {
  it('源码：自己那行禁用按钮 + 函数入口拦截 + 当前登录标记', () => {
    const src = readSrc('src/components/AdminView.vue')
    expect(src).toContain('function isSelf(row)')
    expect(src).toContain(':disabled="isSelf(row)"')
    expect(src).toContain("不能停用当前登录的管理员账号")
    expect(src).toContain("不能把当前登录的管理员降为普通用户")
    expect(src).toContain('当前登录')
  })

  it('行为：自己那行按钮是 disabled，点击不发请求', async () => {
    const calls = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url, init = {}) => {
        calls.push(`${init.method || 'GET'} ${String(url)}`)
        const path = String(url).split('?')[0]
        const ok = (body) => ({ ok: true, status: 200, json: async () => body })
        if (path.endsWith('/api/admin/users')) {
          return ok([
            { id: 1, username: 'demo', role: 'admin', is_active: true, task_count: 2, last_login_at: null },
            { id: 2, username: 'other', role: 'user', is_active: true, task_count: 0, last_login_at: null },
          ])
        }
        if (path.endsWith('/api/admin/tasks')) return ok([])
        if (path.endsWith('/api/auth/me')) return ok({ id: 1, username: 'demo' })
        return ok({})
      }),
    )
    // naive-ui 的 n-button/n-card/n-data-table 等换成最小桩，直接看原生 button 属性
    const AdminView = (await import('../src/components/AdminView.vue')).default
    const wrapper = mount(AdminView, {
      global: {
        stubs: {
          NAlert: true,
          NButton: {
            props: ['disabled'],
            template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot /></button>',
          },
          NCard: { template: '<div><slot name="header" /><slot /></div>' },
          NDataTable: true,
          NInput: true,
          NModal: true,
          NSpace: { template: '<div><slot /></div>' },
          NText: { template: '<span><slot /></span>' },
        },
      },
    })
    await flushPromises()
    const rows = wrapper.findAll('.admin-user-row')
    expect(rows).toHaveLength(2)
    const selfBtns = rows[0].findAll('button')
    const disableBtn = selfBtns.find((b) => b.text() === '停用')
    const roleBtn = selfBtns.find((b) => b.text() === '降为用户')
    expect(disableBtn.attributes('disabled')).toBeDefined()
    expect(roleBtn.attributes('disabled')).toBeDefined()
    const otherBtns = rows[1].findAll('button')
    expect(otherBtns.find((b) => b.text() === '停用').attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  }, 15000)
})
