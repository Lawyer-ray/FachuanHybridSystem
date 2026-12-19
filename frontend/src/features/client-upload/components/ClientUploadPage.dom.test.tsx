// @vitest-environment jsdom
/**
 * ClientUploadPage 交互测试（jsdom）。
 *
 * 这是客户（非律师）看到的唯一页面，文案与禁用态要经得起「不解释就点不动」：
 * - 三态：加载中 / 链接无效 / 正常；
 * - 已关闭的三种原因各给各的提示，且不渲染上传区；
 * - 选文件后按钮文案变成「提交 N 个文件」，未选时说明为什么不能点；
 * - 同名同大小重复选择去重（拖两次不该传两遍）；
 * - 提交成功后清空未选列表并回读已传列表。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { HTTPError } from 'ky'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const { getLinkInfo, listUploadedFiles, uploadFiles, downloadResultFile, currentToken } = vi.hoisted(() => ({
  getLinkInfo: vi.fn(),
  listUploadedFiles: vi.fn(),
  uploadFiles: vi.fn(),
  downloadResultFile: vi.fn(),
  // 可变：/u/:token 只改参数不换组件实例，换链接场景复用的是同一个实例
  currentToken: { value: 'tok-1' },
}))

vi.mock('react-router', () => ({
  useParams: () => ({ token: currentToken.value }),
  Link: ({ to, children, ...rest }: { to: string; children: React.ReactNode }) => (
    <a href={to} {...rest}>
      {children}
    </a>
  ),
}))
vi.mock('../api', () => ({ getLinkInfo, listUploadedFiles, uploadFiles, downloadResultFile }))

import { ClientUploadPage } from './ClientUploadPage'

const info = {
  title: '请上传本次诉讼材料',
  lawyer_name: '李律师',
  contract_name: '某施工合同纠纷',
  client_name: '张三公司',
  note: '请提供合同原件扫描件',
  state: 'open' as const,
  remaining_bytes: 1024 * 1024,
}

const pdf = (name: string, size = 2048) => new File(['x'.repeat(size)], name, { type: 'application/pdf' })

/** 与线上同形的失败：404 是后端 `_link_from_header` 的答复，其余是传输层错误 */
const httpError = (status: number) =>
  new HTTPError(new Response(null, { status }), new Request('http://localhost/api/v1/public/material-link'), {} as never)
const transportError = (name: 'TimeoutError' | 'NetworkError') => Object.assign(new Error(name), { name })

/** 项目文件夹链接 + 「律师回复」名录（下载按钮只在这组渲染） */
async function renderReplies(files: { filename: string; size: number }[]) {
  getLinkInfo.mockResolvedValue({ ...info, folder_mode: true, target_subpath: '客户来稿' })
  listUploadedFiles.mockResolvedValue(files.map((f) => ({ ...f, source: 'reply', subpath: '' })))
  render(<ClientUploadPage />)
  await waitFor(() => expect(screen.getByText(`律师回复的文件（${files.length}）`)).toBeTruthy())
}

const replyButtons = () => screen.getAllByRole('button', { name: /下载/ }) as HTMLButtonElement[]

function selectFiles(files: File[]) {
  const input = document.querySelector('input[type="file"]') as HTMLInputElement
  Object.defineProperty(input, 'files', { value: files, configurable: true })
  fireEvent.change(input)
}

beforeEach(() => {
  vi.clearAllMocks()
  currentToken.value = 'tok-1'
  getLinkInfo.mockResolvedValue(info)
  listUploadedFiles.mockResolvedValue([])
  uploadFiles.mockResolvedValue({ files: [{ filename: 'a.pdf' }] })
  downloadResultFile.mockResolvedValue(new Blob(['x']))
})

describe('ClientUploadPage', () => {
  it('加载中显示「正在打开…」', () => {
    getLinkInfo.mockReturnValue(new Promise(() => {}))
    listUploadedFiles.mockReturnValue(new Promise(() => {}))
    render(<ClientUploadPage />)
    expect(screen.getByText('正在打开…')).toBeTruthy()
  })

  it('链接信息 404：给「链接不存在或已关闭」，不渲染上传区', async () => {
    getLinkInfo.mockRejectedValue(httpError(404))
    render(<ClientUploadPage />)
    await waitFor(() => expect(screen.getByText('链接不存在或已关闭')).toBeTruthy())
    expect(screen.queryByText(/点击选择文件/)).toBeNull()
  })

  it('非 404 失败（超时/断网）：不误报链接失效，给原因且可重试', async () => {
    getLinkInfo
      .mockRejectedValueOnce(transportError('TimeoutError'))
      .mockRejectedValueOnce(transportError('NetworkError'))
      .mockResolvedValue(info)
    render(<ClientUploadPage />)
    await waitFor(() => expect(screen.getByText('请求超时，请稍后重试')).toBeTruthy())
    expect(screen.queryByText('链接不存在或已关闭')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: '重新加载' }))
    await waitFor(() => expect(screen.getByText('网络异常，请检查网络后重试')).toBeTruthy())

    fireEvent.click(screen.getByRole('button', { name: '重新加载' }))
    await waitFor(() => expect(screen.getByText('请上传本次诉讼材料')).toBeTruthy())
  })

  it('同一实例换 token：坏链接后切到有效链接会恢复正常态', async () => {
    getLinkInfo.mockRejectedValueOnce(httpError(404))
    const { rerender } = render(<ClientUploadPage />)
    await waitFor(() => expect(screen.getByText('链接不存在或已关闭')).toBeTruthy())

    currentToken.value = 'tok-2'
    rerender(<ClientUploadPage />)
    await waitFor(() => expect(screen.getByText('请上传本次诉讼材料')).toBeTruthy())
    expect(screen.queryByText('链接不存在或已关闭')).toBeNull()
  })

  it('正常态：标题、来源说明与剩余容量都展示', async () => {
    render(<ClientUploadPage />)
    await waitFor(() => expect(screen.getByText('请上传本次诉讼材料')).toBeTruthy())
    expect(screen.getByText(/李律师律师 · 某施工合同纠纷 · 张三公司/)).toBeTruthy()
    expect(screen.getByText('请提供合同原件扫描件')).toBeTruthy()
    expect(screen.getByText(/剩余容量/)).toBeTruthy()
  })

  it('上传区提示里的容量数字来自常量，渲染文案不变', async () => {
    render(<ClientUploadPage />)
    await waitFor(() =>
      expect(
        screen.getByText(
          '支持 PDF / Word / Excel / PPT / 图片 / 压缩包；单个文件 ≤ 1024MB，压缩包 ≤ 1024MB',
        ),
      ).toBeTruthy(),
    )
  })

  it.each([
    ['expired', '链接已过期，请联系律师重新获取链接'],
    ['revoked', '链接已作废，请联系律师重新获取链接'],
    ['full', '链接已收满，请联系律师重新获取链接'],
  ])('state=%s 时提示各自的原因且不渲染上传区', async (state, text) => {
    getLinkInfo.mockResolvedValue({ ...info, state })
    render(<ClientUploadPage />)
    await waitFor(() => expect(screen.getByText(text)).toBeTruthy())
    expect(screen.queryByText(/点击选择文件/)).toBeNull()
  })

  it('未选文件：按钮禁用且文案说明原因', async () => {
    render(<ClientUploadPage />)
    await waitFor(() => expect(screen.getByText('请先选择文件')).toBeTruthy())
    expect((screen.getByRole('button', { name: /请先选择文件/ }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('选文件后：列出文件名，按钮文案带数量，可单条移除', async () => {
    render(<ClientUploadPage />)
    await waitFor(() => expect(screen.getByText(/点击选择文件/)).toBeTruthy())

    selectFiles([pdf('合同.pdf'), pdf('证据.pdf')])
    await waitFor(() => expect(screen.getByText('提交 2 个文件')).toBeTruthy())
    expect(screen.getByText('合同.pdf')).toBeTruthy()

    const removeButtons = screen.getAllByRole('button', { name: '移除' })
    fireEvent.click(removeButtons[0] as HTMLElement)
    await waitFor(() => expect(screen.getByText('提交 1 个文件')).toBeTruthy())
    expect(screen.queryByText('合同.pdf')).toBeNull()
  })

  it('同名同大小的文件重复选择只保留一份', async () => {
    render(<ClientUploadPage />)
    await waitFor(() => expect(screen.getByText(/点击选择文件/)).toBeTruthy())

    selectFiles([pdf('合同.pdf', 10)])
    await waitFor(() => expect(screen.getByText('提交 1 个文件')).toBeTruthy())
    selectFiles([pdf('合同.pdf', 10)])
    await waitFor(() => expect(screen.getByText('提交 1 个文件')).toBeTruthy())
  })

  it('拖放也走同一收件逻辑', async () => {
    render(<ClientUploadPage />)
    await waitFor(() => expect(screen.getByText(/点击选择文件/)).toBeTruthy())

    const zone = screen.getByText('点击选择文件，或把文件拖到这里').closest('section') as HTMLElement
    fireEvent.drop(zone, { dataTransfer: { files: [pdf('拖进来的.pdf')] } })
    await waitFor(() => expect(screen.getByText('提交 1 个文件')).toBeTruthy())
  })

  it('备注框带可访问名称：读屏与语音控制能按名称定位该字段', async () => {
    render(<ClientUploadPage />)
    await waitFor(() => expect(screen.getByText(/点击选择文件/)).toBeTruthy())
    expect(screen.getByRole('textbox', { name: /给律师的备注/ })).toBeTruthy()
  })

  it('提交成功：回读已传列表，清空待选与备注，提示已提交份数', async () => {
    listUploadedFiles
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce([{ filename: 'a.pdf', size: 2048 }])
    render(<ClientUploadPage />)
    await waitFor(() => expect(screen.getByText(/点击选择文件/)).toBeTruthy())

    selectFiles([pdf('a.pdf')])
    fireEvent.click(screen.getByRole('textbox'))
    fireEvent.change(screen.getByRole('textbox'), { target: { value: '第一批证据' } })
    await waitFor(() => expect(screen.getByText('提交 1 个文件')).toBeTruthy())

    fireEvent.click(screen.getByRole('button', { name: /提交 1 个文件/ }))

    await waitFor(() => expect(screen.getByText(/已提交 1 份材料/)).toBeTruthy())
    expect(uploadFiles).toHaveBeenCalledWith('tok-1', [expect.any(File)], '第一批证据', expect.any(Function))
    expect(screen.getByText('已提交的材料（1）')).toBeTruthy()
    expect((screen.getByRole('textbox') as HTMLTextAreaElement).value).toBe('')
  })

  it('提交成功后页脚剩余容量换成服务端返回的新额度', async () => {
    uploadFiles.mockResolvedValue({ files: [{ filename: 'a.pdf' }], remaining_bytes: 0 })
    render(<ClientUploadPage />)
    await waitFor(() => expect(screen.getByText(/剩余容量 1\.0MB/)).toBeTruthy())

    selectFiles([pdf('a.pdf')])
    await waitFor(() => expect(screen.getByText('提交 1 个文件')).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: /提交 1 个文件/ }))

    await waitFor(() => expect(screen.getByText(/已提交 1 份材料/)).toBeTruthy())
    expect(screen.getByText(/剩余容量 0B/)).toBeTruthy()
    expect(screen.queryByText(/剩余容量 1\.0MB/)).toBeNull()
  })

  it('提交失败：错误文案就地展示，待选文件保留（可重试）', async () => {
    uploadFiles.mockRejectedValue(new Error('单个文件超过 50MB'))
    render(<ClientUploadPage />)
    await waitFor(() => expect(screen.getByText(/点击选择文件/)).toBeTruthy())

    selectFiles([pdf('大文件.pdf')])
    await waitFor(() => expect(screen.getByText('提交 1 个文件')).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: /提交 1 个文件/ }))

    await waitFor(() => expect(screen.getByText('单个文件超过 50MB')).toBeTruthy())
    expect(screen.getByText('提交 1 个文件')).toBeTruthy()
  })

  it('已传列表为空时不渲染「已提交的材料」区块', async () => {
    render(<ClientUploadPage />)
    await waitFor(() => expect(screen.getByText(/点击选择文件/)).toBeTruthy())
    expect(screen.queryByText(/已提交的材料/)).toBeNull()
  })

  it('项目文件夹链接：客户上传与律师回复按 source 各自成栏，互不混入', async () => {
    getLinkInfo.mockResolvedValue({ ...info, folder_mode: true, target_subpath: '客户来稿' })
    listUploadedFiles.mockResolvedValue([
      { filename: '客户上传-材料.pdf', size: 1024, source: 'uploaded' },
      { filename: '律师回复-定稿.docx', size: 2048, source: 'reply' },
    ])
    render(<ClientUploadPage />)

    await waitFor(() => expect(screen.getByText('我提交的材料（1）')).toBeTruthy())
    expect(screen.getByText('律师回复的文件（1）')).toBeTruthy()
    expect(screen.queryByText(/已提交的材料/)).toBeNull()
  })

  it('项目文件夹链接：展示「律师回复的文件」并可下载，不混入客户上传', async () => {
    getLinkInfo.mockResolvedValue({ ...info, folder_mode: true, target_subpath: '客户来稿' })
    listUploadedFiles.mockResolvedValue([{ filename: '保安服务合同-律师定稿.docx', size: 2048, source: 'reply' }])
    render(<ClientUploadPage />)

    await waitFor(() => expect(screen.getByText('律师回复的文件（1）')).toBeTruthy())
    expect(screen.getByText('保安服务合同-律师定稿.docx')).toBeTruthy()
    expect(screen.queryByText(/已提交的材料/)).toBeNull()
    // folder 模式按 source 分组：库里只有 reply 条目时「我提交的材料」这一栏不该出现
    expect(screen.queryByText(/我提交的材料/)).toBeNull()
    expect(screen.getByRole('button', { name: /下载/ })).toBeTruthy()
    expect(screen.getByText(/律师定稿后，回复文件会出现在本页/)).toBeTruthy()
  })

  it('同名回复文件：下载态与失败提示只落在被点的那一行', async () => {
    await renderReplies([{ filename: '定稿.docx', size: 2048 }, { filename: '定稿.docx', size: 2048 }])
    let failFirst: (e: Error) => void = () => {}
    downloadResultFile.mockImplementationOnce(() => new Promise<Blob>((_r, reject) => { failFirst = reject }))
    fireEvent.click(replyButtons()[0] as HTMLElement)
    await waitFor(() => expect(replyButtons()[0]?.disabled).toBe(true))
    // 下载态按行键区分：同名的另一行不变 loading，spinner 只有一个
    expect(replyButtons()[1]?.disabled).toBe(false)
    expect(document.querySelectorAll('.animate-spin')).toHaveLength(1)

    failFirst(new Error('结果文件不存在'))
    await waitFor(() => expect(screen.getByText('结果文件不存在')).toBeTruthy())
    const rows = screen.getAllByText('定稿.docx').map((el) => el.closest('li') as HTMLElement)
    expect(rows[0]?.textContent).toContain('结果文件不存在')
    expect(rows[1]?.textContent).not.toContain('结果文件不存在')
  })

  it('并发下载：先完成的行不把仍在下载的行恢复可点', async () => {
    await renderReplies([
      { filename: '定稿.docx', size: 2048 },
      { filename: '证据目录.pdf', size: 1024 },
    ])
    let finishFirst: (blob: Blob) => void = () => {}
    downloadResultFile
      .mockImplementationOnce(() => new Promise<Blob>((resolve) => { finishFirst = resolve }))
      .mockReturnValueOnce(new Promise(() => {}))
    fireEvent.click(replyButtons()[0] as HTMLElement)
    fireEvent.click(replyButtons()[1] as HTMLElement)
    await waitFor(() => expect(replyButtons()[1]?.disabled).toBe(true))

    finishFirst(new Blob(['x']))
    await waitFor(() => expect(replyButtons()[0]?.disabled).toBe(false))
    expect(replyButtons()[1]?.disabled).toBe(true)
  })
})
