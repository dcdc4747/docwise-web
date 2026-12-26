/**
 * 阶段1 展示态纯函数测试（D5，契约 §10）。
 *
 * 重点锁三件事：
 * 1. 没有后端 verified 状态时，绝不把「有出处」显示成「已核验」；
 * 2. 无依据拒答（没出处）与服务不可用（error）必须区分；
 * 3. 页码只能推导/取后端，推不出写「页码待定」；mock 不能显示成真实已连接。
 */

import { describe, expect, it } from 'vitest'

import {
  buildAnswerView,
  connectorStatusView,
  deriveAnswerStatus,
  deriveRetrievalStatus,
  evidenceStatusOf,
  featureStates,
  normalizeEvidence,
  pageOf,
} from '../src/stage1Status'

describe('stage1Status 纯函数', () => {
  it('pageOf：由 block_id 推导人读页码；推不出返回 null，不编', () => {
    expect(pageOf('p0_b1')).toBe(1)
    expect(pageOf('p12_b3')).toBe(13)
    expect(pageOf('weird-id')).toBeNull()
    expect(pageOf('', 0)).toBeNull()
    expect(pageOf('p2_b1', 7)).toBe(7)
  })

  it('evidenceStatusOf：只认有效枚举；缺省按来源推导（ocr → ocr_unverified，其余 unverified）', () => {
    expect(evidenceStatusOf('verified_text', '')).toBe('verified_text')
    expect(evidenceStatusOf('conflict', 'ocr')).toBe('conflict')
    expect(evidenceStatusOf('', 'ocr')).toBe('ocr_unverified')
    expect(evidenceStatusOf('', 'text-layer')).toBe('unverified')
    expect(evidenceStatusOf('bogus', '')).toBe('unverified')
  })

  it('normalizeEvidence：sources 只有 block_id 时一律未核验，且带页码标签', () => {
    const items = normalizeEvidence({ sources: ['p2_b4'] })
    expect(items).toHaveLength(1)
    expect(items[0]).toMatchObject({
      blockId: 'p2_b4',
      page: 3,
      status: 'unverified',
      statusLabel: '未核验',
      pageLabel: '第 3 页',
    })
  })

  it('normalizeEvidence：text_source=ocr 的出处显示 OCR 未核验 + 来源', () => {
    const items = normalizeEvidence({ sources: ['p1_b2'] }, { textSource: 'ocr' })
    expect(items[0].status).toBe('ocr_unverified')
    expect(items[0].statusLabel).toBe('OCR 未核验')
    expect(items[0].sourceLabel).toBe('OCR')
  })

  it('normalizeEvidence：无法解析页码写「页码待定」，不裸露块编号', () => {
    const items = normalizeEvidence({ sources: ['odd-block'] })
    expect(items[0].page).toBeNull()
    expect(items[0].pageLabel).toBe('页码待定')
  })

  it('normalizeEvidence：优先消费后端 evidence[]（含状态与来源）', () => {
    const items = normalizeEvidence({
      sources: ['p0_b1'],
      evidence: [
        {
          block_id: 'p0_b1',
          page: 1,
          evidence_status: 'visual_only',
          source: 'vision',
        },
      ],
    })
    expect(items[0]).toMatchObject({
      status: 'visual_only',
      statusLabel: '仅视觉补读',
      sourceLabel: '视觉补读',
    })
  })

  it('deriveAnswerStatus：有出处但未给核验状态 → 未核验（不吹成已核验）', () => {
    const view = deriveAnswerStatus({ text: '答案', sources: ['p0_b1'] })
    expect(view.kind).toBe('unverified')
    expect(view.label).toBe('有出处 · 未核验')
    expect(view.hint).toContain('不等于答案已被证实')
  })

  it('deriveAnswerStatus：只有 verified_* 证据才算已核验', () => {
    const view = deriveAnswerStatus({
      text: '答案',
      sources: ['p0_b1'],
      evidence: [{ block_id: 'p0_b1', evidence_status: 'verified_text' }],
    })
    expect(view.kind).toBe('verified')
    expect(view.label).toBe('已核验证据')
  })

  it('deriveAnswerStatus：证据冲突 → conflict', () => {
    const view = deriveAnswerStatus({
      text: '答案',
      sources: ['p0_b1'],
      evidence: [{ block_id: 'p0_b1', evidence_status: 'conflict' }],
    })
    expect(view.kind).toBe('conflict')
    expect(view.label).toBe('证据存在冲突')
  })

  it('deriveAnswerStatus：没有出处 → 无依据拒答（不是服务不可用）', () => {
    const view = deriveAnswerStatus({
      text: '给定文本中没有相关信息。',
      sources: [],
      done: true,
    })
    expect(view.kind).toBe('refused')
    expect(view.label).toBe('无依据拒答')
    expect(view.hint).toContain('不是服务不可用')
  })

  it('deriveAnswerStatus：有 error → 服务不可用（与拒答区分）', () => {
    const view = deriveAnswerStatus({
      text: '',
      sources: [],
      error: '模型服务限流了，等一会再试。',
    })
    expect(view.kind).toBe('unavailable')
    expect(view.label).toBe('服务不可用')
    expect(view.hint).toContain('不是「无依据拒答」')
  })

  it('deriveAnswerStatus：生成中且没有答案 → pending', () => {
    const view = deriveAnswerStatus({ text: '', sources: [], done: false })
    expect(view.kind).toBe('pending')
  })

  it('deriveRetrievalStatus：hybrid 正常不显示降级；degraded=true 如实显示降级原因', () => {
    const normal = deriveRetrievalStatus({
      mode: 'hybrid',
      retrieval: { used: 'hybrid_rerank', degraded: false, fallback_reason: null },
    })
    expect(normal.degraded).toBe(false)
    expect(normal.label).toBe('混合检索')

    const degraded = deriveRetrievalStatus({
      mode: 'fts',
      retrieval: {
        requested: 'auto',
        used: 'fts',
        degraded: true,
        fallback_reason: 'embedding_rate_limited',
      },
    })
    expect(degraded.degraded).toBe(true)
    expect(degraded.label).toBe('检索已降级')
    expect(degraded.detail).toContain('词法检索（FTS5）')
    expect(degraded.detail).toContain('嵌入服务限流')

    const rrf = deriveRetrievalStatus({
      mode: 'hybrid',
      retrieval: { used: 'hybrid_rrf', degraded: true, fallback_reason: 'rerank_timeout' },
    })
    expect(rrf.detail).toContain('融合排序（RRF）')
    expect(rrf.detail).toContain('重排服务超时')

    // 旧响应（没有 retrieval 字段）不报错、不显示降级
    expect(deriveRetrievalStatus({ mode: 'full_context' }).degraded).toBe(false)
    expect(deriveRetrievalStatus({}).degraded).toBe(false)
  })

  it('buildAnswerView 组合视图字段齐全', () => {
    const view = buildAnswerView(
      { text: '答', sources: ['p0_b1'], mode: 'fts', retrieval: { degraded: true, used: 'fts' } },
      { textSource: 'ocr' },
    )
    expect(view.answer.kind).toBe('unverified')
    expect(view.retrieval.degraded).toBe(true)
    expect(view.evidence[0].status).toBe('ocr_unverified')
  })

  it('featureStates：缺省一律未启用，不猜成已启用', () => {
    const items = featureStates({})
    expect(items.length).toBeGreaterThanOrEqual(6)
    expect(items.every((item) => item.enabled === false && item.text === '未启用')).toBe(true)
    const enabled = featureStates({ stage1_mcp: true, stage1_zotero: true })
    expect(enabled.find((i) => i.key === 'stage1_mcp').text).toBe('已启用')
    expect(enabled.find((i) => i.key === 'stage1_zotero').text).toBe('已启用')
    expect(enabled.find((i) => i.key === 'stage1_hybrid_retrieval').text).toBe('未启用')
  })

  it('connectorStatusView：状态如实映射，mock 永不显示为真实已连接', () => {
    expect(connectorStatusView({ state: 'disabled' }).label).toBe('未启用')
    expect(connectorStatusView({ state: 'not_configured' }).label).toBe('未配置')
    expect(connectorStatusView({ state: 'unauthorized' }).label).toBe('未授权')
    expect(connectorStatusView({ state: 'unavailable' }).label).toBe('不可用')
    const mock = connectorStatusView({ state: 'mock', provider: 'mock' })
    expect(mock.label).toContain('非真实连接')
    expect(mock.label).not.toContain('Mock')
    expect(mock.label).toContain('非真实连接')
    expect(mock.label).not.toBe('已连接')
    const okMock = connectorStatusView({ state: 'ok', provider: 'mock' })
    expect(okMock.label).toContain('非真实连接')
    const okReal = connectorStatusView({ state: 'ok', provider: 'real' })
    expect(okReal.label).toBe('已连接')
    const withError = connectorStatusView({
      state: 'not_configured',
      provider: 'real',
      last_error: '未配置 Zotero 本地 API：需本机安装 Zotero 7+ 并开启本地 API，同时设置 ZOTERO_LOCAL=true',
    })
    expect(withError.hint).toContain('文献管理软件')
    expect(withError.hint).not.toContain('ZOTERO_LOCAL')
  })
})
