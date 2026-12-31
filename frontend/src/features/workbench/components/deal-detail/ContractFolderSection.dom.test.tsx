// @vitest-environment jsdom
/**
 * 合同文件夹一节：**先查绑定再决定要不要拉目录**，绑定时给 Finder 式的目录列表。
 *
 * 这里钉住三件事：
 * 1. 未绑定时不请求 `folder-entries`（否则控制台一条 404，界面上也只有一句兜底错误）；
 * 2. 「新建」与「改绑定」必须在**同一行**（两个都是节级动作，拆两行时「新建」
 *    看着像树里的一项）；
 * 3. 改绑定是**选目录**而不是手抄路径：列表里点一行 → 提交的就是那一行；
 * 4. 换目录（「上一级」/「转到」）**不会先把列表清空**——否则就是肉眼可见的「闪一下」；
 * 5. `standalone`（专项页独卡）不画那条上分隔线：卡里只有一节时它会悬在卡片顶边；
 * 6. 读绑定这段三态走 `AsyncState`：挂起时有 `role="status"` 播报，失败时有 `role="alert"`。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  getContractFolderBinding: vi.fn(),
  bindContractFolder: vi.fn(),
  browseContractFolders: vi.fn(),
  listFolderEntries: vi.fn(async () => ({ browsable: true, folders: [], files: [], message: null })),
}))
vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  ...api,
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

import { ContractFolderSection } from './ContractFolderSection'

const BOUND = '/tmp/新工作/200-诉讼/某某案'
const BINDING = {
  id: 1,
  contract_id: 7,
  folder_path: BOUND,
  folder_path_display: BOUND,
  storage_type: 'local',
  is_accessible: true,
}

/** 目录浏览桩：bound 目录下三个子夹，其余层为空 */
function browseStub(path?: string | null) {
  return {
    browsable: true,
    message: null,
    path: path ?? '/Users/x/Downloads',
    parent_path: '/Users/x',
    entries:
      path === BOUND
        ? [
            { name: '1-律师资料', path: BOUND + '/1-律师资料' },
            { name: '2-客户资料', path: BOUND + '/2-客户资料' },
          ]
        : [],
    storage_type: 'local',
  }
}

function wrap(ui: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}

beforeEach(() => {
  vi.clearAllMocks()
  api.browseContractFolders.mockImplementation(async (path?: string | null) => browseStub(path))
})

describe('ContractFolderSection', () => {
  it('未绑定：给说明 + 绑定入口，且**不**去拉目录（避免 404 噪音）', async () => {
    api.getContractFolderBinding.mockResolvedValue(null)
    wrap(<ContractFolderSection contractId={7} />)

    expect(await screen.findByText(/还没有绑定合同文件夹/)).toBeTruthy()
    expect(screen.getByText('＋ 绑定文件夹')).toBeTruthy()
    expect(api.listFolderEntries).not.toHaveBeenCalled()
    // 绑定选择器是弹窗里的懒加载：没打开就不该请求服务器目录
    expect(api.browseContractFolders).not.toHaveBeenCalled()
  })

  it('读绑定挂起：走 LoadingBlock（容器带 role="status"，读屏能播报正在加载）', async () => {
    // 永不 resolve：停在 bindingQ 的 pending 分支
    api.getContractFolderBinding.mockImplementation(() => new Promise(() => {}))
    const { container } = wrap(<ContractFolderSection contractId={7} />)

    expect(await screen.findByText(/正在读取绑定…/)).toBeTruthy()
    expect(container.querySelector('[role="status"]')).not.toBeNull()
  })

  it('读绑定失败：错误容器带 role="alert"，点「重试」重新查一次绑定', async () => {
    api.getContractFolderBinding.mockRejectedValueOnce(new Error('绑定服务不可用'))
    api.getContractFolderBinding.mockResolvedValue(null)
    const { container } = wrap(<ContractFolderSection contractId={7} />)

    expect(await screen.findByText('文件夹绑定读取失败')).toBeTruthy()
    expect(container.querySelector('[role="alert"]')).not.toBeNull()

    fireEvent.click(screen.getByRole('button', { name: '重试' }))
    expect(await screen.findByText(/还没有绑定合同文件夹/)).toBeTruthy()
  })

  it('已绑定：渲染目录树（这时才请求 folder-entries）', async () => {
    api.getContractFolderBinding.mockResolvedValue(BINDING)
    wrap(<ContractFolderSection contractId={7} />)

    await waitFor(() => expect(api.listFolderEntries).toHaveBeenCalled())
    expect(screen.queryByText(/还没有绑定合同文件夹/)).toBeNull()
  })

  it('「新建」与「改绑定」在同一行，且按钮文案是「新建」而不是「新建文件夹」', async () => {
    api.getContractFolderBinding.mockResolvedValue(BINDING)
    wrap(<ContractFolderSection contractId={7} />)

    const newBtn = await screen.findByRole('button', { name: /新建/ })
    expect(newBtn.textContent?.trim()).toBe('新建')
    expect(screen.queryByRole('button', { name: /新建文件夹/ })).toBeNull()
    const rebind = screen.getByRole('button', { name: '改绑定' })
    expect(newBtn.parentElement).toBe(rebind.parentElement)
  })

  it('节头与节级动作统一用 SectionHead / HeaderAction（纯灰标题 + hover 底 + 焦点环）', async () => {
    api.getContractFolderBinding.mockResolvedValue(null)
    wrap(<ContractFolderSection contractId={7} />)

    const title = await screen.findByRole('heading', { name: '合同文件夹' })
    // 标题不再手抄 muted-foreground/80 透明度，直接题 SectionHead 的纯灰
    expect(title.className).toContain('text-muted-foreground')
    expect(title.className).not.toContain('muted-foreground/')

    // 绑定入口用 HeaderAction：圆角 + hover 底 + 焦点环，而不是旧的 RailAction
    const bind = await screen.findByRole('button', { name: '＋ 绑定文件夹' })
    expect(bind.className).toContain('rounded-tag')
    expect(bind.className).toContain('hover:bg-secondary')
    expect(bind.className).toContain('focus-visible:ring-2')
  })

  it('已绑定：AI 整理 / 改绑定也是 HeaderAction（与案件卡同一套 hover 底）', async () => {
    api.getContractFolderBinding.mockResolvedValue(BINDING)
    wrap(<ContractFolderSection contractId={7} />)

    const organize = await screen.findByRole('button', { name: 'AI 整理' })
    const rebind = screen.getByRole('button', { name: '改绑定' })
    for (const btn of [organize, rebind]) {
      expect(btn.className).toContain('rounded-tag')
      expect(btn.className).toContain('hover:bg-secondary')
      expect(btn.className).toContain('focus-visible:ring-2')
    }
  })

  it('standalone：独占一张卡时不画上分隔线（线只属于卡内的节）', async () => {
    api.getContractFolderBinding.mockResolvedValue(null)
    const { container } = wrap(<ContractFolderSection contractId={7} standalone />)
    await screen.findByText(/还没有绑定合同文件夹/)
    const root = container.firstElementChild as HTMLElement
    expect(root.className).not.toContain('border-t')
  })

  it('改绑定：列表从当前绑定那一层展开，点一行就改绑到那一行', async () => {
    api.getContractFolderBinding.mockResolvedValue(BINDING)
    api.bindContractFolder.mockResolvedValue(BINDING)
    wrap(<ContractFolderSection contractId={7} />)

    fireEvent.click(await screen.findByRole('button', { name: '改绑定' }))
    expect(await screen.findByText('改绑合同文件夹')).toBeTruthy()
    // 列表的根 = 当前绑定那一层（上去一级就能看到邻居，不是从 ~/Downloads 从头翻）
    await waitFor(() => expect(api.browseContractFolders).toHaveBeenCalledWith(BOUND))

    fireEvent.click(await screen.findByRole('treeitem', { name: /2-客户资料/ }))
    // 选中即回填路径框：提交的值必须等于框里看得见的那个
    expect((screen.getByLabelText('文件夹路径') as HTMLInputElement).value).toBe(BOUND + '/2-客户资料')

    fireEvent.click(screen.getByRole('button', { name: '改绑' }))
    await waitFor(() => expect(api.bindContractFolder).toHaveBeenCalledWith(7, BOUND + '/2-客户资料'))
  })

  it('点上一级：父目录回来之前旧列表一直在，不会先清空成「读取中…」', async () => {
    api.getContractFolderBinding.mockResolvedValue(BINDING)
    // 父层故意挂起：模拟真实网络的「还没回来」那一段时间
    let releaseParent: (v: unknown) => void = () => {}
    api.browseContractFolders.mockImplementation((path?: string | null) => {
      if (path === BOUND) return Promise.resolve(browseStub(path))
      return new Promise((resolve) => {
        releaseParent = resolve
      })
    })
    wrap(<ContractFolderSection contractId={7} />)

    fireEvent.click(await screen.findByRole('button', { name: '改绑定' }))
    expect(await screen.findByText('1-律师资料')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: /上一级/ }))
    // 等待期间：旧行仍在，且没有出现「读取中…」
    expect(screen.getByText('1-律师资料')).toBeTruthy()
    expect(screen.queryByText(/读取中…/)).toBeNull()

    releaseParent({
      browsable: true,
      message: null,
      path: '/Users/x',
      parent_path: '/Users',
      entries: [{ name: '兄弟目录', path: '/Users/x/兄弟目录' }],
      storage_type: 'local',
    })
    // 数据到位后一次性换成父层（旧行同时消失）
    expect(await screen.findByText('兄弟目录')).toBeTruthy()
    expect(screen.queryByText('1-律师资料')).toBeNull()
  })

  it('首次绑定：可以手动粘绝对路径（列表之外的后路）', async () => {
    api.getContractFolderBinding.mockResolvedValueOnce(null).mockResolvedValue(BINDING)
    api.bindContractFolder.mockResolvedValue(BINDING)
    wrap(<ContractFolderSection contractId={7} />)

    fireEvent.click(await screen.findByText('＋ 绑定文件夹'))
    fireEvent.change(await screen.findByLabelText('文件夹路径'), {
      target: { value: '/Users/x/新工作/200-诉讼/某某案' },
    })
    fireEvent.click(screen.getByRole('button', { name: '绑定' }))

    await waitFor(() =>
      expect(api.bindContractFolder).toHaveBeenCalledWith(7, '/Users/x/新工作/200-诉讼/某某案'),
    )
  })

  it('绑定失败：错误原样展示，弹窗不关', async () => {
    api.getContractFolderBinding.mockResolvedValue(null)
    api.bindContractFolder.mockRejectedValueOnce(new Error('路径不存在'))
    wrap(<ContractFolderSection contractId={7} />)

    fireEvent.click(await screen.findByText('＋ 绑定文件夹'))
    fireEvent.change(await screen.findByLabelText('文件夹路径'), { target: { value: '/nope' } })
    fireEvent.click(screen.getByRole('button', { name: '绑定' }))

    expect(await screen.findByText(/路径不存在/)).toBeTruthy()
    // 弹窗仍在（还能改一个路径重试）
    expect(screen.getByLabelText('文件夹路径')).toBeTruthy()
  })

  it('粘贴带外层引号的路径：提交给 API 的是清理后的干净路径', async () => {
    api.getContractFolderBinding.mockResolvedValueOnce(null).mockResolvedValue(BINDING)
    api.bindContractFolder.mockResolvedValue(BINDING)
    wrap(<ContractFolderSection contractId={7} />)

    fireEvent.click(await screen.findByText('＋ 绑定文件夹'))
    fireEvent.change(await screen.findByLabelText('文件夹路径'), {
      target: { value: "  '/Users/alice/新工作/200-诉讼/示例案'  " },
    })
    fireEvent.click(screen.getByRole('button', { name: '绑定' }))

    await waitFor(() =>
      expect(api.bindContractFolder).toHaveBeenCalledWith(7, '/Users/alice/新工作/200-诉讼/示例案'),
    )
  })

  it('粘贴带中文成对引号的路径：跳到目录树时同样清理引号', async () => {
    api.getContractFolderBinding.mockResolvedValue(null)
    wrap(<ContractFolderSection contractId={7} />)

    fireEvent.click(await screen.findByText('＋ 绑定文件夹'))
    fireEvent.change(await screen.findByLabelText('文件夹路径'), {
      target: { value: '“/Users/alice/新工作/200-诉讼/示例案”' },
    })
    fireEvent.click(screen.getByRole('button', { name: '转到' }))

    await waitFor(() => expect(api.browseContractFolders).toHaveBeenCalledWith('/Users/alice/新工作/200-诉讼/示例案'))
  })
})
