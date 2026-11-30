import { describe, expect, it } from 'vitest'

import { readDraftStream } from './api'
import type { RenewalDraft } from './types'

/** 把若干段字节拼成一个 ReadableStream——模拟网络按任意位置分片。 */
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

const draft = {
  court_name: 'X法院',
  execution_number: '（20XX）粤01执恢1号',
  ruling_number: '',
  ruling_date: null,
  applicant: { name: '', client_type: 'legal', id_number: '', address: '', credit_code: '', legal_rep: '', phone: '' },
  respondents: [],
  measures: [],
  facts_paragraph: '',
  missing: [],
  warnings: [],
  degraded: false,
} as unknown as RenewalDraft

describe('readDraftStream', () => {
  it('逐行回报阶段，末行给 draft', async () => {
    const seen: Array<{ stage: string; percent: number }> = []
    const result = await readDraftStream(
      streamOf([
        '{"stage":"读取文书…","percent":5}\n',
        '{"stage":"已读完 1/1 份","percent":60}\n',
        `{"draft":${JSON.stringify(draft)},"record_id":7}\n`,
      ]),
      (progress) => seen.push(progress),
    )

    expect(result.draft.execution_number).toBe('（20XX）粤01执恢1号')
    expect(result.recordId).toBe(7)
    expect(seen).toEqual([
      { stage: '读取文书…', percent: 5 },
      { stage: '已读完 1/1 份', percent: 60 },
    ])
  })

  it('一条事件被网络劈成两半时也能拼回来', async () => {
    const raw = `{"stage":"AI 正在抽取案号、账户、冻结起止…","percent":62}\n{"draft":${JSON.stringify(draft)}}\n`
    const cut = Math.floor(raw.length / 3)
    const seen: string[] = []
    const result = await readDraftStream(
      streamOf([raw.slice(0, cut), raw.slice(cut, cut * 2), raw.slice(cut * 2)]),
      (progress) => seen.push(progress.stage),
    )

    expect(seen).toEqual(['AI 正在抽取案号、账户、冻结起止…'])
    expect(result.draft.court_name).toBe('X法院')
  })

  it('后端报错行直接抛出，不静默返回空草稿', async () => {
    await expect(
      readDraftStream(streamOf(['{"error":"OCR 失败"}\n']), () => undefined),
    ).rejects.toThrow('OCR 失败')
  })

  it('流里没有 draft 视为失败（否则会拿一个 undefined 去渲染）', async () => {
    await expect(
      readDraftStream(streamOf(['{"stage":"读取文书…","percent":5}\n']), () => undefined),
    ).rejects.toThrow('识别没有返回结果')
  })
})
