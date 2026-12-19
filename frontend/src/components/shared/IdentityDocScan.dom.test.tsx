// @vitest-environment jsdom
/**
 * IdentityDocScan（jsdom）：选图 / 拖入共用同一道类型+体积预检——非图片与超大文件就地报错、
 * 连预览都不生成、不外发识别；合规图片照旧外发。只把 `recognizeIdentityDoc` 换成桩。
 */
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({ recognizeIdentityDoc: vi.fn() }))
vi.mock('@/lib/identity-doc', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  // 识别结果固定「没认出来」：两个用例只看入口拦没拦，不看识别后的回填
  recognizeIdentityDoc: api.recognizeIdentityDoc.mockResolvedValue({
    success: false, doc_type: '', extracted_data: {}, confidence: 0,
  }),
}))

import { IdentityDocScan } from './IdentityDocScan'

// jsdom 没有 object URL：桩成可用，才能钉住「被拒的文件连预览都不生成」
const createObjectURL = vi.fn(() => 'blob:preview')
Object.defineProperty(URL, 'createObjectURL', { configurable: true, writable: true, value: createObjectURL })
Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, writable: true, value: vi.fn() })

function renderScan() {
  api.recognizeIdentityDoc.mockClear()
  createObjectURL.mockClear()
  const view = render(<IdentityDocScan hint="按 Ctrl/⌘+V 粘贴身份证照片" onRecognized={vi.fn()} />)
  const input = screen.getByLabelText('选择证件图片') as HTMLInputElement
  return { ...view, input, dropZone: input.parentElement! }
}

describe('IdentityDocScan 入口预检', () => {
  it('拖入 / 选图非图片：不外发识别、就地说明「这不是图片」，连预览都不生成', () => {
    const { input, dropZone } = renderScan()
    const note = () => new File(['x'], 'note.txt', { type: 'text/plain' })
    fireEvent.drop(dropZone, { dataTransfer: { files: [note()] } })
    // accept 只是文件框的过滤器（切成「所有文件」照样绕过），所以两条入口共用同一道守卫
    fireEvent.change(input, { target: { files: [note()] } })
    expect(api.recognizeIdentityDoc).not.toHaveBeenCalled()
    expect(createObjectURL).not.toHaveBeenCalled()
    expect(screen.getByText(/这不是图片/)).toBeTruthy()
  })

  it('超大图片本地拦下；合规图片照旧外发并出预览（守卫不误伤正常入口）', () => {
    const { dropZone, container } = renderScan()
    const huge = new File(['x'], 'huge.png', { type: 'image/png' })
    Object.defineProperty(huge, 'size', { value: 21 * 1024 * 1024 }) // 20MB 上限：21MB 必被拒
    fireEvent.drop(dropZone, { dataTransfer: { files: [huge] } })
    expect(api.recognizeIdentityDoc).not.toHaveBeenCalled()
    expect(screen.getByText(/超过 20MB/)).toBeTruthy()
    const picked = new File(['x'], 'id.png', { type: 'image/png' })
    fireEvent.drop(dropZone, { dataTransfer: { files: [picked] } })
    expect(api.recognizeIdentityDoc).toHaveBeenCalledTimes(1)
    expect(api.recognizeIdentityDoc.mock.calls[0]?.[0]).toBe(picked)
    expect(container.querySelector('img')).toBeTruthy()
  })
})
