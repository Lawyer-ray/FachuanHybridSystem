// @vitest-environment jsdom
/**
 * 小工具页 · 身份证正反面合并块测试（jsdom）。
 *
 * 钉住主流程与失败降级：
 * 1. 搜当事人 → 点候选选中（显示档案链接）→ 选正/反面图 → 合成成功给出预览/下载；
 * 2. 选中当事人后「归档到当事人」调 bindMergedIdentityDoc，成功/失败文案各一路；
 * 3. 自动找边失败（AUTO_DETECT_FAILED）展示两张临时图 + 重拍提示；
 * 4. 其它失败（通用 error / 缺 pdf_path / 抛错）给可读错误，不假装成功。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({
  listParties: vi.fn(),
  mergeIdCardPdf: vi.fn(),
  bindMergedIdentityDoc: vi.fn(),
}))

vi.mock('@/features/party', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>()
  return {
    ...actual,
    listParties: apiMock.listParties,
    mergeIdCardPdf: apiMock.mergeIdCardPdf,
    bindMergedIdentityDoc: apiMock.bindMergedIdentityDoc,
  }
})

import { IdentityMergeBlock } from './IdentityMergeBlock'

const PARTY_PAGE = {
  items: [
    {
      id: 7,
      name: '张某',
      phone: '13800138000', // privacy-allow
      client_type: 'natural',
      is_our_client: true,
      id_number: null,
      case_count: 0,
      contract_count: 0,
      identity_doc_status: 'none',
      duplicate_group: null,
      updated_at: '2026-01-01T00:00:00Z',
    },
  ],
  total: 1,
  page: 1,
  page_size: 50,
  facets: { total: 1, ours: 1, theirs: 0, with_cases: 0, duplicates: 0 },
}

function setup() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <IdentityMergeBlock />
    </QueryClientProvider>,
  )
}

function pickFiles() {
  const front = new File(['f'], 'front.jpg', { type: 'image/jpeg' })
  const back = new File(['b'], 'back.jpg', { type: 'image/jpeg' })
  fireEvent.change(screen.getByLabelText('正面图文件'), { target: { files: [front] } })
  fireEvent.change(screen.getByLabelText('反面图文件'), { target: { files: [back] } })
}

beforeEach(() => {
  vi.clearAllMocks()
  apiMock.listParties.mockResolvedValue(PARTY_PAGE)
  apiMock.mergeIdCardPdf.mockResolvedValue({
    success: true,
    pdf_path: 'identity_merge/merged.pdf',
    pdf_url: '/media/identity_merge/merged.pdf',
  })
  apiMock.bindMergedIdentityDoc.mockResolvedValue({ success: true, doc_id: 11 })
})

describe('IdentityMergeBlock 搜索与选人', () => {
  it('输入关键词后检索当事人，点候选选中并给出档案链接，可「换人」', async () => {
    setup()
    fireEvent.change(screen.getByLabelText('搜索当事人'), { target: { value: '张' } })

    // 防抖 250ms 后发请求
    await waitFor(() => expect(apiMock.listParties).toHaveBeenCalled(), { timeout: 1500 })
    expect(apiMock.listParties.mock.calls[0]?.[0]).toMatchObject({ keyword: '张', page: 1 })

    const candidate = await screen.findByRole('button', { name: /张某/ })
    fireEvent.click(candidate)

    expect(screen.getByText('张某')).toBeTruthy()
    expect(screen.getByRole('link', { name: '打开档案' }).getAttribute('href')).toBe('/clients/7')
    expect(screen.getByText('我方')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '换人' }))
    expect(screen.getByLabelText('搜索当事人')).toBeTruthy()
  })

  it('没有匹配当事人时给空态', async () => {
    apiMock.listParties.mockResolvedValue({ ...PARTY_PAGE, items: [], total: 0 })
    setup()
    fireEvent.change(screen.getByLabelText('搜索当事人'), { target: { value: '查无此人' } })
    expect(await screen.findByText('没有匹配的当事人', {}, { timeout: 1500 })).toBeTruthy()
  })
})

describe('IdentityMergeBlock 合成与归档', () => {
  it('选正反面图 → 合成成功展示预览/下载；归档到选中当事人成功给提示', async () => {
    setup()
    fireEvent.change(screen.getByLabelText('搜索当事人'), { target: { value: '张' } })
    fireEvent.click(await screen.findByRole('button', { name: /张某/ }, { timeout: 1500 }))

    // 未选齐两张图时合成按钮禁用
    const mergeBtn = screen.getByRole('button', { name: '合成 PDF' }) as HTMLButtonElement
    expect(mergeBtn.disabled).toBe(true)

    pickFiles()
    expect((screen.getByRole('button', { name: '合成 PDF' }) as HTMLButtonElement).disabled).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: '合成 PDF' }))

    expect(await screen.findByText('身份证 PDF 已生成')).toBeTruthy()
    expect(apiMock.mergeIdCardPdf).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('link', { name: '预览 PDF' }).getAttribute('href')).toBe(
      '/media/identity_merge/merged.pdf',
    )
    expect(screen.getByRole('link', { name: '下载 PDF' })).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: /归档到「张某」/ }))
    await waitFor(() => expect(apiMock.bindMergedIdentityDoc).toHaveBeenCalled())
    expect(apiMock.bindMergedIdentityDoc).toHaveBeenCalledWith({
      client_id: 7,
      pdf_path: 'identity_merge/merged.pdf',
    })
    expect(await screen.findByText(/已归档到「张某」的身份证档案/)).toBeTruthy()
  })

  it('没选当事人：成功区提示先选当事人才能归档（不渲染归档按钮）', async () => {
    setup()
    pickFiles()
    fireEvent.click(screen.getByRole('button', { name: '合成 PDF' }))
    expect(await screen.findByText('身份证 PDF 已生成')).toBeTruthy()
    expect(screen.queryByRole('button', { name: /归档到/ })).toBeNull()
    expect(screen.getByText('先选当事人才能归档')).toBeTruthy()
  })

  it('归档失败：显示后端 message，不显示成功提示', async () => {
    apiMock.bindMergedIdentityDoc.mockResolvedValue({ success: false, message: '该当事人已有身份证' })
    setup()
    fireEvent.change(screen.getByLabelText('搜索当事人'), { target: { value: '张' } })
    fireEvent.click(await screen.findByRole('button', { name: /张某/ }, { timeout: 1500 }))
    pickFiles()
    fireEvent.click(screen.getByRole('button', { name: '合成 PDF' }))
    await screen.findByText('身份证 PDF 已生成')
    fireEvent.click(screen.getByRole('button', { name: /归档到「张某」/ }))
    expect(await screen.findByText('该当事人已有身份证')).toBeTruthy()
  })

  it('归档抛错：errMessage 兜底文案', async () => {
    apiMock.bindMergedIdentityDoc.mockRejectedValue(new Error('网络断了'))
    setup()
    fireEvent.change(screen.getByLabelText('搜索当事人'), { target: { value: '张' } })
    fireEvent.click(await screen.findByRole('button', { name: /张某/ }, { timeout: 1500 }))
    pickFiles()
    fireEvent.click(screen.getByRole('button', { name: '合成 PDF' }))
    await screen.findByText('身份证 PDF 已生成')
    fireEvent.click(screen.getByRole('button', { name: /归档到「张某」/ }))
    expect(await screen.findByText(/网络断了/)).toBeTruthy()
  })

  it('自动找边失败：展示两张后端临时图与重拍提示', async () => {
    apiMock.mergeIdCardPdf.mockResolvedValue({
      success: false,
      error: 'AUTO_DETECT_FAILED',
      message: '无法自动检测身份证边缘，请手动选取四角',
      front_image_url: '/media/temp/7/front.jpg',
      back_image_url: '/media/temp/7/back.jpg',
    })
    setup()
    pickFiles()
    fireEvent.click(screen.getByRole('button', { name: '合成 PDF' }))

    expect(await screen.findByText(/自动找边失败/)).toBeTruthy()
    expect(screen.getByRole('img', { name: '身份证正面临时图' }).getAttribute('src')).toBe(
      '/media/temp/7/front.jpg',
    )
    expect(screen.getByRole('img', { name: '身份证反面临时图' }).getAttribute('src')).toBe(
      '/media/temp/7/back.jpg',
    )
    expect(screen.getByText('无法自动检测身份证边缘，请手动选取四角')).toBeTruthy()
  })

  it('通用合成失败与缺 pdf_path：都走错误文案，不出成功区', async () => {
    apiMock.mergeIdCardPdf.mockResolvedValue({ success: false, error: 'BAD_IMAGE', message: '图片太小' })
    setup()
    pickFiles()
    fireEvent.click(screen.getByRole('button', { name: '合成 PDF' }))
    expect(await screen.findByText('图片太小')).toBeTruthy()
    expect(screen.queryByText('身份证 PDF 已生成')).toBeNull()

    // 缺 pdf_path
    apiMock.mergeIdCardPdf.mockResolvedValue({ success: true })
    fireEvent.click(screen.getByRole('button', { name: '合成 PDF' }))
    expect(await screen.findByText('后端没有返回 PDF 路径，请重试')).toBeTruthy()
  })

  it('合成请求抛错：显示 errMessage 文案', async () => {
    apiMock.mergeIdCardPdf.mockRejectedValue(new Error('请求超时'))
    setup()
    pickFiles()
    fireEvent.click(screen.getByRole('button', { name: '合成 PDF' }))
    expect(await screen.findByText(/请求超时/)).toBeTruthy()
  })

  it('成功但后端没给 pdf_url：提示未返回地址', async () => {
    apiMock.mergeIdCardPdf.mockResolvedValue({ success: true, pdf_path: 'identity_merge/a.pdf' })
    setup()
    pickFiles()
    fireEvent.click(screen.getByRole('button', { name: '合成 PDF' }))
    expect(await screen.findByText('身份证 PDF 已生成')).toBeTruthy()
    expect(screen.getByText('后端未返回 PDF 地址')).toBeTruthy()
  })
})
