/**
 * [UPG-W0] 升级层守卫：
 * ① 升级层样式在 main.js 里**最后**引入，且不改 style.css；
 * ② 布局修复的几条关键规则必须在（右栏可缩 / 写作页窄屏一次只露一个面板 / 手机左栏横向条）；
 * ③ 菜单 Esc 关闭（真实挂载 App，点开账号菜单 → Esc → 关掉）；
 * ④ 报错人话化（纯函数 + apiJson 出口）。
 */
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import App from '../src/App.vue'
import { apiJson } from '../src/auth'
import { humanizeError, humanizeHttpError, humanizeStatus } from '../src/upgrade/errors'

const readSrc = (rel) => readFileSync(resolve(process.cwd(), rel), 'utf8')
const read = (rel) => readSrc('src/' + rel)

describe('UPG-W0 ① 升级层入口与文件', () => {
  it('main.js 在 style.css / stage1.css 之后引入 upgrade/index.css', () => {
    const main = read('main.js')
    const atStyle = main.indexOf("import './style.css'")
    const atStage1 = main.indexOf("import './stage1.css'")
    const atUpgrade = main.indexOf("import './upgrade/index.css'")
    expect(atStyle).toBeGreaterThan(-1)
    expect(atStage1).toBeGreaterThan(atStyle)
    expect(atUpgrade).toBeGreaterThan(atStage1)
  })

  it('index.css 依次引入 tokens / base / layout / states', () => {
    const index = read('upgrade/index.css')
    const order = ["@import './tokens.css'", "@import './base.css'", "@import './layout.css'", "@import './states.css'"]
    const positions = order.map((line) => index.indexOf(line))
    positions.forEach((p) => expect(p).toBeGreaterThan(-1))
    expect(positions).toEqual([...positions].sort((a, b) => a - b))
  })

  it('升级层用的 --up-* token 全部在 tokens.css 里定义（无 fallback 也不静默失效）', () => {
    const files = ['tokens.css', 'base.css', 'layout.css', 'states.css']
    const tokens = read('upgrade/tokens.css')
    const defined = new Set([...tokens.matchAll(/(--up-[a-z0-9-]+)\s*:/g)].map((m) => m[1]))
    for (const file of files) {
      const text = read('upgrade/' + file).replace(/\/\*[\s\S]*?\*\//g, '')
      for (const m of text.matchAll(/var\(\s*(--up-[a-z0-9-]+)\s*\)/g)) {
        expect(defined.has(m[1]), `${file} 用了未定义的 ${m[1]}`).toBe(true)
      }
    }
  })

  it('动效时长落在 120–200ms（token 口径）', () => {
    const tokens = read('upgrade/tokens.css')
    const durs = [...tokens.matchAll(/--up-dur-\d:\s*(\d+)ms/g)].map((m) => Number(m[1]))
    expect(durs.length).toBeGreaterThanOrEqual(3)
    for (const ms of durs) {
      expect(ms).toBeGreaterThanOrEqual(120)
      expect(ms).toBeLessThanOrEqual(200)
    }
  })
})

describe('UPG-W0 ② 布局容器与响应式守卫', () => {
  const layout = read('upgrade/layout.css')

  it('右栏助手有 min-width: 0 / max-width: 100%（不被长内容顶宽裁切）', () => {
    expect(layout).toMatch(/\.dw \.assist\s*\{[^}]*min-width:\s*0/)
    expect(layout).toMatch(/\.dw \.assist\s*\{[^}]*max-width:\s*100%/)
  })

  it('右栏对话区只纵向滚，长文本允许任意断行', () => {
    expect(layout).toMatch(/\.dw \.agent-flow[\s\S]{0,120}overflow-x:\s*hidden/)
    expect(layout).toMatch(/overflow-wrap:\s*anywhere/)
  })

  it('出处芯片允许折行、长文献名可断（素材 / 写作 / 右栏共用）', () => {
    expect(layout).toMatch(/\.dw \.cite-chip\s*\{[^}]*flex-wrap:\s*wrap/)
    expect(layout).toMatch(/\.dw \.cite-src,[\s\S]{0,80}overflow-wrap:\s*anywhere/)
  })

  it('写作页 <1024px 一次只露一个面板（修 .assist-pane{display:flex} 覆盖导致的叠栏）', () => {
    expect(layout).toMatch(/@media \(max-width: 1023px\) \{[\s\S]*?\.dw \.wr-body \.wr-helper,\s*\.dw \.wr-body \.wr-materials\s*\{\s*display:\s*none;/)
    expect(layout).toMatch(/\.dw \.wr-pane-doc \.wr-body \.wr-doc\s*\{\s*display:\s*flex;/)
    expect(layout).toMatch(/\.dw \.wr-pane-helper \.wr-body \.wr-helper,\s*\.dw \.wr-pane-materials \.wr-body \.wr-helper\s*\{\s*display:\s*flex;/)
  })

  it('手机（<720）左栏改为顶部横向图标条（不再占 58px 一列，也不隐藏入口）', () => {
    expect(layout).toMatch(/@media \(max-width: 719px\) \{[\s\S]*?\.dw \.dw-layout\s*\{\s*flex-direction:\s*column;/)
    expect(layout).toMatch(/\.dw \.rail\s*\{[^}]*flex-direction:\s*row/)
  })

  it('阅读页纸面允许长标题 / 长 token 断行（不撑出 doc-pane 横向滚动）', () => {
    expect(layout).toMatch(/\.dw \.page\s*\{[^}]*overflow-wrap:\s*anywhere/)
    expect(layout).toMatch(/\.dw \.page h3,[\s\S]{0,80}overflow-wrap:\s*anywhere/)
  })

  it('写作页「素材」档不再切到不存在的 .wr-materials 面板', () => {
    const view = read('views/WriteView.vue')
    expect(view).toContain("switchPane('materials')")
    expect(view).toMatch(/function switchPane\(key\)[\s\S]{0,220}pickHelper\('materials'\)/)
    expect(view).not.toContain("@click=\"pane = 'materials'\"")
  })

  it('空状态统一外观（.empty 与各页空态类同一套）', () => {
    const states = read('upgrade/states.css')
    expect(states).toMatch(/\.dw \.empty,\s*\.dw \.mats-empty,[\s\S]{0,260}border:\s*1px dashed var\(--up-line-strong\)/)
  })

  it('导读 / 术语「已生成但为空」不再谎称「正在生成」', async () => {
    const reader = await import('../src/stores/useReader')
    const prevTask = reader.currentTask.value
    const prevStatus = reader.understandingStatus.value
    try {
      reader.currentTask.value = { status: 'completed' }
      reader.understandingStatus.value = 'ready'
      expect(reader.guideEmptyText.value).toContain('没有生成出导读要点')
      expect(reader.termsEmptyText.value).toContain('没有生成出术语条目')
      reader.understandingStatus.value = 'pending'
      expect(reader.guideEmptyText.value).toContain('正在生成导读')
    } finally {
      reader.currentTask.value = prevTask
      reader.understandingStatus.value = prevStatus
    }
  })
})

describe('UPG-W0 ③ 菜单 Esc 关闭', () => {
  const TOKEN_KEY = 'docwise_token'

  function stubApi() {
    return vi.fn(async (input) => {
      const path = String(input).split('?')[0]
      const ok = (body, status = 200) =>
        new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
      if (path === '/api/health') return ok({ status: 'ok', auth: { demo_autologin: false } })
      if (path === '/api/auth/me') {
        return ok({ id: 1, username: 'tester', role: 'admin', display_name: null, is_active: true, created_at: null })
      }
      if (path === '/api/tasks') return ok([])
      if (path === '/api/me/overview') return ok({ tasks: 0, blocks: 0, materials: 0, citations: 0 })
      if (path === '/api/collections' || path === '/api/tags' || path === '/api/smart-collections') {
        return ok({ items: [] })
      }
      return ok({})
    })
  }

  beforeEach(() => {
    localStorage.clear()
    sessionStorage.clear()
    localStorage.setItem(TOKEN_KEY, 'test-token')
    window.location.hash = '#/'
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('账号菜单打开后按 Esc → 菜单关闭', async () => {
    vi.stubGlobal('fetch', stubApi())
    const wrapper = mount(App, { attachTo: document.body })
    await flushPromises()
    await flushPromises()

    const trigger = wrapper.find('.topbar .menu-wrap button')
    expect(trigger.exists()).toBe(true)
    await trigger.trigger('click')
    expect(wrapper.findAll('.menu.open').length).toBe(1)

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await flushPromises()
    expect(wrapper.findAll('.menu.open').length).toBe(0)
    wrapper.unmount()
  })
})

describe('UPG-W0 ④ 报错人话化', () => {
  it('业务 detail 原样透出，不被重写', () => {
    expect(humanizeError('块不存在')).toBe('块不存在')
    expect(humanizeHttpError(400, { detail: '用户名或密码错误' })).toBe('用户名或密码错误')
    expect(humanizeHttpError(422, { detail: [{ msg: '页码必须是正整数' }] })).toBe('页码必须是正整数')
  })

  it('网络层英文异常 → 人话', () => {
    expect(humanizeError(new TypeError('Failed to fetch'))).toBe('网络连不上服务，请检查网络后重试')
    expect(humanizeError('NetworkError when attempting to fetch resource.')).toBe('网络连不上服务，请检查网络后重试')
    expect(humanizeError('Load failed')).toBe('网络连不上服务，请检查网络后重试')
  })

  it('Internal Server Error / HTTP 5xx → 人话 + 下一步', () => {
    expect(humanizeError('Internal Server Error')).toBe('服务暂时出了点问题，请稍后再试')
    expect(humanizeHttpError(500, { detail: 'Internal Server Error' })).toBe('服务暂时出了点问题，请稍后再试')
    expect(humanizeError('请求失败（HTTP 502）')).toBe('服务暂时出了点问题（HTTP 502），请稍后再试')
    expect(humanizeStatus(404)).toBe('没有找到这条内容，可能已被删除或不属于当前账号')
    expect(humanizeStatus(429)).toBe('操作太频繁，请稍等片刻再试')
  })

  it('空文案给兜底，不把 undefined 印到界面上', () => {
    expect(humanizeError('', '自定义兜底')).toBe('自定义兜底')
    expect(humanizeError(null, '自定义兜底')).toBe('自定义兜底')
  })

  it('apiJson 出口：断网异常已是人话；500 的英文 detail 已翻译；业务 detail 保留', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => Promise.reject(new TypeError('Failed to fetch'))))
    await expect(apiJson('/api/tasks')).rejects.toThrow('网络连不上服务，请检查网络后重试')

    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify({ detail: 'Internal Server Error' }), { status: 500 })),
    )
    await expect(apiJson('/api/tasks')).rejects.toThrow('服务暂时出了点问题，请稍后再试')

    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify({ detail: '块不存在' }), { status: 404 })),
    )
    await expect(apiJson('/api/chunks/x')).rejects.toThrow('块不存在')
    vi.unstubAllGlobals()
  })
})
