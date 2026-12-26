/**
 * D-W3-2：前端块管理 / 视觉补读任务界面与 API 封装测试。
 *
 * 覆盖：API 路径与请求体、错误体解析（新 {detail,error_code} 兼容旧 {detail}）、
 * 块列表/筛选/分页/详情/编辑/修订/回滚/锁定/归档恢复/表格只读、
 * 视觉任务提交/列表/详情/取消/终态禁用/开关关闭提示/轮询与卸载清理、
 * 页面入口与路由。全部 mock authFetch，无真实网络、无模型调用。
 */

import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../src/auth', () => ({ authFetch: vi.fn() }))

import { authFetch } from '../src/auth'
import ChunkAdminPanel from '../src/components/ChunkAdminPanel.vue'
import VisionJobsPanel from '../src/components/VisionJobsPanel.vue'
import WeKnoraView from '../src/views/WeKnoraView.vue'
import { buildHash, parseHash } from '../src/router'
import {
  WeknoraApiError,
  archiveChunk,
  cancelVisionIngestJob,
  createVisionIngestJob,
  getChunk,
  getVisionIngestJob,
  listChunkRevisions,
  listChunks,
  listVisionIngestJobs,
  lockChunk,
  parseErrorBody,
  restoreChunk,
  rollbackChunk,
  updateChunk,
} from '../src/weknoraApi'
import {
  canArchiveChunk,
  canRollbackRevision,
  embeddingStatusLabel,
  errorText,
  indexStateLabel,
  isReadOnlyChunk,
  jobStatusLabel,
  reindexSummary,
} from '../src/weknoraText'

const readSrc = (rel) => readFileSync(resolve(process.cwd(), rel), 'utf8')

function ok(body, status = 200) {
  return { ok: true, status, json: async () => body }
}

function fail(body, status) {
  return { ok: false, status, json: async () => body }
}

const CHUNK_KEY = 'chk2:7:g2:paragraph:1:1:aaaa1111'
const TABLE_KEY = 'chk2:7:g2:table:1:2:bbbb2222'

const PARAGRAPH_CHUNK = {
  document_id: 7,
  chunk_key: CHUNK_KEY,
  chunk_type: 'paragraph',
  page: 1,
  ordinal: 1,
  text: '原始段落文本',
  markdown: '原始段落文本',
  revision: 2,
  status: 'active',
  editable: true,
  locked: false,
  index_state: 'fresh',
  generation: 'g2',
}

const TABLE_CHUNK = {
  document_id: 7,
  chunk_key: TABLE_KEY,
  chunk_type: 'table',
  page: 1,
  ordinal: 2,
  text: 'A B 1 2',
  markdown: '| A | B |',
  revision: 2,
  status: 'active',
  editable: false,
  table_protected: true,
  table_key: 'tbl:7:1',
  index_state: 'fresh',
  generation: 'g2',
}

const REVISIONS = [
  {
    chunk_key: CHUNK_KEY,
    revision: 2,
    action: 'edit',
    actor: 'user',
    note: '第一次修改',
    created_at: '2026-12-25T10:00:00Z',
    after_json: { text: '原始段落文本' },
  },
  {
    chunk_key: CHUNK_KEY,
    revision: 1,
    action: 'create',
    actor: 'system',
    created_at: '2026-12-25T09:00:00Z',
    after_json: { text: '更早的文本' },
  },
]

const JOB_QUEUED = {
  job_id: 5,
  document_id: 7,
  user_id: 1,
  status: 'queued',
  regions: [{ page: 1, bbox: null, kind: 'auto' }],
  provider: 'zhipu',
  model: 'glm-4v-flash',
  attempts: 0,
  max_attempts: 3,
  idempotency_key: null,
  created_at: '2026-12-25T10:00:00Z',
}

const JOB_FAILED = {
  ...JOB_QUEUED,
  job_id: 4,
  status: 'failed',
  error_code: 'provider_timeout',
  error_message: '视觉服务超时',
  attempts: 3,
  finished_at: '2026-12-25T10:05:00Z',
}

function mockChunks(overrides = {}) {
  authFetch.mockImplementation(async (url, init = {}) => {
    const method = (init.method || 'GET').toUpperCase()
    if (method === 'GET' && url.startsWith('/api/chunks?')) {
      if (overrides.list) return overrides.list(url)
      return ok({ items: [PARAGRAPH_CHUNK, TABLE_CHUNK], next_cursor: null, generation: 'g2' })
    }
    if (method === 'GET' && url.includes('/revisions')) {
      if (overrides.revisions) return overrides.revisions(url)
      return ok({ items: REVISIONS })
    }
    if (method === 'GET' && url.startsWith('/api/chunks/')) {
      const decoded = decodeURIComponent(url.split('?')[0])
      if (decoded.endsWith(TABLE_KEY)) return ok(TABLE_CHUNK)
      if (overrides.detail) return overrides.detail(url)
      return ok(PARAGRAPH_CHUNK)
    }
    if (method === 'PATCH' && url.startsWith('/api/chunks/')) {
      if (overrides.patch) return overrides.patch(url, init)
      return ok({
        chunk: { ...PARAGRAPH_CHUNK, text: '修改后的文本', revision: 3, index_state: 'fresh' },
        reindex: { synced: true, index_state: 'fresh', embedding_status: 'ready' },
      })
    }
    if (method === 'POST' && url.includes('/rollback')) {
      if (overrides.rollback) return overrides.rollback(url, init)
      return ok({
        chunk: { ...PARAGRAPH_CHUNK, text: '更早的文本', revision: 3, index_state: 'fresh' },
        reindex: { synced: true, index_state: 'fresh', embedding_status: 'ready' },
      })
    }
    if (method === 'POST' && url.includes('/lock')) {
      const body = JSON.parse(init.body || '{}')
      return ok({ ...PARAGRAPH_CHUNK, locked: Boolean(body.locked) })
    }
    if (method === 'POST' && url.includes('/archive')) {
      return ok({ ...PARAGRAPH_CHUNK, status: 'archived', index_state: 'stale' })
    }
    if (method === 'POST' && url.includes('/restore')) {
      return ok({ ...PARAGRAPH_CHUNK, status: 'active' })
    }
    return fail({ detail: '未预期的请求' }, 500)
  })
}

beforeEach(() => {
  authFetch.mockReset()
})

afterEach(() => {
  vi.useRealTimers()
})

// ---------------------------------------------------------------------------
// API 封装与错误解析
// ---------------------------------------------------------------------------

describe('weknoraApi：路径 / 查询 / 请求体', () => {
  it('块管理 8 个调用：编码 chunk_key、省略空查询、PATCH/rollback/lock 请求体正确', async () => {
    authFetch.mockResolvedValue(ok({ items: [], next_cursor: null, generation: null }))

    await listChunks({ documentId: 7, generation: '', chunkType: 'paragraph', status: undefined, limit: 50 })
    expect(authFetch.mock.calls[0][0]).toBe(
      '/api/chunks?document_id=7&chunk_type=paragraph&limit=50',
    )
    expect(authFetch.mock.calls[0][1].method).toBe('GET')

    await getChunk(CHUNK_KEY, { generation: 'g2' })
    expect(authFetch.mock.calls[1][0]).toBe(
      `/api/chunks/${encodeURIComponent(CHUNK_KEY)}?generation=g2`,
    )

    await listChunkRevisions(CHUNK_KEY, { limit: 50 })
    expect(authFetch.mock.calls[2][0]).toBe(
      `/api/chunks/${encodeURIComponent(CHUNK_KEY)}/revisions?limit=50`,
    )

    authFetch.mockResolvedValue(ok({ chunk: PARAGRAPH_CHUNK, reindex: {} }))
    await updateChunk(CHUNK_KEY, {
      text: '新文本',
      note: '备注',
      expectedRevision: 2,
      reindex: false,
      generation: 'g2',
    })
    const patchCall = authFetch.mock.calls[3]
    expect(patchCall[0]).toBe(`/api/chunks/${encodeURIComponent(CHUNK_KEY)}?generation=g2`)
    expect(patchCall[1].method).toBe('PATCH')
    expect(JSON.parse(patchCall[1].body)).toEqual({
      text: '新文本',
      note: '备注',
      expected_revision: 2,
      reindex: false,
    })

    await rollbackChunk(CHUNK_KEY, { revision: 1, expectedRevision: 2, generation: 'g2' })
    expect(authFetch.mock.calls[4][0]).toContain('/rollback')
    expect(JSON.parse(authFetch.mock.calls[4][1].body)).toEqual({
      revision: 1,
      expected_revision: 2,
    })

    await lockChunk(CHUNK_KEY, true, { generation: 'g2' })
    expect(authFetch.mock.calls[5][0]).toContain('/lock')
    expect(JSON.parse(authFetch.mock.calls[5][1].body)).toEqual({ locked: true })

    await archiveChunk(CHUNK_KEY)
    expect(authFetch.mock.calls[6][0]).toBe(`/api/chunks/${encodeURIComponent(CHUNK_KEY)}/archive`)
    await restoreChunk(CHUNK_KEY)
    expect(authFetch.mock.calls[7][0]).toBe(`/api/chunks/${encodeURIComponent(CHUNK_KEY)}/restore`)
  })

  it('视觉任务 4 个调用：提交体省略空幂等键、列表查询、详情与取消路径', async () => {
    authFetch.mockResolvedValue(ok(JOB_QUEUED, 202))

    await createVisionIngestJob({
      documentId: 7,
      regions: [{ page: 1, kind: 'auto' }],
      idempotencyKey: '  ',
    })
    expect(authFetch.mock.calls[0][0]).toBe('/api/vision/ingest-jobs')
    expect(authFetch.mock.calls[0][1].method).toBe('POST')
    expect(JSON.parse(authFetch.mock.calls[0][1].body)).toEqual({
      document_id: 7,
      regions: [{ page: 1, kind: 'auto' }],
    })

    authFetch.mockResolvedValue(ok({ items: [], next_cursor: null }))
    await listVisionIngestJobs({ documentId: 7, status: 'queued', limit: 20 })
    expect(authFetch.mock.calls[1][0]).toBe(
      '/api/vision/ingest-jobs?document_id=7&status=queued&limit=20',
    )

    authFetch.mockResolvedValue(ok(JOB_QUEUED))
    await getVisionIngestJob(5)
    expect(authFetch.mock.calls[2][0]).toBe('/api/vision/ingest-jobs/5')

    authFetch.mockResolvedValue(ok({ ...JOB_QUEUED, status: 'cancelled' }))
    await cancelVisionIngestJob(5)
    expect(authFetch.mock.calls[3][0]).toBe('/api/vision/ingest-jobs/5/cancel')
    expect(authFetch.mock.calls[3][1].method).toBe('POST')
  })

  it('错误体解析：新 {detail,error_code} 与旧 {detail} / 数组 detail 都兼容，errorText 带中文与 code', async () => {
    expect(parseErrorBody({ detail: '修订号已变化', error_code: 'revision_conflict' }, 409)).toEqual({
      detail: '修订号已变化',
      errorCode: 'revision_conflict',
      status: 409,
    })
    expect(parseErrorBody({ detail: '旧错误' }, 400)).toEqual({
      detail: '旧错误',
      errorCode: '',
      status: 400,
    })
    expect(parseErrorBody({ detail: [{ msg: '页码不合法' }, { msg: '区域为空' }] }, 422)).toEqual({
      detail: '页码不合法；区域为空',
      errorCode: '',
      status: 422,
    })

    authFetch.mockResolvedValueOnce(
      fail({ detail: '修订号已变化，请刷新后重试', error_code: 'revision_conflict' }, 409),
    )
    let caught = null
    try {
      await getChunk(CHUNK_KEY)
    } catch (err) {
      caught = err
    }
    expect(caught).toBeInstanceOf(WeknoraApiError)
    expect(caught.status).toBe(409)
    expect(caught.errorCode).toBe('revision_conflict')
    expect(errorText(caught)).toContain('修订号已变化')
    expect(errorText(caught)).not.toContain('revision_conflict')
  })
})

describe('weknoraText：状态文案与只读判据', () => {
  it('索引 / 向量 / 重索引三态与任务状态映射（全中文，不外露英文状态码）', () => {
    expect(indexStateLabel('fresh')).toBe('已同步')
    expect(indexStateLabel('stale')).toBe('待更新索引')
    expect(embeddingStatusLabel('ready')).toBe('向量已就绪')
    expect(embeddingStatusLabel('deferred')).toBe('向量稍后生成')
    expect(embeddingStatusLabel('skipped')).toBe('本次不重算向量')
    expect(reindexSummary({ synced: true, index_state: 'fresh', embedding_status: 'ready' })).toContain(
      '向量已就绪',
    )
    expect(
      reindexSummary({ synced: true, index_state: 'stale', embedding_status: 'deferred' }),
    ).toContain('稍后生成')
    expect(
      reindexSummary({ synced: true, index_state: 'stale', embedding_status: 'skipped' }),
    ).toContain('不重算向量')
    expect(jobStatusLabel('partial')).toBe('部分成功')
    expect(jobStatusLabel('cancelled')).toBe('已取消')
  })

  it('表格父块只读且不可归档；只有更早修订可回滚', () => {
    expect(isReadOnlyChunk(TABLE_CHUNK)).toBe(true)
    expect(isReadOnlyChunk(PARAGRAPH_CHUNK)).toBe(false)
    expect(canArchiveChunk(TABLE_CHUNK)).toBe(false)
    expect(canArchiveChunk(PARAGRAPH_CHUNK)).toBe(true)
    expect(canRollbackRevision(PARAGRAPH_CHUNK, { revision: 1 })).toBe(true)
    expect(canRollbackRevision(PARAGRAPH_CHUNK, { revision: 2 })).toBe(false)
    expect(canRollbackRevision(TABLE_CHUNK, { revision: 1 })).toBe(false)
  })
})

// ---------------------------------------------------------------------------
// 块管理界面
// ---------------------------------------------------------------------------

describe('ChunkAdminPanel：列表 / 筛选 / 分页 / 空错态', () => {
  it('按文档加载块列表，展示代/类型/状态/索引/锁定，表格块只读展示', async () => {
    mockChunks()
    const wrapper = mount(ChunkAdminPanel, { props: { documentId: 7 } })
    await flushPromises()

    expect(authFetch.mock.calls[0][0]).toContain('/api/chunks?document_id=7')
    expect(wrapper.find('[data-role="chunk-generation"]').text()).toContain('g2')
    const rows = wrapper.findAll('[data-role="chunk-row"]')
    expect(rows).toHaveLength(2)
    expect(rows[0].text()).toContain('段落')
    expect(rows[0].text()).toContain('已同步')
    expect(rows[0].text()).not.toContain('fresh')
    expect(rows[1].text()).toContain('表格父块')
    expect(rows[1].text()).toContain('第 1 页')
  })

  it('无文档编号时提示先输入，不请求接口；空列表显示空态', async () => {
    mockChunks({ list: () => ok({ items: [], next_cursor: null, generation: null }) })
    const empty = mount(ChunkAdminPanel, { props: { documentId: '' } })
    await flushPromises()
    expect(empty.find('[data-role="chunk-need-document"]').exists()).toBe(true)
    expect(authFetch).not.toHaveBeenCalled()

    const wrapper = mount(ChunkAdminPanel, { props: { documentId: 7 } })
    await flushPromises()
    expect(wrapper.find('[data-role="chunk-empty"]').exists()).toBe(true)
  })

  it('筛选与游标分页：应用筛选重置游标，下一页带 next_cursor，上一页回退', async () => {
    let page = 0
    mockChunks({
      list: (url) => {
        page += 1
        if (page === 1) return ok({ items: [PARAGRAPH_CHUNK], next_cursor: 'cur-1', generation: 'g2' })
        return ok({ items: [TABLE_CHUNK], next_cursor: null, generation: 'g2' })
      },
    })
    const wrapper = mount(ChunkAdminPanel, { props: { documentId: 7 } })
    await flushPromises()

    await wrapper.find('[data-role="chunk-next"]').trigger('click')
    await flushPromises()
    expect(authFetch.mock.calls[1][0]).toContain('cursor=cur-1')

    await wrapper.find('[data-role="chunk-prev"]').trigger('click')
    await flushPromises()
    expect(authFetch.mock.calls[2][0]).not.toContain('cursor=')

    const select = wrapper.find('select[aria-label="块类型"]')
    await select.setValue('table')
    await flushPromises()
    expect(authFetch.mock.calls[3][0]).toContain('chunk_type=table')
  })

  it('开关关闭 / 未迁移 / 404 都给出诚实中文提示，不伪造数据', async () => {
    mockChunks({
      list: () =>
        fail({ detail: 'WeKnora v2 功能未开启', error_code: 'feature_disabled' }, 409),
    })
    const off = mount(ChunkAdminPanel, { props: { documentId: 7 } })
    await flushPromises()
    expect(off.find('[data-role="chunk-blocked"]').text()).toContain('分块管理功能暂时关闭')
    expect(off.text()).not.toContain('feature_disabled')

    mockChunks({
      list: () => fail({ detail: '数据库尚未迁移', error_code: 'not_migrated' }, 409),
    })
    const migrated = mount(ChunkAdminPanel, { props: { documentId: 7 } })
    await flushPromises()
    expect(migrated.find('[data-role="chunk-blocked"]').text()).toContain('分块数据还没准备好')
    expect(migrated.text()).not.toContain('not_migrated')

    mockChunks({
      list: () => fail({ detail: '文档不存在或无权访问', error_code: 'document_not_found' }, 404),
    })
    const missing = mount(ChunkAdminPanel, { props: { documentId: 7 } })
    await flushPromises()
    expect(missing.find('[data-role="chunk-list-error"]').text()).toContain('文档不存在或无权访问')
  })
})

describe('ChunkAdminPanel：详情 / 编辑 / 修订 / 回滚 / 锁定 / 归档', () => {
  it('点块加载详情与修订历史，展示索引状态与修订倒序', async () => {
    mockChunks()
    const wrapper = mount(ChunkAdminPanel, { props: { documentId: 7 } })
    await flushPromises()
    await wrapper.findAll('[data-role="chunk-row"]')[0].trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-role="chunk-detail-key"]').text()).toBe(CHUNK_KEY)
    expect(wrapper.find('[data-role="chunk-index-state"]').text()).toBe('已同步')
    const revs = wrapper.findAll('[data-role="chunk-revision"]')
    expect(revs).toHaveLength(2)
    expect(revs[0].text()).toContain('修订 2')
    expect(revs[1].text()).toContain('修订 1')
    // 当前修订 2 的「回滚」按钮禁用，更早的修订 1 可用
    expect(revs[0].find('[data-role="chunk-rollback"]').attributes('disabled')).toBeDefined()
    expect(revs[1].find('[data-role="chunk-rollback"]').attributes('disabled')).toBeUndefined()
  })

  it('编辑非表格块：PATCH 带文本/备注/expected_revision/reindex，显示重索引结果并刷新修订', async () => {
    mockChunks()
    const wrapper = mount(ChunkAdminPanel, { props: { documentId: 7 } })
    await flushPromises()
    await wrapper.findAll('[data-role="chunk-row"]')[0].trigger('click')
    await flushPromises()

    await wrapper.find('textarea[aria-label="新文本"]').setValue('修改后的文本')
    await wrapper.find('input[aria-label="编辑备注"]').setValue('人工修订')
    await wrapper.find('[data-role="chunk-edit-form"]').trigger('submit')
    await flushPromises()

    const patchCall = authFetch.mock.calls.find(([, init]) => init && init.method === 'PATCH')
    expect(patchCall).toBeTruthy()
    expect(JSON.parse(patchCall[1].body)).toEqual({
      text: '修改后的文本',
      note: '人工修订',
      expected_revision: 2,
      reindex: true,
    })
    expect(wrapper.find('[data-role="reindex-result"]').text()).toContain('向量已就绪')
    expect(wrapper.find('[data-role="reindex-result"]').text()).toContain('已同步')
    expect(wrapper.find('[data-role="reindex-result"]').text()).not.toMatch(/ready|fresh/)
    expect(wrapper.find('[data-role="chunk-detail-text"]').text()).toBe('修改后的文本')
    expect(wrapper.find('[data-role="chunk-notice"]').text()).toContain('已保存修改')
  })

  it('空文本在本地拦截并给中文错误，不发 PATCH', async () => {
    mockChunks()
    const wrapper = mount(ChunkAdminPanel, { props: { documentId: 7 } })
    await flushPromises()
    await wrapper.findAll('[data-role="chunk-row"]')[0].trigger('click')
    await flushPromises()

    await wrapper.find('textarea[aria-label="新文本"]').setValue('   ')
    await wrapper.find('[data-role="chunk-edit-form"]').trigger('submit')
    await flushPromises()
    expect(wrapper.find('[data-role="chunk-error"]').text()).toContain('invalid_text')
    expect(authFetch.mock.calls.some(([, init]) => init && init.method === 'PATCH')).toBe(false)
  })

  it('表格父块只读：不出现编辑表单，归档/回滚禁用并提示走重新解析', async () => {
    mockChunks({
      revisions: () =>
        ok({
          items: [
            {
              chunk_key: TABLE_KEY,
              revision: 2,
              action: 'edit',
              actor: 'user',
              after_json: { text: 'A B 1 2' },
            },
            {
              chunk_key: TABLE_KEY,
              revision: 1,
              action: 'create',
              actor: 'system',
              after_json: { text: 'A B 1 2' },
            },
          ],
        }),
    })
    const wrapper = mount(ChunkAdminPanel, { props: { documentId: 7 } })
    await flushPromises()
    await wrapper.findAll('[data-role="chunk-row"]')[1].trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-role="chunk-edit-form"]').exists()).toBe(false)
    expect(wrapper.find('[data-role="readonly-hint"]').text()).toContain('表格父块只读')
    expect(wrapper.find('[data-role="readonly-hint"]').text()).toContain('重新解析')
    expect(wrapper.find('[data-role="chunk-archive"]').attributes('disabled')).toBeDefined()
    for (const button of wrapper.findAll('[data-role="chunk-rollback"]')) {
      expect(button.attributes('disabled')).toBeDefined()
    }
    // 表格父块允许锁定
    expect(wrapper.find('[data-role="chunk-lock"]').attributes('disabled')).toBeUndefined()
  })

  it('回滚到更早修订：POST rollback 带 revision/expected_revision，成功提示并显示新修订', async () => {
    mockChunks()
    const wrapper = mount(ChunkAdminPanel, { props: { documentId: 7 } })
    await flushPromises()
    await wrapper.findAll('[data-role="chunk-row"]')[0].trigger('click')
    await flushPromises()

    const rollbackButtons = wrapper.findAll('[data-role="chunk-rollback"]')
    await rollbackButtons[1].trigger('click')
    await flushPromises()

    const call = authFetch.mock.calls.find(([url]) => url.includes('/rollback'))
    expect(call).toBeTruthy()
    expect(JSON.parse(call[1].body)).toEqual({ revision: 1, expected_revision: 2 })
    expect(wrapper.find('[data-role="chunk-notice"]').text()).toContain('已回滚到修订 1')
    expect(wrapper.find('[data-role="chunk-detail-text"]').text()).toBe('更早的文本')
  })

  it('锁定 / 解锁 / 归档 / 恢复都调用对应端点并更新界面', async () => {
    mockChunks()
    const wrapper = mount(ChunkAdminPanel, { props: { documentId: 7 } })
    await flushPromises()
    await wrapper.findAll('[data-role="chunk-row"]')[0].trigger('click')
    await flushPromises()

    await wrapper.find('[data-role="chunk-lock"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-role="chunk-lock"]').text()).toBe('解锁')
    expect(wrapper.find('[data-role="chunk-notice"]').text()).toContain('已锁定')

    await wrapper.find('[data-role="chunk-lock"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-role="chunk-lock"]').text()).toBe('锁定')

    await wrapper.find('[data-role="chunk-archive"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-role="chunk-restore"]').exists()).toBe(true)
    expect(wrapper.find('[data-role="readonly-hint"]').text()).toContain('已归档')

    await wrapper.find('[data-role="chunk-restore"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-role="chunk-edit-form"]').exists()).toBe(true)
  })

  it('业务错误中文提示：修订冲突 / 不可编辑 / 参数错误', async () => {
    mockChunks({
      patch: () =>
        fail({ detail: '修订号已变化，请刷新后重试', error_code: 'revision_conflict' }, 409),
    })
    const wrapper = mount(ChunkAdminPanel, { props: { documentId: 7 } })
    await flushPromises()
    await wrapper.findAll('[data-role="chunk-row"]')[0].trigger('click')
    await flushPromises()
    await wrapper.find('textarea[aria-label="新文本"]').setValue('新文本')
    await wrapper.find('[data-role="chunk-edit-form"]').trigger('submit')
    await flushPromises()
    const error = wrapper.find('[data-role="chunk-error"]').text()
    expect(error).toContain('修订号已变化')
    expect(error).not.toContain('revision_conflict')
  })
})

// ---------------------------------------------------------------------------
// 视觉补读任务界面
// ---------------------------------------------------------------------------

function mockVision(overrides = {}) {
  authFetch.mockImplementation(async (url, init = {}) => {
    const method = (init.method || 'GET').toUpperCase()
    if (method === 'GET' && url.startsWith('/api/vision/ingest-jobs?')) {
      if (overrides.list) return overrides.list(url)
      return ok({ items: [], next_cursor: null })
    }
    if (method === 'POST' && url === '/api/vision/ingest-jobs') {
      if (overrides.create) return overrides.create(url, init)
      return ok({ ...JOB_QUEUED, job_id: 8 }, 202)
    }
    if (method === 'GET' && url.startsWith('/api/vision/ingest-jobs/')) {
      if (overrides.detail) return overrides.detail(url)
      return ok(JOB_QUEUED)
    }
    if (method === 'POST' && url.includes('/cancel')) {
      if (overrides.cancel) return overrides.cancel(url)
      return ok({ ...JOB_QUEUED, status: 'cancelled' })
    }
    return fail({ detail: '未预期的请求' }, 500)
  })
}

describe('VisionJobsPanel：提交 / 列表 / 详情 / 取消 / 开关', () => {
  it('提交任务：解析页/类型/坐标框与幂等键，POST 后展示受理与详情', async () => {
    mockVision()
    const wrapper = mount(VisionJobsPanel, {
      props: { documentId: 7, autoPoll: false },
    })
    await flushPromises()

    await wrapper.find('input[aria-label="第 1 个区域页码"]').setValue('2')
    await wrapper.find('select[aria-label="第 1 个区域类型"]').setValue('table')
    await wrapper.find('input[aria-label="第 1 个区域坐标框"]').setValue('0, 0, 10, 20')
    await wrapper.find('input[aria-label="请求编号"]').setValue('idem-1')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    const post = authFetch.mock.calls.find(
      ([url, init]) => url === '/api/vision/ingest-jobs' && init.method === 'POST',
    )
    expect(post).toBeTruthy()
    expect(JSON.parse(post[1].body)).toEqual({
      document_id: 7,
      regions: [{ page: 2, kind: 'table', bbox: [0, 0, 10, 20] }],
      idempotency_key: 'idem-1',
    })
    expect(wrapper.find('[data-role="vision-form-notice"]').text()).toContain('任务已受理')
    expect(wrapper.find('[data-role="vision-form-notice"]').text()).toContain('排队中')
    expect(wrapper.find('[data-role="vision-form-notice"]').text()).not.toContain('queued')
  })

  it('提交校验：非法页码/坐标框给中文错误且不发请求', async () => {
    mockVision()
    const wrapper = mount(VisionJobsPanel, {
      props: { documentId: 7, autoPoll: false },
    })
    await flushPromises()

    await wrapper.find('input[aria-label="第 1 个区域页码"]').setValue('0')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(wrapper.find('[data-role="vision-form-error"]').text()).toContain('页码必须是正整数')
    expect(authFetch.mock.calls.some(([url, init]) => init && init.method === 'POST')).toBe(false)

    await wrapper.find('input[aria-label="第 1 个区域页码"]').setValue('1')
    await wrapper.find('input[aria-label="第 1 个区域坐标框"]').setValue('1,2,3')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(wrapper.find('[data-role="vision-form-error"]').text()).toContain('坐标框不合法')
  })

  it('列表展示全部状态与错误中文标签；终态取消按钮禁用且不附内部错误码', async () => {
    mockVision({
      list: () => ok({ items: [JOB_QUEUED, JOB_FAILED], next_cursor: null }),
    })
    const wrapper = mount(VisionJobsPanel, {
      props: { documentId: 7, autoPoll: false },
    })
    await flushPromises()

    const rows = wrapper.findAll('[data-role="vision-job-row"]')
    expect(rows).toHaveLength(2)
    expect(rows[0].text()).toContain('排队中')
    expect(rows[0].text()).not.toContain('queued')
    expect(rows[1].text()).toContain('失败')
    expect(rows[1].text()).toContain('视觉服务超时')
    expect(rows[1].text()).not.toContain('failed')
    expect(rows[1].text()).not.toContain('provider_timeout')

    const cancelButtons = wrapper.findAll('[data-role="vision-cancel"]')
    expect(cancelButtons[0].attributes('disabled')).toBeUndefined()
    expect(cancelButtons[1].attributes('disabled')).toBeDefined()
    const term = wrapper.findAll('[data-role="vision-terminal-hint"]')[0].text()
    expect(term).toContain('已结束')
    expect(term).not.toContain('job_terminal')
  })

  it('点任务加载详情；取消 queued 任务调用 cancel 并更新状态', async () => {
    mockVision({
      list: () => ok({ items: [JOB_QUEUED], next_cursor: null }),
      detail: () => ok(JOB_QUEUED),
    })
    const wrapper = mount(VisionJobsPanel, {
      props: { documentId: 7, autoPoll: false },
    })
    await flushPromises()

    await wrapper.find('[data-role="vision-job-row"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('任务 #5')
    // 返工：不再把固定模型名摆给用户
    expect(wrapper.text()).not.toContain('zhipu')
    expect(wrapper.text()).not.toContain('glm-4v-flash')

    await wrapper.find('[data-role="vision-cancel"]').trigger('click')
    await flushPromises()
    const call = authFetch.mock.calls.find(([url]) => url === '/api/vision/ingest-jobs/5/cancel')
    expect(call).toBeTruthy()
    expect(wrapper.find('[data-role="vision-job-row"]').text()).toContain('已取消')
    expect(wrapper.find('[data-role="vision-job-row"]').text()).not.toContain('cancelled')
    expect(wrapper.find('[data-role="vision-cancel"]').attributes('disabled')).toBeDefined()
  })

  it('取消遇到终态竞态：显示 job_terminal 中文提示并刷新列表', async () => {
    mockVision({
      list: () => ok({ items: [JOB_QUEUED], next_cursor: null }),
      cancel: () =>
        fail({ detail: '任务已结束，不能再取消', error_code: 'job_terminal' }, 409),
    })
    const wrapper = mount(VisionJobsPanel, {
      props: { documentId: 7, autoPoll: false },
    })
    await flushPromises()
    await wrapper.find('[data-role="vision-cancel"]').trigger('click')
    await flushPromises()
    const error = wrapper.find('[data-role="vision-cancel-error"]').text()
    expect(error).toContain('任务已结束')
    expect(error).not.toContain('job_terminal')
  })

  it('开关关闭：POST 返回 vision_disabled 时显示诚实不可用提示并禁用提交', async () => {
    mockVision({
      create: () =>
        fail({ detail: 'WeKnora v2 视觉补读功能未开启', error_code: 'vision_disabled' }, 409),
    })
    const wrapper = mount(VisionJobsPanel, {
      props: { documentId: 7, autoPoll: false },
    })
    await flushPromises()
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    // 返工：显示人话，不裸露内部错误码
    expect(wrapper.find('[data-role="vision-disabled"]').text()).toContain('视觉补读功能暂时关闭')
    expect(wrapper.find('[data-role="vision-disabled"]').text()).not.toContain('vision_disabled')
    expect(wrapper.find('[data-role="vision-disabled"]').text()).toContain('已有任务仍可查看和取消')
    expect(wrapper.find('[data-role="vision-submit"]').attributes('disabled')).toBeDefined()
  })

  it('有进行中任务时轮询刷新，组件卸载后清理定时器', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    let calls = 0
    mockVision({
      list: () => {
        calls += 1
        return ok({ items: [JOB_QUEUED], next_cursor: null })
      },
    })
    const wrapper = mount(VisionJobsPanel, {
      props: { documentId: 7, pollMs: 1000, autoPoll: true },
    })
    await flushPromises()
    expect(calls).toBe(1)
    expect(wrapper.find('[data-role="vision-poll-hint"]').text()).toContain('自动刷新')

    await vi.advanceTimersByTimeAsync(1000)
    await flushPromises()
    expect(calls).toBeGreaterThanOrEqual(2)

    const beforeUnmount = calls
    wrapper.unmount()
    await vi.advanceTimersByTimeAsync(5000)
    await flushPromises()
    expect(calls).toBe(beforeUnmount)
  })
})

// ---------------------------------------------------------------------------
// 页面入口 / 路由 / 源码接线
// ---------------------------------------------------------------------------

describe('WeKnoraView 页面与入口', () => {
  it('输入文档编号应用到两个面板；非法编号给中文错误；切换页签', async () => {
    authFetch.mockImplementation(async (url) => {
      if (url.startsWith('/api/chunks?')) {
        return ok({ items: [PARAGRAPH_CHUNK, TABLE_CHUNK], next_cursor: null, generation: 'g2' })
      }
      if (url.startsWith('/api/vision/ingest-jobs')) {
        return ok({ items: [], next_cursor: null })
      }
      return fail({ detail: '未预期的请求' }, 500)
    })
    const wrapper = mount(WeKnoraView)
    await flushPromises()

    await wrapper.find('input[aria-label="文档编号"]').setValue('abc')
    await wrapper.find('[data-role="wk-apply-document"]').trigger('click')
    expect(wrapper.find('[data-role="wk-document-error"]').text()).toContain('正整数')
    expect(authFetch).not.toHaveBeenCalled()

    await wrapper.find('input[aria-label="文档编号"]').setValue('7')
    await wrapper.find('[data-role="wk-apply-document"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-role="wk-current-document"]').text()).toContain('7')
    expect(authFetch.mock.calls.some(([url]) => url.startsWith('/api/chunks?document_id=7'))).toBe(
      true,
    )

    await wrapper.find('[data-role="wk-tab-vision"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-role="wk-tab-vision"]').attributes('aria-selected')).toBe('true')
    expect(wrapper.find('[data-role="vision-refresh"]').exists()).toBe(true)
  })

  it('路由与入口接线：/#/weknora 可解析；App 挂载 WeKnoraView；阅读页有「块管理」入口', () => {
    expect(parseHash('#/weknora')).toEqual({ name: 'weknora', params: {} })
    expect(buildHash('weknora')).toBe('#/weknora')
    const app = readSrc('src/App.vue')
    expect(app).toContain("import WeKnoraView from './views/WeKnoraView.vue'")
    expect(app).toContain("view === 'weknora'")
    expect(app).toContain('<WeKnoraView />')
    const read = readSrc('src/views/ReadView.vue')
    expect(read).toContain('goWeKnora')
    expect(read).toContain("navigate('weknora')")
    expect(read).toContain('块管理')
  })
})
