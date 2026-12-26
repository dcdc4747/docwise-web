/**
 * 单对话五项前端修复守卫（基于 refactor/weknora-agent-integration `1fa27f6` 真机验收未过的五项）。
 *
 * ① 写作页右栏拖宽：撤销/重做图标清晰、工具条不被纸面挤压或覆盖
 * ② 内部文案外露：记忆页规矩 / 个人中心环境变量名 / 块管理与视觉原始码 / 处理过程 session 与报错 / 测试备注
 * ③ 视觉页双空状态同时出现两句没有任务
 * ④ 段落精读第 11 页后图块回跳第 1/3/4 页且图注重复（含未译块英文印两遍）
 * ⑤ 公式符号缺失成空缺（字体码位控制符零宽不可见）与块详情乱码（U+FFFD / 控制符 / 数学字母缺字形）
 */
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../src/auth', () => ({ authFetch: vi.fn() }))

import { authFetch } from '../src/auth'
import VisionJobsPanel from '../src/components/VisionJobsPanel.vue'
import { buildParagraphRows } from '../src/blockLabel'
import { EDITED_EMPTY_TEXT } from '../src/memoryText'
import { connectorErrorText, connectorStatusView } from '../src/stage1Status'
import {
  payloadDetailText,
  summaryText,
  toolText,
} from '../src/ledgerText'
import {
  errorText,
  formatJobResultText,
  indexStateLabel,
  jobStatusLabel,
} from '../src/weknoraText'
import { bibliographyErrorText } from '../src/stores/useWrite'
import { materialNoteText, mathText } from '../src/materialsText'
import { cleanBlockText } from '../src/textClean'

const readSrc = (rel) => readFileSync(resolve(process.cwd(), rel), 'utf8')

describe('① 写作页工具条撤销/重做图标', () => {
  it('撤销/重做用内联 SVG 图标，工具条禁止纵向压缩且层叠在纸面之上', () => {
    const src = readSrc('src/components/WriteEditor.vue')
    expect(src).toContain('title="撤销（Ctrl+Z）"')
    expect(src).toContain('aria-label="撤销"')
    expect(src).toContain('aria-label="重做"')
    expect(src).not.toContain('>↶<')
    expect(src).not.toContain('>↷<')
    expect(src).toMatch(/\.we-bar\s*\{[\s\S]*?flex:\s*0 0 auto;[\s\S]*?z-index:\s*3;/)
    expect(src).toMatch(/\.we-page\s*\{[\s\S]*?z-index:\s*0;/)
  })
})

describe('④ 段落精读页序与去重', () => {
  it('11 页之后追加的图块（第 1/3/4 页）不再让页序回跳，页分隔每页只一次', () => {
    const blocks = []
    for (let p = 0; p < 12; p += 1) {
      blocks.push({
        block_id: `p${p}_b${p * 10}`,
        text: `body ${p}`,
        translated: `正文 ${p}`,
        layout: { page: p + 1, y0: 80 },
      })
    }
    // 模拟后端在主文之后追加的视觉块：第 1、3、4 页的图标签页码回到前页
    for (const p of [0, 2, 3]) {
      blocks.push({
        block_id: `p${p}_b900${p}`,
        text: `figure label ${p}`,
        translated: '',
        layout: { page: p + 1, y0: 40 },
      })
    }
    const rows = buildParagraphRows(blocks)
    const pages = rows.filter((r) => r.kind === 'page').map((r) => r.page)
    expect(pages).toEqual(Array.from({ length: 12 }, (_, i) => i))
    // 页码序列严格单调不降（没有第 11 页后又回到第 1 页）
    const seq = rows.map((r) => r.page)
    for (let i = 1; i < seq.length; i += 1) expect(seq[i]).toBeGreaterThanOrEqual(seq[i - 1])
    // 同页内图标签按 y0=40 排在正文 y0=80 之前，而不是堆到页尾
    const p1Ids = rows.filter((r) => r.page === 0 && r.kind === 'block').map((r) => r.block.block_id)
    expect(p1Ids[0]).toBe('p0_b9000')
  })

  it('页码优先用 layout.page（1 起）校准 block_id 前缀不一致的情况', () => {
    const rows = buildParagraphRows([
      { block_id: 'p3_b9001', text: 'x', layout: { page: 5, y0: 10 } },
    ])
    expect(rows[0].page).toBe(4)
    expect(rows[0].kind).toBe('page')
    expect(rows[0].label).toBe('第 5 页')
  })

  it('未译块在桌面与手机都不再同时渲染 .en 原文与 main 回退原文（杜绝同句英文两遍）', () => {
    const vue = readSrc('src/views/ReadView.vue')
    const enIfs = vue.match(/v-if="[^"]+"[^>]*class="en"/g) || []
    expect(enIfs).toHaveLength(2)
    for (const attr of enIfs) expect(attr).toContain('blockHasTranslated(row.block)')
    expect(vue).not.toContain('v-if="hasBlockTranslations" class="en"')
  })
})

describe('③ 视觉任务空状态互斥', () => {
  beforeEach(() => {
    authFetch.mockReset()
    authFetch.mockImplementation(async (url, init = {}) => ({
      ok: true,
      status: 200,
      json: async () => ({ items: [], next_cursor: null }),
      text: async () => '',
      url: String(url),
      headers: { get: () => null },
      _method: init.method,
    }))
  })

  it('一条任务都没有时只留列表那一处空态，不显示详情提示，也不说两句"没有任务"', async () => {
    authFetch.mockImplementation(async () => ({
      ok: true,
      status: 200,
      json: async () => ({ items: [], next_cursor: null }),
    }))
    const wrapper = mount(VisionJobsPanel, { props: { documentId: '', autoPoll: false } })
    await flushPromises()

    expect(wrapper.findAll('[data-role="vision-empty"]')).toHaveLength(1)
    expect(wrapper.find('[data-role="vision-detail-empty"]').exists()).toBe(false)
    expect(wrapper.find('[data-role="vision-poll-hint"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('当前没有进行中的任务')
    expect(wrapper.text()).not.toContain('从左侧选一个任务')
    expect(wrapper.text()).not.toContain('点左侧某条任务查看详情')
    wrapper.unmount()
  })

  it('有任务但尚未选中时，列表非空才显示详情列引导语', async () => {
    authFetch.mockImplementation(async (url) => ({
      ok: true,
      status: 200,
      json: async () =>
        String(url).startsWith('/api/vision/ingest-jobs?')
          ? {
              items: [
                {
                  job_id: 9,
                  document_id: 56,
                  status: 'succeeded',
                  regions: [{ page: 1, kind: 'figure' }],
                  attempts: 1,
                  max_attempts: 3,
                },
              ],
              next_cursor: null,
            }
          : { items: [], next_cursor: null },
    }))
    const wrapper = mount(VisionJobsPanel, { props: { documentId: '', autoPoll: false } })
    await flushPromises()
    expect(wrapper.find('[data-role="vision-empty"]').exists()).toBe(false)
    expect(wrapper.find('[data-role="vision-detail-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-role="vision-job-row"]').text()).toContain('已完成')
    expect(wrapper.find('[data-role="vision-job-row"]').text()).not.toContain('succeeded')
    wrapper.unmount()
  })
})

describe('② 内部文案外露清理', () => {
  it('记忆页说明不再引用「形态 §5 的规矩」，保留真实积累口径', () => {
    expect(EDITED_EMPTY_TEXT).not.toMatch(/形态|§|规矩/)
    expect(EDITED_EMPTY_TEXT).toContain('两周')
    expect(EDITED_EMPTY_TEXT).toContain('500')
  })

  it('个人中心连接器提示不显示 ZOTERO_LOCAL 等环境变量名', () => {
    const view = connectorStatusView({
      state: 'not_configured',
      provider: 'real',
      last_error:
        '未配置 Zotero 本地 API：需本机安装 Zotero 7+ 并开启本地 API，同时设置 ZOTERO_LOCAL=true',
    })
    expect(view.hint).not.toContain('ZOTERO')
    expect(view.hint).not.toContain('=true')
    expect(connectorErrorText('设置 ZOTERO_LOCAL=true 即可')).not.toContain('ZOTERO_LOCAL')
  })

  it('台账工具、摘要与明细：无 session_id / p0_b / 冒烟测试 / 原始引擎错误', () => {
    expect(toolText('engine')).toBe('翻译处理')
    expect(toolText('engine')).not.toContain('引擎')
    const uuidSummary = summaryText({
      summary: '开始记录本次阅读的块曝光（会话 s_1980d623-e416-4e3b-a19f-10ee8ac2dcb4）',
    })
    expect(uuidSummary).toBe('开始记录本次阅读的阅读位置')
    expect(
      summaryText({ summary: '引擎报告完成，但一个文字块都没有返回（扫描件）' }),
    ).not.toContain('引擎')

    const detail = payloadDetailText({
      stage: 'exposure',
      payload: {
        session_id: 's_1980d623-e416-4e3b-a19f-10ee8ac2dcb4',
        first_block_id: 'p0_b3',
      },
    })
    expect(detail).toContain('位置：第 1 页')
    expect(detail).not.toMatch(/session|s_1980|p0_b3/)

    const askDetail = payloadDetailText({
      stage: 'ask',
      payload: {
        question: '这篇讲了什么？',
        answer: '冒烟测试：已依据给定文本作答。',
        source_block_ids: ['p0_b4'],
        called_model: true,
      },
    })
    expect(askDetail).toContain('问题：这篇讲了什么？')
    expect(askDetail).not.toContain('冒烟测试')
    expect(askDetail).not.toContain('p0_b4')
    expect(askDetail).not.toContain('called_model')
  })

  it('块/视觉错误与状态文案不附英文错误码或括号代码', () => {
    const m1 = errorText({ status: 404, errorCode: 'document_not_found', detail: '文档不存在或无权访问' })
    expect(m1).toContain('文档不存在或无权访问')
    expect(m1).not.toContain('document_not_found')
    expect(errorText({ status: 404, errorCode: 'some_unknown_code', detail: '' })).not.toContain(
      'some_unknown_code',
    )
    expect(jobStatusLabel('succeeded')).toBe('已完成')
    expect(indexStateLabel('fresh')).toBe('已同步')
  })

  it('视觉任务结果摘要不打印 confidence / model / evidence_keys 原始字段名', () => {
    const text = formatJobResultText({
      regions_total: 2,
      regions_succeeded: 1,
      regions_failed: 1,
      evidence_keys: ['ek_123'],
      drafts: [
        {
          page: 3,
          text: 'Figure 2 labels',
          model: 'zhipu/glm-4v-flash',
          evidence_status: 'unverified',
          structured: { answer: '图中显示算法流程', confidence: 'high' },
        },
      ],
    })
    expect(text).toContain('第 3 页')
    expect(text).toContain('图中显示算法流程')
    for (const leak of ['confidence', 'model', 'zhipu', 'glm-', 'evidence_keys', 'unverified', 'ocr']) {
      expect(text).not.toContain(leak)
    }
  })

  it('写作引用页与素材附注不裸露环境变量和测试备注', () => {
    expect(
      bibliographyErrorText({ message: '参考文献格式化需要引擎环境（未配置 DOCWISE_ENGINE_PYTHON）' }),
    ).not.toMatch(/DOCWISE|引擎/)
    expect(materialNoteText('窄屏量测用的素材')).toBe('')
    expect(materialNoteText('验收测试素材')).toBe('')
    expect(materialNoteText('方法：核心思路')).toBe('方法：核心思路')
    const tp = readSrc('src/components/TaskPanels.vue')
    expect(tp).not.toContain('{{ block.block_id }}')
    expect(tp).not.toContain('{{ block.status }}')
    expect(tp).not.toContain('排查用')
  })
})

describe('⑤ 公式符号与块详情乱码清理', () => {
  it('已核对的 TeX 控制符码位还原成可见定界符（不再零宽缺失成空位）', () => {
    expect(cleanBlockText('s=\x06log2(Q+1)\x07')).toBe('s=⌈log2(Q+1)⌉')
    const eq2 = cleanBlockText('clocal𝑖=\x02I𝑣★(𝜋𝑣★(x𝑖)) ∥o𝑖\x03∈R3+32.(2)')
    expect(eq2).toContain('[')
    expect(eq2).toContain(']')
    expect(eq2).toContain('∈')
    expect(eq2).not.toMatch(/[\x00-\x1f]/)
    expect(eq2).not.toContain('𝑖') // 数学斜体 NFKC 成普通 i，字体一定有字形
    const eq3 = cleanBlockText('(1 −𝜆)\x101/2 L\x11')
    expect(eq3).toContain('[')
    expect(eq3).toContain(']')
    // txexs 求和号码位 Í → ∑
    expect(cleanBlockText('1𝑁Í𝑝𝑤𝑝')).toContain('∑')
    expect(cleanBlockText('Í𝑝', { texFont: false })).toBe('Íp')
  })

  it('无信息的 U+FFFD 乱码串与残留控制字符清掉，数学字母 NFKC', () => {
    expect(cleanBlockText('�������Adaptively Pool & Flat')).toBe('Adaptively Pool & Flat')
    expect(cleanBlockText('R M A\ufffd')).toBe('R M A')
    expect(mathText('Theorem 3.3. 𝐴 𝑚 𝑏')).toBe('Theorem 3.3. A m b')
  })
})
