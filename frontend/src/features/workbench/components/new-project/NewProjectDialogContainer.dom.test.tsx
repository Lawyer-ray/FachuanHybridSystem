// @vitest-environment jsdom
/**
 * 新建项目容器的「当场建档」接线。
 *
 * 这一层最容易写死的是**口径**：`createClient` 的 `is_our_client` 曾经恒传 true，于是给
 * 「对方」chip 建档时也把对方当事人写成本所客户——后端 `ContractParty.save()` 又会按
 * `is_our_client` 反向校正当事人身份，利冲从此把这名对方当成老客户。身份由 chip 那一行
 * 带下来（`role`），这里钉住换算方向：PRINCIPAL → true，OPPOSING → false。
 *
 * 第二条：法人的**法定代表人必须原样透传**——后端 `_validate_create_data` 对
 * `client_type == legal` 且法代为空的载荷直接 400，面板填了不传等于白填。
 *
 * 第三条：建完项目要**自动建文件夹再生成卷宗**（`ensureContractFolder` → `generateCaseFolder`），
 * 且任一步失败都只 toast、照旧跳项目页——合同已经建好了，文件夹没建出来不该把人卡住。
 *
 * 弹窗本体的交互由 `NewProjectDialog.dom.test.tsx` 覆盖，所以这里把它换成一排按钮：
 * 容器与弹窗之间的契约就是那几个 `onXxx` 回调，替身足够，也不必 mock 解析/查询链路。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { CreateClientInput } from './PartyChips'

const apiMock = vi.hoisted(() => ({
  createClient: vi.fn(),
  searchCompanies: vi.fn(),
  createProject: vi.fn(),
  currentLawyerId: vi.fn(),
  checkConflicts: vi.fn(),
  draftFeeClause: vi.fn(),
  ensureContractFolder: vi.fn(),
  generateCaseFolder: vi.fn(),
  analyzeContractIntake: vi.fn(),
  lookupOaGuids: vi.fn(),
  previewOaProject: vi.fn(),
  linkContractToOa: vi.fn(),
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
vi.mock('../../api/intake', () => ({ analyzeContractIntake: apiMock.analyzeContractIntake }))
vi.mock('../../api/oa-link', () => ({
  lookupOaGuids: apiMock.lookupOaGuids,
  previewOaProject: apiMock.previewOaProject,
  linkContractToOa: apiMock.linkContractToOa,
}))

vi.mock('./NewProjectDialog', () => ({
  NewProjectDialog: ({
    onCreateClient,
    onSubmit,
    onAnalyzeContract,
  }: {
    onCreateClient?: (input: CreateClientInput) => Promise<{ id: number; name: string }>
    onSubmit?: (payload: NewProjectPayload) => Promise<void>
    onAnalyzeContract?: (file: File) => Promise<unknown>
  }) => (
    <>
      <button
        type="button"
        onClick={() => void onCreateClient?.({ name: '甲商贸', client_type: 'natural', phone: '', role: 'PRINCIPAL' })}
      >
        给我方建档
      </button>
      <button
        type="button"
        onClick={() => void onCreateClient?.({ name: '乙实业', client_type: 'natural', phone: '', role: 'OPPOSING' })}
      >
        给对方建档
      </button>
      <button
        type="button"
        onClick={() =>
          void onCreateClient?.({
            name: '丙建设有限公司', // privacy-allow 虚构企业 // privacy-allow 虚构企业
            client_type: 'legal',
            phone: '',
            legal_representative: '孙八',
            id_number: '91440101MA5YYYYYYY',
            address: '广州市越秀区某某路 2 号',
            role: 'PRINCIPAL',
          })
        }
      >
        给法人建档
      </button>
      <button type="button" onClick={() => void onSubmit?.({ ...BASE_PAYLOAD })}>
        创建项目（默认阶段）
      </button>
      <button
        type="button"
        onClick={() =>
          void onSubmit?.({
            ...BASE_PAYLOAD,
            startDate: '2026-01-05',
            oa: { caseNo: '2026TEST0001', guid: '11111111-1111-1111-1111-111111111111' },  // privacy-allow：虚构测试夹具（假案号/假案名）
          })
        }
      >
        创建项目（从 OA）
      </button>
      <button type="button" onClick={() => void onSubmit?.({ ...BASE_PAYLOAD, representationStages: ['first_trial'] })}>
        创建项目（手选阶段）
      </button>
      <button
        type="button"
        onClick={() => void onAnalyzeContract?.(new File(['x'], '委托合同.docx', { type: 'application/pdf' }))}
      >
        上传合同识别
      </button>
    </>
  ),
}))

import { projectDetail } from '@/app/paths'

import { DEFAULT_STAGES_BY_CASE_TYPE } from '../../contract-enums'
import type { NewProjectPayload } from './NewProjectDialog'
import { NewProjectDialogContainer } from './NewProjectDialogContainer'

/** 不带 `representationStages`：用来验证容器会落默认集 */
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
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <NewProjectDialogContainer open onOpenChange={() => {}} />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  // 建档成功回包用入参里的名称，免得两个用例的 toast 文案串味
  apiMock.createClient.mockImplementation((input: CreateClientInput) => Promise.resolve({ id: 1, name: input.name }))
  apiMock.currentLawyerId.mockResolvedValue(7)
  apiMock.createProject.mockResolvedValue({ contractId: 9, caseId: 901 })
  apiMock.ensureContractFolder.mockResolvedValue({
    success: true,
    folder_path: '/Users/x/Downloads/甲商贸诉乙实业买卖合同纠纷', // privacy-allow 虚构案名
    created: true,
    message: '已创建',
  })
  apiMock.generateCaseFolder.mockResolvedValue({ success: true, message: '文件已保存到: /Users/x', folder_path: '/Users/x' })
})

describe('NewProjectDialogContainer 建完自动建文件夹', () => {
  it('创建成功 → 先建/绑文件夹，再生成卷宗，最后进项目页', async () => {
    renderContainer()

    fireEvent.click(screen.getByText('创建项目（默认阶段）'))

    await waitFor(() => expect(navigateMock).toHaveBeenCalledWith(projectDetail(9)))
    expect(apiMock.ensureContractFolder).toHaveBeenCalledWith(9, BASE_PAYLOAD.name)
    expect(apiMock.generateCaseFolder).toHaveBeenCalledWith(901)
  })

  it('没手选阶段时落该案型的默认集（不让项目变成推不出下一步的死项目）', async () => {
    renderContainer()

    fireEvent.click(screen.getByText('创建项目（默认阶段）'))

    await waitFor(() => expect(apiMock.createProject).toHaveBeenCalledTimes(1))
    expect(apiMock.createProject.mock.calls[0]?.[0]?.representationStages).toEqual(
      DEFAULT_STAGES_BY_CASE_TYPE.civil,
    )
  })

  it('手选过阶段就用手选的，不再被默认集覆盖', async () => {
    renderContainer()

    fireEvent.click(screen.getByText('创建项目（手选阶段）'))

    await waitFor(() => expect(apiMock.createProject).toHaveBeenCalledTimes(1))
    expect(apiMock.createProject.mock.calls[0]?.[0]?.representationStages).toEqual(['first_trial'])
  })

  it('建文件夹接口没部署（404）：toast 说清楚，不生成卷宗，但照旧进项目页', async () => {
    apiMock.ensureContractFolder.mockRejectedValue(Object.assign(new Error('Not Found'), { response: { status: 404 } }))
    renderContainer()

    fireEvent.click(screen.getByText('创建项目（默认阶段）'))

    await waitFor(() => expect(navigateMock).toHaveBeenCalledWith(projectDetail(9)))
    expect(toastMock.warning).toHaveBeenCalledWith('自动建文件夹接口未部署，可稍后在项目页手动绑定', {
      id: 'newproj-folder',
    })
    expect(apiMock.generateCaseFolder).not.toHaveBeenCalled()
  })

  it('卷宗生成返回 success:false：只 toast 原因，照旧进项目页', async () => {
    apiMock.generateCaseFolder.mockResolvedValue({ success: false, message: '无匹配的文件夹模板' })
    renderContainer()

    fireEvent.click(screen.getByText('创建项目（默认阶段）'))

    await waitFor(() => expect(navigateMock).toHaveBeenCalledWith(projectDetail(9)))
    expect(toastMock.warning).toHaveBeenCalledWith('项目文件夹已建，卷宗没生成：无匹配的文件夹模板', {
      id: 'newproj-folder',
    })
  })
})

describe('NewProjectDialogContainer 合同识别接线', () => {
  /**
   * 曾经的真实故障：新版弹窗把两个导入入口收成了图标按钮，但容器一个 `onXxx` 都没接，
   * 于是「从合同文件识别」永远是灰的——后端 `/contracts/intake/analyze` 一直在，前端却调不到。
   * 这里钉住容器到弹窗的这条线：弹窗拿到的必须是真实上传实现，不是 undefined。
   */
  it('把「上传合同解析」接给弹窗（不传 = 按钮永远是灰的）', async () => {
    apiMock.analyzeContractIntake.mockResolvedValue({ draft: { fields: {}, parties: [] }, document: {}, warnings: [], model: '' })
    renderContainer()

    fireEvent.click(screen.getByText('上传合同识别'))

    await waitFor(() => expect(apiMock.analyzeContractIntake).toHaveBeenCalledWith(expect.any(File)))
  })
})

describe('NewProjectDialogContainer 从 OA 立项的收尾', () => {
  /**
   * 不回写 OA 三个字段的话，项目建出来就是「未建卷」，律师还得去项目页再导一次 IA——
   * 那正是「只输案号」要消掉的那几步。这里钉住：建完项目会带**已选定的 guid** 回写。
   */
  it('带 oa 提交 → 建完项目把案号/律所ID 回写到合同上，OA 收案日期也透传', async () => {
    apiMock.linkContractToOa.mockResolvedValue({
      matched: 1,
      guids: ['11111111-1111-1111-1111-111111111111'],
      case_number: '2026TEST0001',  // privacy-allow：虚构测试夹具（假案号/假案名）
      url: 'https://ims.example/project/projectView.aspx?keyid=11111111-1111-1111-1111-111111111111',
      guid: '11111111-1111-1111-1111-111111111111',
    })
    renderContainer()

    fireEvent.click(screen.getByText('创建项目（从 OA）'))

    await waitFor(() => expect(apiMock.linkContractToOa).toHaveBeenCalledTimes(1))
    expect(apiMock.linkContractToOa).toHaveBeenCalledWith(9, {
      guid: '11111111-1111-1111-1111-111111111111',
      caseNo: '2026TEST0001',  // privacy-allow：虚构测试夹具（假案号/假案名）
    })
    expect(apiMock.createProject.mock.calls[0]?.[0]?.startDate).toBe('2026-01-05')
    expect(toastMock.success).toHaveBeenCalledWith('已关联 OA 案号 2026TEST0001', { id: 'newproj-oa', duration: 5000 })  // privacy-allow：虚构测试夹具（假案号/假案名）
    await waitFor(() => expect(navigateMock).toHaveBeenCalledWith(projectDetail(9)))
  })

  it('回写失败不阻塞立项：只 toast，照旧进项目页（合同已经建好了）', async () => {
    apiMock.linkContractToOa.mockRejectedValue(new Error('OA 登录态已失效'))
    renderContainer()

    fireEvent.click(screen.getByText('创建项目（从 OA）'))

    await waitFor(() => expect(toastMock.warning).toHaveBeenCalled())
    expect(toastMock.warning).toHaveBeenCalledWith('OA 登录态已失效', { id: 'newproj-oa' })
    await waitFor(() => expect(navigateMock).toHaveBeenCalledWith(projectDetail(9)))
  })

  it('没带 oa 的普通立项不碰 OA 回写（不能给每个项目都去查一次 OA）', async () => {
    renderContainer()

    fireEvent.click(screen.getByText('创建项目（默认阶段）'))

    await waitFor(() => expect(navigateMock).toHaveBeenCalled())
    expect(apiMock.linkContractToOa).not.toHaveBeenCalled()
    expect(apiMock.createProject.mock.calls[0]?.[0]?.startDate).toBeNull()
  })
})

describe('NewProjectDialogContainer 建档', () => {
  it('我方当事人建档 → is_our_client: true', async () => {
    renderContainer()

    fireEvent.click(screen.getByText('给我方建档'))

    await waitFor(() =>
      expect(apiMock.createClient).toHaveBeenCalledWith({
        name: '甲商贸',
        client_type: 'natural',
        is_our_client: true,
        phone: '',
      }),
    )
  })

  it('法人建档 → 法定代表人/信用代码/地址一并透传（后端法人为空必 400）', async () => {
    renderContainer()

    fireEvent.click(screen.getByText('给法人建档'))

    await waitFor(() =>
      expect(apiMock.createClient).toHaveBeenCalledWith({
        name: '丙建设有限公司', // privacy-allow 虚构企业
        client_type: 'legal',
        is_our_client: true,
        phone: '',
        legal_representative: '孙八',
        id_number: '91440101MA5YYYYYYY',
        address: '广州市越秀区某某路 2 号',
      }),
    )
  })

  it('对方当事人建档 → is_our_client: false（不许把对方写成本所客户）', async () => {
    renderContainer()

    fireEvent.click(screen.getByText('给对方建档'))

    await waitFor(() =>
      expect(apiMock.createClient).toHaveBeenCalledWith({
        name: '乙实业',
        client_type: 'natural',
        is_our_client: false,
        phone: '',
      }),
    )
  })
})
