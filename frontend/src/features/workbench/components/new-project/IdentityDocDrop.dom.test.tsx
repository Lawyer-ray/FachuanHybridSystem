// @vitest-environment jsdom
/**
 * 新建项目建档面板里的「贴证件自动填表」。
 *
 * 钉住四条：
 * 1. 粘贴一张营业执照就调识别端点，并把映射结果（名称/信用代码/法代/地址）回填；
 * 2. 识别失败（`success:false`）要在界面上给出**可读原因**，不许静默；
 * 3. 认出了证件类型但没读出字段时也要说清楚（不然人对着空表单以为功能坏了）；
 * 4. 请求抛错（超时等）同样要有可读文案。
 *
 * 只把 `recognizeIdentityDoc` 换成桩，`partyFromIdDoc` 用真实映射——回填字段的口径
 * 正是这条链路最容易写错的地方（信用代码 ≠ 身份证号那类），替身化就没意义了。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({ recognizeIdentityDoc: vi.fn() }))

// 识别实现已下沉到 `@/lib/identity-doc`（当事人库与工作台共用），mock 边界跟着它走：
// 只把 `recognizeIdentityDoc` 换成桩，`partyFromIdDoc` 保持真实映射。
vi.mock('@/lib/identity-doc', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  recognizeIdentityDoc: api.recognizeIdentityDoc,
}))

import { IdentityDocDrop } from './IdentityDocDrop'

const BUSINESS_LICENSE = {
  success: true,
  doc_type: 'business_license',
  confidence: 0.93,
  extracted_data: {
    company_name: '广州某某贸易有限公司', // privacy-allow 虚构企业
    credit_code: '91440101MA5XXXXXXX', // privacy-allow 虚构信用代码
    legal_representative: '林某某', // privacy-allow 虚构姓名
    address: '广州市天河区某某路 1 号',
  },
}

function pasteImage() {
  fireEvent.paste(document, {
    clipboardData: { items: [{ type: 'image/png', getAsFile: () => new File(['x'], 'license.png', { type: 'image/png' }) }] },
  })
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('IdentityDocDrop', () => {
  it('粘贴营业执照：回填名称/信用代码/法代/地址，并显示识别到的证件类型', async () => {
    api.recognizeIdentityDoc.mockResolvedValue(BUSINESS_LICENSE)
    const onRecognized = vi.fn()

    render(<IdentityDocDrop hint="粘贴营业执照" onRecognized={onRecognized} />)
    pasteImage()

    await waitFor(() =>
      expect(onRecognized).toHaveBeenCalledWith({
        clientType: 'legal',
        name: '广州某某贸易有限公司',
        idNumber: '91440101MA5XXXXXXX', // privacy-allow 虚构信用代码
        legalRepresentative: '林某某',
        legalRepresentativeIdNumber: '',
        phone: '',
        address: '广州市天河区某某路 1 号',
      }),
    )
    expect(await screen.findByText(/已识别：营业执照/)).toBeTruthy()
  })

  it('识别失败：显示后端给的原因，不回填', async () => {
    api.recognizeIdentityDoc.mockResolvedValue({
      success: false,
      doc_type: 'id_card',
      confidence: 0,
      extracted_data: {},
      error: '图片太模糊，认不出证件',
    })
    const onRecognized = vi.fn()

    render(<IdentityDocDrop hint="粘贴身份证" onRecognized={onRecognized} />)
    pasteImage()

    expect(await screen.findByText('图片太模糊，认不出证件')).toBeTruthy()
    expect(onRecognized).not.toHaveBeenCalled()
  })

  it('认出类型但没读出字段：说清楚，不回填空值', async () => {
    api.recognizeIdentityDoc.mockResolvedValue({
      success: true,
      doc_type: 'id_card',
      confidence: 0.4,
      extracted_data: { valid_date: '2030-01-01' },
    })
    const onRecognized = vi.fn()

    render(<IdentityDocDrop hint="粘贴身份证" onRecognized={onRecognized} />)
    pasteImage()

    expect(await screen.findByText(/没读出能填的字段/)).toBeTruthy()
    expect(onRecognized).not.toHaveBeenCalled()
  })

  it('请求抛错：给出可读文案，不静默', async () => {
    api.recognizeIdentityDoc.mockRejectedValue(new Error('请求超时'))
    const onRecognized = vi.fn()

    render(<IdentityDocDrop hint="粘贴身份证" onRecognized={onRecognized} />)
    pasteImage()

    expect(await screen.findByText('请求超时')).toBeTruthy()
    expect(onRecognized).not.toHaveBeenCalled()
  })
})
