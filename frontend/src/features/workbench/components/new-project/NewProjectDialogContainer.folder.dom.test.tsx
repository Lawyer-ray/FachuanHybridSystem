// @vitest-environment jsdom
/**
 * 新建项目的接线层（`NewProjectDialogContainer`）里「建完项目之后」那几条分支。
 *
 * 主路径（建文件夹 → 生成卷宗 → 跳项目页）与 `is_our_client` 换算由
 * `NewProjectDialogContainer.dom.test.tsx` 覆盖；这里补的是**它没走到的失败侧**：
 *
 * 1. 建文件夹返回 `success:false`、或成功但没回 `folder_path`：都只是没建成，要 toast 说清
 *    原因，照旧进项目页（合同已经建好了，不该把律师卡在弹窗前）。
 * 2. 接口抛的是**非 404** 的错：走可读文案，不能笼统说「没部署」。
 * 3. 后端只回了合同 id、没回初始案件 id：文件夹能建，卷宗生成不了，要说清楚少了哪一步。
 * 4. 一条 id 都没回（`contractId == null`）：不建文件夹、也不跳页——跳过去只会是 404。
 * 5. 提交时已建档的带 `clientId`，未建档的带名称交给后端按名自动建档并挂上合同。
 * 6. 法代身份证号要原样透传（面板填了不传等于白填）。
 *
 * 弹窗本体换成一排按钮：容器与弹窗之间的契约就是那几个 `onXxx`。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({
  createClient: vi.fn(),
  searchCompanies: vi.fn(),
  createProject: vi.fn(),
  currentLawyerId: vi.fn(),
  checkConflicts: vi.fn(),
  draftFeeClause: vi.fn(),
  ensureContractFolder: vi.fn(),
  generateCaseFolder: vi.fn(),
}))
const toastMock = vi.hoisted(() => ({ loading: vi.fn(), success: vi.fn(), warning: vi.fn(), error: vi.fn() }))
const navigateMock = vi.hoisted(() => vi.fn())

vi.mock('sonner', () => ({ toast: toastMock }))
vi.mock('react-router', () => ({ useNavigate: () => navigateMock }))
vi.mock('../../api/client-enterprise', () => ({
  createClient: apiMock.createClient,
  searchCompanies: apiMock.searchCompanies,
}))
vi.mock('../../api/project', () => ({
  createProject: apiMock.createProject,
  currentLawyerId: apiMock.currentLawyerId,
}))
vi.mock('../../api/conflict', () => ({ checkConflicts: apiMock.checkConflicts }))
vi.mock('../../api/fee-clause', () => ({ draftFeeClause: apiMock.draftFeeClause }))
vi.mock('../../api/folder', () => ({
  ensureContractFolder: apiMock.ensureContractFolder,
  generateCaseFolder: apiMock.generateCaseFolder,
}))

vi.mock('./NewProjectDialog', () => ({
  NewProjectDialog: ({
    onCreateClient,
    onSubmit,
  }: {
    onCreateClient?: (input: import('./PartyChips').CreateClientInput) => Promise<{ id: number; name: string }>
    onSubmit?: (payload: import('./NewProjectDialog').NewProjectPayload) => Promise<void>
  }) => (
    <>
      <button
        type="button"
        onClick={() =>
          void onSubmit?.({
            ...BASE_PAYLOAD,
            parties: [
              { name: '甲商贸', clientId: null, role: 'PRINCIPAL' },
              { name: '乙实业', clientId: 22, role: 'OPPOSING' },
            ],
          })
        }
      >
        提交（含未建档当事人）
      </button>
      <button
        type="button"
        onClick={() =>
          void onCreateClient?.({
            name: '某丙建设有限公司', // privacy-allow 虚构企业
            client_type: 'legal',
            phone: '',
            legal_representative: '孙某某',
            legal_representative_id_number: '440101199001010000', // privacy-allow 虚构证件号
            role: 'PRINCIPAL',
          })
        }
      >
        给法人建档（带法代身份证号）
      </button>
    </>
  ),
}))

import { projectDetail } from '@/app/paths'

import type { NewProjectPayload } from './NewProjectDialog'
import { NewProjectDialogContainer } from './NewProjectDialogContainer'

const BASE_PAYLOAD: NewProjectPayload = {
  name: '甲商贸诉乙实业买卖合同纠纷', // privacy-allow 虚构案名
  caseType: 'civil',
  causeOfAction: '买卖合同纠纷',
  feeMode: 'FIXED',
  fixedAmount: null,
  riskRate: null,
  customTerms: '',
  parties: [],
}

function renderContainer() {
  const onOpenChange = vi.fn()
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <NewProjectDialogContainer open onOpenChange={onOpenChange} />
    </QueryClientProvider>,
  )
  return { onOpenChange }
}

beforeEach(() => {
  vi.clearAllMocks()
  apiMock.createClient.mockImplementation((input: { name: string }) =>
    Promise.resolve({ id: 1, name: input.name }),
  )
  apiMock.currentLawyerId.mockResolvedValue(7)
  apiMock.createProject.mockResolvedValue({ contractId: 9, caseId: 901 })
  apiMock.ensureContractFolder.mockResolvedValue({
    success: true,
    folder_path: '/Users/x/Downloads/甲商贸诉乙实业买卖合同纠纷', // privacy-allow 虚构案名
    created: true,
    message: '已创建',
  })
  apiMock.generateCaseFolder.mockResolvedValue({ success: true, message: 'ok', folder_path: '/Users/x' })
})

describe('建文件夹没成：toast 说清原因，照旧进项目页', () => {
  it('返回 success:false：用后端给的原因', async () => {
    apiMock.ensureContractFolder.mockResolvedValue({ success: false, folder_path: '', created: false, message: '根目录不存在' })
    renderContainer()

    fireEvent.click(screen.getByText('提交（含未建档当事人）'))

    await waitFor(() =>
      expect(toastMock.warning).toHaveBeenCalledWith('根目录不存在', { id: 'newproj-folder' }),
    )
    expect(navigateMock).toHaveBeenCalledWith(projectDetail(9))
    expect(apiMock.generateCaseFolder).not.toHaveBeenCalled()
  })

  it('成功但没回 folder_path：当作没建成，给兜底文案（卷宗不能往空目录生成）', async () => {
    apiMock.ensureContractFolder.mockResolvedValue({ success: true, folder_path: '', created: false, message: '' })
    renderContainer()

    fireEvent.click(screen.getByText('提交（含未建档当事人）'))

    await waitFor(() =>
      expect(toastMock.warning).toHaveBeenCalledWith('自动建项目文件夹没成功，可在项目页手动绑定', {
        id: 'newproj-folder',
      }),
    )
    expect(apiMock.generateCaseFolder).not.toHaveBeenCalled()
    expect(navigateMock).toHaveBeenCalledWith(projectDetail(9))
  })

  it('接口抛非 404 的错：走可读文案，不能笼统说「没部署」', async () => {
    apiMock.ensureContractFolder.mockRejectedValue(new Error('磁盘空间不足'))
    renderContainer()

    fireEvent.click(screen.getByText('提交（含未建档当事人）'))

    await waitFor(() =>
      expect(toastMock.warning).toHaveBeenCalledWith('磁盘空间不足', { id: 'newproj-folder' }),
    )
    expect(navigateMock).toHaveBeenCalledWith(projectDetail(9))
  })
})

describe('建完项目之后还少哪一步', () => {
  it('没回初始案件 id：文件夹建了、卷宗生成不了，要说清少了哪一步', async () => {
    apiMock.createProject.mockResolvedValue({ contractId: 9, caseId: null })
    renderContainer()

    fireEvent.click(screen.getByText('提交（含未建档当事人）'))

    await waitFor(() =>
      expect(toastMock.warning).toHaveBeenCalledWith('已建项目文件夹，但找不到初始案件，卷宗未生成', {
        id: 'newproj-folder',
      }),
    )
    expect(apiMock.ensureContractFolder).toHaveBeenCalledWith(9, BASE_PAYLOAD.name)
    expect(apiMock.generateCaseFolder).not.toHaveBeenCalled()
    expect(navigateMock).toHaveBeenCalledWith(projectDetail(9))
  })

  it('连合同 id 都没回：不建文件夹也不跳页（跳过去只会是 404）', async () => {
    apiMock.createProject.mockResolvedValue({ contractId: null, caseId: null })
    const { onOpenChange } = renderContainer()

    fireEvent.click(screen.getByText('提交（含未建档当事人）'))

    await waitFor(() => expect(toastMock.success).toHaveBeenCalledWith('项目已创建', { id: 'newproj', duration: 4000 }))
    expect(onOpenChange).toHaveBeenCalledWith(false)
    expect(apiMock.ensureContractFolder).not.toHaveBeenCalled()
    expect(navigateMock).not.toHaveBeenCalled()
  })

  it('提交带全名册：已建档带 clientId，未建档带名称交给后端自动建档', async () => {
    renderContainer()

    fireEvent.click(screen.getByText('提交（含未建档当事人）'))

    await waitFor(() => expect(apiMock.createProject).toHaveBeenCalledTimes(1))
    expect(apiMock.createProject.mock.calls[0]?.[0]?.parties).toEqual([
      { clientId: null, name: '甲商贸', role: 'PRINCIPAL' },
      { clientId: 22, role: 'OPPOSING' },
    ])
  })
})

describe('法代身份证号透传', () => {
  it('面板填了法代身份证号就原样传给后端（漏传等于把手填那一格扔掉）', async () => {
    renderContainer()

    fireEvent.click(screen.getByText('给法人建档（带法代身份证号）'))

    await waitFor(() =>
      expect(apiMock.createClient).toHaveBeenCalledWith({
        name: '某丙建设有限公司', // privacy-allow 虚构企业
        client_type: 'legal',
        is_our_client: true,
        phone: '',
        legal_representative: '孙某某',
        legal_representative_id_number: '440101199001010000',
      }),
    )
  })
})
