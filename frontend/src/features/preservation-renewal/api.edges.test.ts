/**
 * 续封 API 客户端的**边界输入**（与 `api.test.ts` / `api.stream.test.ts` 互补）。
 *
 * 为什么这些断言值得存在：NDJSON 流的解析只做「拼行 + 分派」，写错不报错，
 * 只会**少报一段进度**或**把最后一行丢掉**——后者更严重：draft 恰好落在没有换行
 * 结尾的最后一片时不处理，用户看到的是「识别没有返回结果，请重试」，
 * 而其实后端已经识别成功（真机出现过一次，最后一片被切掉）。
 * 另外锁一句文案口径：后端业务失败若只回 `success:false` 而不带 message，
 * 前端必须给出「发到传输助手失败」，不能把空字符串抛出去让 toast 变成一片空白。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const kyMock = vi.hoisted(() => ({ post: vi.fn(), get: vi.fn(), delete: vi.fn() }))
vi.mock('@/lib/api', () => ({
  API_BASE_URL: '/api/v1',
  createApiClient: () => kyMock,
  UPLOAD_TIMEOUT_MS: 60_000,
}))
vi.mock('@/lib/download-ticket', () => ({ withDownloadTicket: vi.fn() }))

import { readDraftStream, sendRenewalToWechat } from './api'

function streamOf(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder()
  let index = 0
  return new ReadableStream<Uint8Array>({
    pull(controller) {
      if (index >= chunks.length) {
        controller.close()
        return
      }
      controller.enqueue(encoder.encode(chunks[index]))
      index += 1
    },
  })
}

beforeEach(() => {
  kyMock.post.mockReset()
})

describe('readDraftStream：边界输入', () => {
  it('空行被跳过，事件顺序不受影响', async () => {
    const seen: string[] = []
    await readDraftStream(
      streamOf(['\n', '{"stage":"读取文书…","percent":5}\n', '   \n', '{"draft":{"court_name":"X法院"}}\n']),
      (p) => seen.push(p.stage),
    )

    expect(seen).toEqual(['读取文书…'])
  })

  it('只有 stage 没有 percent 的事件按 0% 报（进度条不许出现 NaN 宽度）', async () => {
    const seen: Array<{ stage: string; percent: number }> = []
    await readDraftStream(streamOf(['{"stage":"AI 正在抽取"}\n', '{"draft":{"court_name":"X法院"}}\n']), (p) =>
      seen.push(p),
    )

    expect(seen).toEqual([{ stage: 'AI 正在抽取', percent: 0 }])
  })

  it('既不是 stage / draft / error 的事件被忽略（后端可能加心跳字段）', async () => {
    const seen: string[] = []
    const result = await readDraftStream(
      streamOf(['{"heartbeat":1}\n', '{"stage":"读取文书…","percent":5}\n', '{"draft":{"court_name":"X法院"}}\n']),
      (p) => seen.push(p.stage),
    )

    expect(seen).toEqual(['读取文书…'])
    expect(result.draft.court_name).toBe('X法院')
  })

  it('最后一片没有换行结尾也要处理（否则整次识别白跑）', async () => {
    // 第一片以换行结束、第二片是被网络切在行中的 draft，且流到此为止
    const result = await readDraftStream(
      streamOf(['{"stage":"读取文书…","percent":5}\n', '{"draft":{"court_name":"末尾法院"},"record_id":11}']),
      () => undefined,
    )

    expect(result.draft.court_name).toBe('末尾法院')
    expect(result.recordId).toBe(11)
  })
})

describe('sendRenewalToWechat：失败文案兜底', () => {
  it('后端只回 success:false 不带 message 时，抛固定文案（不许弹空白 toast）', async () => {
    kyMock.post.mockReturnValue({ json: () => Promise.resolve({ success: false, message: '' }) })

    await expect(sendRenewalToWechat(7)).rejects.toThrow('发到传输助手失败')
  })
})
