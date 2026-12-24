/**
 * 解耦期前端兼容测试（W2-D1）：可选 evidence[] / chunks[] 的消费与兼容回落。
 *
 * 锁三件事：
 * 1. 后端只给可选 chunks[]（无 evidence[]）时，展示态能由 chunks 推导出处；
 * 2. evidence[] 优先于 chunks[]，chunks[] 优先于旧 sources 兼容路径；
 * 3. 两个新字段都缺省时行为与既有路径一致（不报错、不伪造证据）。
 */

import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../src/auth', () => ({
  authFetch: vi.fn(),
}))

import { authFetch } from '../src/auth'
import {
  newThread,
  sendAgent,
  sendAgentStream,
  threadOf,
} from '../src/stores/useAgent'
import {
  buildAnswerView,
  deriveRetrievalStatus,
  normalizeChunks,
  normalizeEvidence,
} from '../src/stage1Status'

describe('可选 chunks[] 消费（W2-D1）', () => {
  beforeEach(() => {
    newThread()
    authFetch.mockReset()
  })

  it('无 evidence[] 时由 chunks[] 推导出处，优先 legacy_block_id', () => {
    const items = normalizeEvidence({
      chunks: [
        {
          chunk_key: 'chk:1:table:2:3:abcd1234',
          legacy_block_id: 'p1_b3',
          chunk_type: 'table',
          page: 2,
          evidence_status: 'unverified',
          source_channel: 'text-layer-backfill',
          table_number: 'E.5',
        },
      ],
    })
    expect(items).toHaveLength(1)
    expect(items[0]).toMatchObject({
      blockId: 'p1_b3',
      page: 2,
      status: 'unverified',
      statusLabel: '未核验',
      sourceLabel: '文字层回填',
    })
  })

  it('chunk 没有 legacy_block_id 时回落 chunk_key（不编造旧块号）', () => {
    const items = normalizeEvidence({
      chunks: [
        {
          chunk_key: 'chk:7:paragraph:1:1:deadbeef',
          page: 1,
          evidence_status: 'ocr_unverified',
          source_channel: 'ocr',
        },
      ],
    })
    expect(items[0].blockId).toBe('chk:7:paragraph:1:1:deadbeef')
    expect(items[0].status).toBe('ocr_unverified')
    expect(items[0].sourceLabel).toBe('OCR')
  })

  it('evidence[] 优先于 chunks[]；两者都缺省时回落到旧 sources 路径', () => {
    const withBoth = normalizeEvidence({
      evidence: [{ block_id: 'p0_b1', page: 1, evidence_status: 'unverified' }],
      chunks: [{ chunk_key: 'chk:1:paragraph:1:1:abcd', legacy_block_id: 'p0_b9' }],
    })
    expect(withBoth.map((row) => row.blockId)).toEqual(['p0_b1'])

    const legacy = normalizeEvidence({ sources: ['p2_b4'] })
    expect(legacy[0]).toMatchObject({ blockId: 'p2_b4', page: 3, status: 'unverified' })
  })

  it('normalizeChunks：映射只读摘要，缺字段给空值，不编造', () => {
    const rows = normalizeChunks({
      chunks: [
        {
          chunk_key: 'chk:1:table:2:3:abcd1234',
          legacy_block_id: 'p1_b3',
          chunk_type: 'table',
          page: 2,
          table_number: 'E.5',
          heading_path: ['1 Introduction'],
          evidence_status: 'unverified',
        },
        { chunk_key: '' },
      ],
    })
    expect(rows).toEqual([
      {
        chunkKey: 'chk:1:table:2:3:abcd1234',
        blockId: 'p1_b3',
        chunkType: 'table',
        page: 2,
        tableNumber: 'E.5',
        headingPath: ['1 Introduction'],
        evidenceStatus: 'unverified',
      },
    ])
    expect(normalizeChunks({})).toEqual([])
  })

  it('buildAnswerView 同时返回 evidence 与 chunks 摘要', () => {
    const view = buildAnswerView({
      text: '答案',
      done: true,
      sources: ['p0_b1'],
      chunks: [
        {
          chunk_key: 'chk:1:paragraph:1:1:abcd1234',
          legacy_block_id: 'p0_b1',
          page: 1,
          evidence_status: 'unverified',
          source_channel: 'text-layer',
        },
      ],
    })
    expect(view.evidence).toHaveLength(1)
    expect(view.chunks).toHaveLength(1)
    expect(view.chunks[0].blockId).toBe('p0_b1')
    expect(view.answer.kind).toBe('unverified')
  })

  it('检索降级文案识别新 used/fallback_reason（不吹成正常）', () => {
    const rrf = deriveRetrievalStatus({
      mode: 'fts',
      retrieval: {
        used: 'legacy_hybrid_rrf',
        degraded: true,
        fallback_reason: 'rerank_unavailable',
      },
    })
    expect(rrf.degraded).toBe(true)
    expect(rrf.detail).toContain('RRF')
    expect(rrf.detail).toContain('重排服务不可用')

    const adapter = deriveRetrievalStatus({
      mode: 'fts',
      retrieval: {
        used: 'fts',
        degraded: true,
        fallback_reason: 'legacy_adapter_error',
      },
    })
    expect(adapter.detail).toContain('旧检索适配器异常')
  })

  it('sendAgent 消费可选 evidence/chunks；缺省时保持空数组', async () => {
    authFetch.mockResolvedValueOnce({
      ok: true,
      status: 200,
      json: async () => ({
        answer: '答',
        sources: ['p0_b1'],
        evidence: [{ block_id: 'p0_b1', page: 1, evidence_status: 'unverified' }],
        chunks: [
          {
            chunk_key: 'chk:1:paragraph:1:1:abcd1234',
            legacy_block_id: 'p0_b1',
            page: 1,
            evidence_status: 'unverified',
          },
        ],
        mode: 'fts',
        retrieval: { requested: 'auto', used: 'fts', degraded: false, stages: [] },
      }),
    })
    await sendAgent('问题', { task_id: 1 })
    const turn = threadOf().messages[threadOf().messages.length - 1]
    expect(turn.evidence).toHaveLength(1)
    expect(turn.chunks).toHaveLength(1)
    expect(turn.chunks[0].legacy_block_id).toBe('p0_b1')
    expect(turn.mode).toBe('fts')

    authFetch.mockResolvedValueOnce({
      ok: true,
      status: 200,
      json: async () => ({ answer: '旧响应', sources: ['p0_b1'] }),
    })
    await sendAgent('问题二', { task_id: 1 })
    const legacyTurn = threadOf().messages[threadOf().messages.length - 1]
    expect(legacyTurn.chunks).toEqual([])
    expect(legacyTurn.evidence).toEqual([])
    expect(legacyTurn.sources).toEqual(['p0_b1'])
  })

  it('sendAgentStream 消费 final 帧的可选 retrieval/evidence/chunks（W3-D1）', async () => {
    const encoder = new TextEncoder()
    const finalFrame = {
      type: 'final',
      answer: '流式答案',
      sources: ['p0_b1'],
      dropped_sources: [],
      evidence: [
        { block_id: 'p0_b1', legacy_block_id: 'p0_b1', page: 1, evidence_status: 'unverified' },
      ],
      chunks: [
        {
          chunk_key: 'chk:1:paragraph:1:1:abcd1234',
          legacy_block_id: 'p0_b1',
          page: 1,
          evidence_status: 'unverified',
        },
      ],
      retrieval: { requested: 'auto', used: 'fts', degraded: false, stages: [] },
    }
    const body = new ReadableStream({
      start(controller) {
        controller.enqueue(encoder.encode(`data: ${JSON.stringify(finalFrame)}\n\n`))
        controller.close()
      },
    })
    authFetch.mockResolvedValueOnce({ ok: true, status: 200, body })
    await sendAgentStream('流式问题', { task_id: 1 })
    const turn = threadOf().messages[threadOf().messages.length - 1]
    expect(turn.text).toBe('流式答案')
    expect(turn.retrieval.used).toBe('fts')
    expect(turn.evidence).toHaveLength(1)
    expect(turn.chunks).toHaveLength(1)
    expect(turn.chunks[0].legacy_block_id).toBe('p0_b1')
  })
})
