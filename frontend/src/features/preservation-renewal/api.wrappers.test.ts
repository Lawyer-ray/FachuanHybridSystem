// @vitest-environment jsdom
/**
 * 续封 API 客户端的薄封装层。
 *
 * 这一层没有业务逻辑，但它决定「请求打到哪个地址、带什么载荷、超时给多宽」——
 * 地址写错就是静默 404（本项目真踩过：router 挂载少了前缀）。所以逐条把
 * URL / 选项 / 返回值钉住，而不是只测一个能跑通。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const kyMock = vi.hoisted(() => ({
  post: vi.fn(),
  get: vi.fn(),
  delete: vi.fn(),
}))
const ticketMock = vi.hoisted(() => ({ withDownloadTicket: vi.fn() }))

vi.mock('@/lib/api', () => ({
  API_BASE_URL: '/api/v1',
  createApiClient: () => kyMock,
  UPLOAD_TIMEOUT_MS: 60_000,
}))
vi.mock('@/lib/download-ticket', () => ticketMock)

import type { RenewalDraft } from './types'

import {
  EXTRACT_TIMEOUT_MS,
  RENDER_TIMEOUT_MS,
  WECHAT_SEND_TIMEOUT_MS,
  deleteRecord,
  extractDraft,
  fetchPartyDiff,
  listRecords,
  loadRecordDraft,
  recordDownloadUrl,
  renderDraft,
  renderDraftAttached,
  sendRenewalToWechat,
  syncParties,
} from './api'

function chain<T>(value: T) {
  return { json: () => Promise.resolve(value), blob: () => Promise.resolve(value) }
}

const draft = { court_name: '示例法院' } as unknown as RenewalDraft

beforeEach(() => {
  kyMock.post.mockReset()
  kyMock.get.mockReset()
  kyMock.delete.mockReset()
  ticketMock.withDownloadTicket.mockReset()
})

describe('续封 API 客户端', () => {
  it('extractDraft：multipart 字段名必须是 files，超时给足 3 分钟', async () => {
    kyMock.post.mockReturnValue(chain(draft))

    const result = await extractDraft([new File(['a'], '裁定书.pdf')])

    expect(result).toBe(draft)
    const [path, options] = kyMock.post.mock.calls[0]!
    expect(path).toBe('extract')
    expect(options.timeout).toBe(EXTRACT_TIMEOUT_MS)
    expect((options.body as FormData).getAll('files')).toHaveLength(1)
    // 没关联案件就不发 case_id：后端看到空值才会跳过案件联系人
    expect((options.body as FormData).has('case_id')).toBe(false)
  })

  it('extractDraft：关联了案件就把 case_id 写进表单（后端靠它去拉 CaseContact）', async () => {
    kyMock.post.mockReturnValue(chain(draft))

    await extractDraft([new File(['a'], '裁定书.pdf')], 406)

    expect((kyMock.post.mock.calls[0]![1].body as FormData).get('case_id')).toBe('406')
  })

  it('renderDraft：POST render，拿 blob', async () => {
    const blob = new Blob(['x'])
    kyMock.post.mockReturnValue(chain(blob))

    expect(await renderDraft(draft)).toBe(blob)
    expect(kyMock.post.mock.calls[0]![0]).toBe('render')
    expect(kyMock.post.mock.calls[0]![1].json).toBe(draft)
  })

  it('renderDraftAttached：draft 序列化成字符串 + record_id + 原件', async () => {
    const blob = new Blob(['x'])
    kyMock.post.mockReturnValue(chain(blob))

    await renderDraftAttached(draft, [new File(['a'], 'a.pdf')], 12)

    const [path, options] = kyMock.post.mock.calls[0]!
    expect(path).toBe('render/attached')
    expect(options.timeout).toBe(RENDER_TIMEOUT_MS)
    const body = options.body as FormData
    expect(JSON.parse(body.get('draft') as string)).toEqual(draft)
    expect(body.get('record_id')).toBe('12')
    expect(body.getAll('files')).toHaveLength(1)
  })

  it('renderDraftAttached：没有 recordId 时不带该字段（MCP/脚本路径）', async () => {
    kyMock.post.mockReturnValue(chain(new Blob(['x'])))

    await renderDraftAttached(draft, [])

    expect((kyMock.post.mock.calls[0]![1].body as FormData).has('record_id')).toBe(false)
  })

  it('listRecords：status 为空时不带查询参数', async () => {
    kyMock.get.mockReturnValue(chain({ items: [], total: 0 }))

    await listRecords()

    expect(kyMock.get.mock.calls[0]![0]).toBe('records')
    expect(kyMock.get.mock.calls[0]![1].searchParams).toEqual({})
  })

  it('listRecords：带 status 时透传', async () => {
    kyMock.get.mockReturnValue(chain({ items: [], total: 0 }))

    await listRecords('success')

    expect(kyMock.get.mock.calls[0]![1].searchParams).toEqual({ status: 'success' })
  })

  it('loadRecordDraft：GET records/{id}/draft', async () => {
    kyMock.get.mockReturnValue(chain(draft))

    expect(await loadRecordDraft(5)).toBe(draft)
    expect(kyMock.get.mock.calls[0]![0]).toBe('records/5/draft')
  })

  it('recordDownloadUrl：走一次性下载票据', async () => {
    ticketMock.withDownloadTicket.mockResolvedValue('https://x/y?ticket=t')

    expect(await recordDownloadUrl(9)).toBe('https://x/y?ticket=t')
    expect(ticketMock.withDownloadTicket).toHaveBeenCalledWith(
      '/api/v1/documents/preservation-renewal/records/9/download',
    )
  })

  it('deleteRecord：DELETE records/{id}', async () => {
    kyMock.delete.mockReturnValue({ then: (fn: () => void) => Promise.resolve(fn()) })

    await deleteRecord(3)

    expect(kyMock.delete.mock.calls[0]![0]).toBe('records/3')
  })

  it('sendRenewalToWechat：POST records/{id}/send-wechat，回执原样返回', async () => {
    const receipt = { success: true, message: '已投递', chat_id: '文件传输助手', file_count: 1 }
    kyMock.post.mockReturnValue(chain(receipt))

    expect(await sendRenewalToWechat(7)).toBe(receipt)
    const [path, options] = kyMock.post.mock.calls[0]!
    expect(path).toBe('records/7/send-wechat')
    expect(options.timeout).toBe(WECHAT_SEND_TIMEOUT_MS)
  })

  it('sendRenewalToWechat：业务失败（200 + success:false）抛后端 message', async () => {
    kyMock.post.mockReturnValue(chain({ success: false, message: '微信未登录，请先在桌面端扫码' }))

    await expect(sendRenewalToWechat(7)).rejects.toThrow('微信未登录，请先在桌面端扫码')
  })

  it('fetchPartyDiff / syncParties：载荷与返回值', async () => {
    kyMock.post
      .mockReturnValueOnce(chain({ items: [{ client_id: 1 }] }))
      .mockReturnValueOnce(chain({ updated: 2 }))

    expect(await fetchPartyDiff(draft)).toEqual([{ client_id: 1 }])
    expect(kyMock.post.mock.calls[0]![0]).toBe('party-diff')
    expect(kyMock.post.mock.calls[0]![1].json).toBe(draft)

    expect(await syncParties([{ client_id: 1, fields: { address: 'x' } }])).toBe(2)
    expect(kyMock.post.mock.calls[1]![0]).toBe('party-sync')
    expect(kyMock.post.mock.calls[1]![1].json).toEqual({ items: [{ client_id: 1, fields: { address: 'x' } }] })
  })
})
