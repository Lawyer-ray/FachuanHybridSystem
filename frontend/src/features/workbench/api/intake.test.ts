/**
 * 多当事人文书识别接口（`analyzePartiesIntake`）：POST 路径 + multipart（file + 可选 model）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => {
  const calls: Array<{ method: string; path: string; opts?: Record<string, unknown> }> = []
  let payload: unknown = {}
  const make = (method: string) => (path: string, opts?: Record<string, unknown>) => {
    calls.push({ method, path, opts })
    return { json: async () => payload }
  }
  return {
    calls,
    setPayload: (p: unknown) => {
      payload = p
    },
    factory: () => ({ get: make('GET'), post: make('POST'), put: make('PUT'), delete: make('DELETE') }),
  }
})

vi.mock('@/lib/api', () => ({ UPLOAD_TIMEOUT_MS: 300_000, createApiClient: h.factory }))

import { analyzePartiesIntake } from './intake'

beforeEach(() => {
  h.calls.length = 0
  h.setPayload({ verdict: { parties: [] }, document: {}, warnings: [], model: '' })
})

describe('analyzePartiesIntake', () => {
  it('POST intake/analyze-parties，用 FormData 带 file，并走上传超时', async () => {
    const file = new File(['x'], '判决书.png', { type: 'image/png' })
    await analyzePartiesIntake(file)

    const call = h.calls[0]
    expect(call).toMatchObject({ method: 'POST', path: 'intake/analyze-parties' })
    const body = call?.opts?.body
    expect(body).toBeInstanceOf(FormData)
    expect((body as FormData).get('file')).toBeInstanceOf(File)
    expect((body as FormData).has('model')).toBe(false)
    expect(call?.opts?.timeout).toBe(300_000)
  })

  it('传了 model 就一并放进 FormData', async () => {
    const file = new File(['x'], '判决书.pdf', { type: 'application/pdf' })
    await analyzePartiesIntake(file, 'm-1')
    expect((h.calls[0]?.opts?.body as FormData).get('model')).toBe('m-1')
  })
})
