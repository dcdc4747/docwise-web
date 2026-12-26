/**
 * 阶段1 能力/连接器状态组件与 store 测试（D5）。
 * 口径：未启用/未配置/未授权/不可用如实显示；mock 永不显示成真实已连接。
 */

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../src/auth', () => ({
  authFetch: vi.fn(),
}))

import { authFetch } from '../src/auth'
import Stage1ServiceStatus from '../src/components/Stage1ServiceStatus.vue'
import {
  loadStage1Status,
  resetStage1Status,
  stage1Features,
  zoteroStatus,
} from '../src/stores/useStage1'

describe('Stage1ServiceStatus', () => {
  beforeEach(() => {
    resetStage1Status()
    authFetch.mockReset()
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    resetStage1Status()
  })

  it('features 全关时全部显示「未启用」', () => {
    const wrapper = mount(Stage1ServiceStatus, {
      props: { features: {}, autoLoad: false },
    })
    const items = wrapper.findAll('.st1-service')
    expect(items.length).toBe(8)
    for (const item of items) {
      expect(item.text()).toContain('未启用')
      expect(item.classes()).toContain('is-off')
    }
    expect(wrapper.find('.st1-connector').exists()).toBe(false)
  })

  it('按 features 如实显示已启用/未启用', () => {
    const wrapper = mount(Stage1ServiceStatus, {
      props: {
        features: { stage1_mcp: true, stage1_zotero: true, stage1_hybrid_retrieval: false },
        autoLoad: false,
      },
    })
    expect(wrapper.find('[data-key="stage1_mcp"]').text()).toContain('已启用')
    expect(wrapper.find('[data-key="stage1_zotero"]').text()).toContain('已启用')
    expect(wrapper.find('[data-key="stage1_hybrid_retrieval"]').text()).toContain('未启用')
    expect(wrapper.find('[data-key="stage1_provider_resilience"]').text()).toContain('未启用')
  })

  it('Zotero 连接器状态如实显示：未配置/未授权/不可用/mock 非真实连接/已连接', () => {
    const cases = [
      [{ state: 'disabled', provider: 'real' }, '未启用'],
      [{ state: 'not_configured', provider: 'real' }, '未配置'],
      [{ state: 'unauthorized', provider: 'real' }, '未授权'],
      [{ state: 'unavailable', provider: 'real' }, '不可用'],
      [{ state: 'mock', provider: 'mock' }, '非真实连接'],
      [{ state: 'ok', provider: 'real' }, '已连接'],
    ]
    for (const [connector, expected] of cases) {
      const wrapper = mount(Stage1ServiceStatus, {
        props: { features: { stage1_zotero: true }, connector, autoLoad: false },
      })
      const line = wrapper.find('.st1-connector')
      expect(line.exists()).toBe(true)
      expect(line.text()).toContain(expected)
      if (connector.provider === 'mock') {
        expect(line.text()).toContain('非真实连接')
        expect(line.text()).not.toContain('Mock')
        expect(line.attributes('data-provider')).toBe('mock')
      }
    }
  })

  it('store 读取 /api/health.features，并在 Zotero 开启时读取连接器状态', async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      json: async () => ({
        ok: true,
        features: { stage1_zotero: true, stage1_mcp: false },
      }),
    }))
    vi.stubGlobal('fetch', fetchMock)
    authFetch.mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({ state: 'not_configured', provider: 'real', mode: 'local_api' }),
    })

    await loadStage1Status({ force: true })
    expect(fetchMock).toHaveBeenCalled()
    expect(stage1Features.value.stage1_zotero).toBe(true)
    expect(stage1Features.value.stage1_mcp).toBe(false)
    expect(zoteroStatus.value.state).toBe('not_configured')
    expect(authFetch).toHaveBeenCalledWith('/api/connectors/zotero/status')

    const wrapper = mount(Stage1ServiceStatus, { props: { autoLoad: false } })
    expect(wrapper.find('[data-key="stage1_zotero"]').text()).toContain('已启用')
    expect(wrapper.find('.st1-connector').text()).toContain('未配置')
  })

  it('状态接口 404 时如实标「不可用（接口尚未注册）」，不假装已连接', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({
        ok: true,
        json: async () => ({ features: { stage1_zotero: true } }),
      })),
    )
    authFetch.mockResolvedValue({ ok: false, status: 404, json: async () => ({}) })
    await loadStage1Status({ force: true })
    expect(zoteroStatus.value.state).toBe('unavailable')
    expect(zoteroStatus.value.last_error).toContain('尚未注册')
  })

  it('health 取不到时不抛错、不把能力猜成已启用', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new Error('network down')
      }),
    )
    await loadStage1Status({ force: true })
    expect(stage1Features.value).toEqual({})
    const wrapper = mount(Stage1ServiceStatus, { props: { autoLoad: false } })
    await flushPromises()
    expect(wrapper.findAll('.st1-service').every((el) => el.text().includes('未启用'))).toBe(true)
  })
})
