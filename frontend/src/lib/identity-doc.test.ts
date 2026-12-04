/**
 * 证件识别 API 的**请求口径**与**超时**。
 *
 * 为什么值得单独钉：这一层只有一行调用，但 2026-12-01 的真实事故就死在这里——
 * 后端走云端 PaddleOCR（提交 Job → 轮询），一张身份证实测 **77 秒**，而 `clientApi`
 * 吃的是 ky 默认 10s。前端 10 秒抛 `TimeoutError` 显示「请求超时，请稍后重试」，
 * 后端 77 秒后其实识别成功，结果被白扔（见 `identity-doc.ts` 里
 * `IDENTITY_RECOGNIZE_TIMEOUT_MS` 的注释）。所以这里要钉死两件事：
 * 1. **超时必须显式给且远大于 10s** —— 谁把它删回去，这条用例当场红；
 * 2. `doc_type` 是**查询参数**（admin 也这么发），塞进 FormData 后端会静默忽略。
 */
import { describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => {
  interface Call {
    method: string
    path: string
    opts?: {
      body?: FormData
      searchParams?: Record<string, string>
      timeout?: number
      retry?: number
      signal?: AbortSignal
    }
  }
  const calls: Call[] = []
  const fake = {
    get: (path: string, opts?: Call['opts']) => {
      calls.push({ method: 'get', path, opts })
      return { json: async () => ({}) }
    },
    post: (path: string, opts?: Call['opts']) => {
      calls.push({ method: 'post', path, opts })
      return { json: async () => ({ success: true, doc_type: 'id_card', extracted_data: {}, confidence: 1 }) }
    },
  }
  return { calls, fake }
})

// 客户端工厂换成桩：实现文件在模块加载期就建好 `/api/v1/client` 客户端，
// 桩掉 `createApiClient` 即可拦下全部调用，不用碰 ky。
vi.mock('./api', () => ({ createApiClient: () => h.fake }))

import { IDENTITY_RECOGNIZE_TIMEOUT_MS, partyFromIdDoc, recognizeIdentityDoc } from './identity-doc'

const lastCall = () => h.calls[h.calls.length - 1]!

describe('recognizeIdentityDoc', () => {
  it('走 identity-doc/recognize，POST + 不自动重试', async () => {
    await recognizeIdentityDoc(new Blob([new Uint8Array([1, 2, 3])], { type: 'image/png' }))
    expect(lastCall()).toMatchObject({ method: 'post', path: 'identity-doc/recognize' })
    expect(lastCall().opts?.retry).toBe(0)
  })

  it('超时远大于 ky 默认 10s（这条就是 2026-12-01 的 77s 事故）', async () => {
    await recognizeIdentityDoc(new Blob(['x']))
    expect(lastCall().opts?.timeout).toBe(IDENTITY_RECOGNIZE_TIMEOUT_MS)
    // 后端实测最坏 77s，留余量 → 必须 >= 90s；同时钉住「别退化成 10s」
    expect(IDENTITY_RECOGNIZE_TIMEOUT_MS).toBeGreaterThanOrEqual(90_000)
  })

  it('doc_type 走查询参数，默认 auto；传了就跟着传', async () => {
    await recognizeIdentityDoc(new Blob(['x']))
    expect(lastCall().opts?.searchParams).toEqual({ doc_type: 'auto' })
    // 曾经塞进 FormData —— 后端签名是 query 参数，那样传等于永远 auto
    expect(lastCall().opts?.body?.get('doc_type')).toBeNull()

    await recognizeIdentityDoc(new Blob(['x']), { docType: 'business_license' })
    expect(lastCall().opts?.searchParams).toEqual({ doc_type: 'business_license' })
  })

  it('文件留在 FormData 的 file 字段：File 用原名，Blob 补 paste.png', async () => {
    await recognizeIdentityDoc(new File([new Uint8Array([1])], '身份证.jpg', { type: 'image/jpeg' }))
    expect((lastCall().opts?.body?.get('file') as File).name).toBe('身份证.jpg')

    await recognizeIdentityDoc(new Blob([new Uint8Array([1])], { type: 'image/png' }))
    expect((lastCall().opts?.body?.get('file') as File).name).toBe('paste.png')
  })

  it('signal / timeout 可由调用方覆盖（换图中断、单测）', async () => {
    const controller = new AbortController()
    await recognizeIdentityDoc(new Blob(['x']), { signal: controller.signal, timeoutMs: 5_000 })
    expect(lastCall().opts?.signal).toBe(controller.signal)
    expect(lastCall().opts?.timeout).toBe(5_000)
  })
})

describe('partyFromIdDoc', () => {
  it('身份证 → 自然人：姓名 / 证件号 / 住址 / 电话', () => {
    expect(
      partyFromIdDoc({
        success: true,
        doc_type: 'id_card',
        confidence: 0.9,
        extracted_data: { name: '张某某', id_number: '81030019961226019X', address: '广东省…', phone: '138****0000' },
      }),
    ).toEqual({
      clientType: 'natural',
      name: '张某某',
      idNumber: '81030019961226019X',
      legalRepresentative: '',
      legalRepresentativeIdNumber: '',
      phone: '138****0000',
      address: '广东省…',
    })
  })

  it('营业执照 → 法人：公司名 / 信用代码 / 法定代表人', () => {
    expect(
      partyFromIdDoc({
        success: true,
        doc_type: 'business_license',
        confidence: 0.9,
        extracted_data: { company_name: '某某电器有限公司', credit_code: '91440101MA5XXXXX0A', legal_person: '张三' },
      }),
    ).toEqual({
      clientType: 'legal',
      name: '某某电器有限公司',
      idNumber: '91440101MA5XXXXX0A',
      legalRepresentative: '张三',
      legalRepresentativeIdNumber: '',
      phone: '',
      address: '',
    })
  })

  it('单独一张法人身份证只补法定代表人，不改当事人类型', () => {
    expect(
      partyFromIdDoc({
        success: true,
        doc_type: 'legal_rep_id_card',
        confidence: 0.9,
        extracted_data: { name: '张三', id_number: '4401…' },
      }),
    ).toMatchObject({
      clientType: null,
      name: '',
      idNumber: '',
      legalRepresentative: '张三',
      legalRepresentativeIdNumber: '4401…',
    })
  })

  it('字段缺失一律空串（表单留空交给用户手填，不塞 undefined）', () => {
    expect(
      partyFromIdDoc({ success: true, doc_type: 'id_card', confidence: 0, extracted_data: {} }),
    ).toMatchObject({ name: '', idNumber: '', phone: '', address: '' })
  })
})
