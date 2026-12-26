/**
 * W3 写作 + 素材守卫（frontend-upgrade-plan.md §5 F-03/04/05/06/11/15/19/21②）。
 */
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const DRAFT = {
  id: 1,
  title: '开题报告',
  body_md: '# 开题报告\n\n正文。',
  body_html: '<h1>开题报告</h1><p>正文。</p>',
  template_id: null,
  updated_at: '2026-10-19T02:00:00Z',
  citations: [],
}

const MATERIAL_A = {
  id: 7,
  text_quote: '原句甲',
  translated_quote: '译文甲',
  page: 1,
  source_name: 'paper-a.pdf',
  note: '',
  task_id: 41,
  block_id: 'p0_b2',
  deleted_at: null,
  created_at: '2026-10-19T01:00:00Z',
}
const MATERIAL_B = { ...MATERIAL_A, id: 8, source_name: 'paper-b.pdf', text_quote: '原句乙', page: null }

vi.mock('../src/auth', () => {
  const ok = (data) => ({ ok: true, status: 200, json: async () => data })
  const handler = (url) => {
    const path = String(url)
    if (path.includes('/versions')) return ok({ items: [] })
    if (path.includes('/drafts')) return ok({ items: [DRAFT] })
    if (path.includes('/materials')) return ok({ items: [MATERIAL_A, MATERIAL_B] })
    return ok({})
  }
  return {
    authFetch: async (url) => handler(url),
    apiJson: async (url) => (await handler(url)).json(),
  }
})

vi.mock('../src/components/WriteEditor.vue', () => import('./helpers/WriteEditorStub.js'))

import WriteView from '../src/views/WriteView.vue'
import { resetWrite } from '../src/stores/useWrite'

const readSrc = (rel) => readFileSync(resolve(process.cwd(), rel), 'utf8')
const css = readSrc('src/upgrade.css')
const blanked = css.replace(/\/\*[\s\S]*?\*\//g, (m) => ' '.repeat(m.length))
const writeSrc = readSrc('src/views/WriteView.vue')

beforeEach(() => {
  resetWrite()
})

describe('W3：手机写作页三档（F-06）', () => {
  it('「素材」档映射到助手素材页签，不再指向已不存在的 .wr-materials', () => {
    expect(writeSrc).toContain("showPane('materials')")
    expect(writeSrc).toContain('function showPane')
    expect(writeSrc).toContain("helperTab.value = 'materials'")
    expect(writeSrc).not.toContain("pane = 'materials'")
    // 旧选择器只在 style.css 里冻着，本层不再依赖它
    expect(blanked).not.toContain('.wr-pane-materials')
  })

  it('手机 <1024 单栏三档互斥：写作档不显示助手面板（提权覆盖 .assist-pane 的 display:flex）', () => {
    expect(blanked).toMatch(/\.dw \.wr \.wr-helper\s*\{[^}]*display:\s*none/)
    expect(blanked).toMatch(/\.dw \.wr\.wr-pane-helper \.wr-helper\s*\{[^}]*display:\s*flex/)
  })
})

describe('W3：1024–1099 助手抽屉可关闭（F-21②）', () => {
  it('抽屉内有关闭键，且只在 1024–1099 显示；Esc 会收起 helperOpen', () => {
    expect(writeSrc).toContain('wr-assist-close')
    expect(writeSrc).toContain('closeHelperDrawer')
    const at = blanked.indexOf('@media (min-width: 1024px) and (max-width: 1099px)')
    expect(at).toBeGreaterThan(-1)
    const block = blanked.slice(at, at + 800)
    expect(block).toMatch(/\.dw \.wr-assist-close\s*\{[^}]*display:\s*inline-flex/)
    const keyAt = writeSrc.indexOf('function onWriteKeydown')
    const body = writeSrc.slice(keyAt, keyAt + 900)
    expect(body).toContain('helperOpen.value = false')
    expect(body).toContain('exportMenuOpen.value = false')
  })
})

describe('W3：写作页助手页签（过程 / 素材计数）', () => {
  it('「过程」页签有日志或空态，不再是空 div', async () => {
    const wrapper = mount(WriteView, { attachTo: document.body })
    await flushPromises()
    const tab = wrapper.findAll('.wr-helper .tabs button').find((b) => b.text() === '过程')
    expect(tab).toBeTruthy()
    await tab.trigger('click')
    await flushPromises()
    expect(wrapper.find('.wr-matpane').exists()).toBe(false)
    expect(wrapper.text()).toContain('本次会话还没有动作记录')
    expect(wrapper.text()).toContain('过程 · 0')
    wrapper.unmount()
  })

  it('素材筛选态写「本筛选 X / 共 Y」，不把筛选数说成总数（F-11）', async () => {
    const wrapper = mount(WriteView, { attachTo: document.body })
    await flushPromises()
    const head = () => wrapper.find('.wr-matpane .wr-colhead').text().replace(/\s+/g, ' ')
    expect(head()).toContain('素材 · 2')
    const select = wrapper.find('.wr-matpane select.wr-select')
    expect(select.exists()).toBe(true)
    await select.setValue('paper-a.pdf')
    await flushPromises()
    expect(head()).toContain('本筛选 1 / 共 2')
    wrapper.unmount()
  })
})

describe('W3：素材错误态与空态不再互相矛盾（F-19）', () => {
  it('错误时标题改「素材暂时取不到」，两个出口仍保留；去读懂真跳 #/read', () => {
    expect(writeSrc).toContain("materialsError ? '素材暂时取不到' : '还没有素材卡'")
    expect(writeSrc).toContain("navigate('readHome')")
    expect(writeSrc).not.toMatch(/function goRead\(\)[\s\S]{0,200}navigate\('library'\)/)
  })
})

describe('W3：溢出修复（F-04 / F-05）', () => {
  it('出处芯片 / 素材卡可缩可断行', () => {
    const at = blanked.indexOf('.dw .cite-chip {')
    expect(at).toBeGreaterThan(-1)
    const body = css.slice(blanked.indexOf('{', at) + 1, blanked.indexOf('}', at))
    expect(body).toMatch(/min-width:\s*0/)
    expect(css).toMatch(/\.dw \.cite-chip \.cite-src\s*\{[^}]*overflow-wrap:\s*anywhere/)
    expect(css).toMatch(/\.dw \.mat-quote[\s\S]{0,160}overflow-wrap:\s*anywhere/)
  })

  it('版本预览 <pre> 可换行、可滚，不再把右栏顶宽', () => {
    const at = blanked.indexOf('.dw .wr-verbody {')
    expect(at).toBeGreaterThan(-1)
    const body = css.slice(blanked.indexOf('{', at) + 1, blanked.indexOf('}', at))
    expect(body).toMatch(/white-space:\s*pre-wrap/)
    expect(body).toMatch(/overflow-wrap:\s*anywhere/)
    expect(body).toMatch(/overflow:\s*auto/)
  })
})

describe('W3：素材页码 null 不再拼出「第 null 页」（F-15）', () => {
  it('useWrite 统一走 materialPageText，不再裸插 material.page', () => {
    const src = readSrc('src/stores/useWrite.js')
    expect(src).toContain('function materialPageText')
    expect(src).toContain('PAGE_UNKNOWN_TEXT')
    expect(src).not.toContain('第 ${material.page} 页')
    expect(src).not.toMatch(/\$\{material\.page\}/)
  })
})
