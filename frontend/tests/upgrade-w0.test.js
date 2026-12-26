/**
 * W0 设计系统升级层守卫（frontend-upgrade-plan.md §3 / §8.2）。
 *
 * 覆盖：upgrade 层 token 与 120–200ms 动效、reduced-motion、页签不裁切、
 * <720 隐藏左栏、错误人话化（userError）、页码口径（pageLabel）、Esc 关菜单接线。
 * 与仓库既有守卫（narrow-overflow.test.js / css-tokens.test.js）同风格：读源码断言规则在不在。
 */
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { afterEach, describe, expect, it, vi } from 'vitest'

import { apiJson } from '../src/auth'
import { pageLabel } from '../src/pageLabel'
import {
  AUTH_TEXT,
  NETWORK_TEXT,
  SERVER_TEXT,
  humanizeError,
  humanizeStatus,
  safeDetail,
} from '../src/userError'

const readSrc = (rel) => readFileSync(resolve(process.cwd(), rel), 'utf8')
const css = readSrc('src/upgrade.css')
const blanked = css.replace(/\/\*[\s\S]*?\*\//g, (m) => ' '.repeat(m.length))

describe('W0：upgrade 层是独立文件，且排在 style.css 之后加载', () => {
  it('main.js 先引 style.css / stage1.css，再引 upgrade.css', () => {
    const main = readSrc('src/main.js')
    const styleAt = main.indexOf("import './style.css'")
    const stage1At = main.indexOf("import './stage1.css'")
    const upgradeAt = main.indexOf("import './upgrade.css'")
    expect(styleAt).toBeGreaterThan(-1)
    expect(stage1At).toBeGreaterThan(styleAt)
    expect(upgradeAt).toBeGreaterThan(stage1At)
  })

  it('token 齐全：表面/描边/文字/强调/语义/圆角/间距 7 级/字号/动效/阴影/焦点', () => {
    const required = [
      '--up-bg',
      '--up-surface',
      '--up-surface-2',
      '--up-line',
      '--up-line-soft',
      '--up-ink',
      '--up-ink-2',
      '--up-muted',
      '--up-faint',
      '--up-accent',
      '--up-accent-hi',
      '--up-accent-soft',
      '--up-accent-line',
      '--up-ok',
      '--up-warn',
      '--up-danger',
      '--up-r-sm',
      '--up-r-md',
      '--up-r-lg',
      '--up-r-pill',
      '--up-sp-1',
      '--up-sp-2',
      '--up-sp-3',
      '--up-sp-4',
      '--up-sp-5',
      '--up-sp-6',
      '--up-sp-7',
      '--up-fs-ui',
      '--up-fs-meta',
      '--up-fs-micro',
      '--up-dur-fast',
      '--up-dur',
      '--up-dur-slow',
      '--up-ease',
      '--up-shadow-1',
      '--up-shadow-2',
      '--up-focus',
    ]
    for (const token of required) {
      expect(css, `缺少 token ${token}`).toContain(`${token}:`)
    }
    expect(css).not.toContain('--up-sp-8')
  })

  it('动效只允许 120–200ms 三档，并带 prefers-reduced-motion 兜底', () => {
    const fast = css.match(/--up-dur-fast:\s*(\d+)ms/)
    const base = css.match(/--up-dur:\s*(\d+)ms/)
    const slow = css.match(/--up-dur-slow:\s*(\d+)ms/)
    expect(Number(fast[1])).toBe(120)
    expect(Number(base[1])).toBe(180)
    expect(Number(slow[1])).toBe(200)
    expect(css).toMatch(/@media \(prefers-reduced-motion: reduce\)/)
    // 过渡里不许出现 1s / 500ms 这类慢动画（既有 style.css 不归本层管）
    expect(css).not.toMatch(/transition:[^;]*\b[3-9]\d\dms|\b\d(\.\d+)?s\b/)
  })

  it('页签可横向滚动、不裁切（F-03）', () => {
    const at = blanked.indexOf('.dw .tabs {')
    expect(at).toBeGreaterThan(-1)
    const open = blanked.indexOf('{', at)
    const close = blanked.indexOf('}', open)
    const body = css.slice(open + 1, close)
    expect(body).toMatch(/overflow-x:\s*auto/)
    expect(body).toMatch(/flex-wrap:\s*nowrap/)
  })

  it('<720 隐藏左栏（F-21①：不再与底部标签栏双导航）', () => {
    const mediaAt = blanked.indexOf('@media (max-width: 719px)')
    expect(mediaAt).toBeGreaterThan(-1)
    const block = blanked.slice(mediaAt)
    expect(block).toMatch(/\.dw \.rail\s*\{[^}]*display:\s*none/)
  })
})

describe('W0：userError 人话化（F-16）', () => {
  it('5xx 无中文说明 → 服务暂时不可用；带短中文说明保留', () => {
    expect(humanizeStatus(500, '')).toBe(SERVER_TEXT)
    expect(humanizeStatus(502, 'Bad Gateway')).toBe(SERVER_TEXT)
    expect(humanizeStatus(500, 'Internal Server Error')).toBe(SERVER_TEXT)
    expect(humanizeStatus(500, '炸了')).toBe('炸了')
  })

  it('401/403/404/429 给对应人话，业务短句保留', () => {
    expect(humanizeStatus(401, '用户名或密码错误')).toBe('用户名或密码错误')
    expect(humanizeStatus(401, '')).toBe(AUTH_TEXT)
    expect(humanizeStatus(403, '')).toBe('没有权限执行这个操作')
    expect(humanizeStatus(404, '')).toBe('没有找到这项内容')
    expect(humanizeStatus(429, '')).toBe('操作有点频繁，请稍后再试')
  })

  it('数组校验串 / 英文 / 堆栈 / 过长文本不直出', () => {
    expect(safeDetail([{ msg: '参数不合法' }])).toBe('')
    expect(safeDetail('Traceback (most recent call last)')).toBe('')
    expect(safeDetail('Invalid text')).toBe('')
    expect(safeDetail('HTTP 500')).toBe('')
    expect(safeDetail('中文'.repeat(60))).toBe('')
    expect(humanizeStatus(422, [{ msg: '页码不合法' }])).toBe('请求参数有误，请检查后再试')
  })

  it('网络层异常统一成「网络连接中断」', () => {
    expect(humanizeError(new TypeError('Failed to fetch'))).toBe(NETWORK_TEXT)
    expect(humanizeError(new Error('Failed to fetch'))).toBe(NETWORK_TEXT)
    expect(humanizeStatus(0, '')).toBe(NETWORK_TEXT)
  })

  it('apiJson：fetch 抛 TypeError → 人话，不再抛 Failed to fetch', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))
    await expect(apiJson('/api/tasks')).rejects.toThrow(NETWORK_TEXT)
    vi.unstubAllGlobals()
  })

  it('apiJson：500 空体 → 服务暂时不可用，不再出现 HTTP 500', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({ ok: false, status: 500, json: async () => ({}) }),
    )
    let message = ''
    try {
      await apiJson('/api/tasks')
    } catch (err) {
      message = err.message
    }
    expect(message).toBe(SERVER_TEXT)
    expect(message).not.toContain('HTTP')
    vi.unstubAllGlobals()
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })
})

describe('W0：pageLabel 页码口径（F-14）', () => {
  it('只有正整数才渲染「第 X 页」', () => {
    expect(pageLabel(1)).toBe('第 1 页')
    expect(pageLabel(12)).toBe('第 12 页')
    expect(pageLabel(null)).toBe('')
    expect(pageLabel(undefined)).toBe('')
    expect(pageLabel('')).toBe('')
    expect(pageLabel(0)).toBe('')
    expect(pageLabel(-1)).toBe('')
    expect(pageLabel(NaN)).toBe('')
    expect(pageLabel('null')).toBe('')
    expect(pageLabel(2.5)).toBe('')
  })
})

describe('W0：Esc 关菜单接线（F-18）', () => {
  it('App.vue 的全局 keydown 在 Escape 分支调用 closeMenus()', () => {
    const app = readSrc('src/App.vue')
    const at = app.indexOf('function onGlobalKeydown')
    expect(at).toBeGreaterThan(-1)
    const body = app.slice(at, at + 600)
    expect(body).toContain("event.key !== 'Escape'")
    expect(body).toContain('closeMenus()')
  })
})
