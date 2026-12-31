// @vitest-environment jsdom
/**
 * 新建项目对话框的两处「就地报错」与建档回填（`NewProjectDialog`）。
 *
 * 主线交互由 `NewProjectDialog.dom.test.tsx` 覆盖，这里只补三类**失败路径**——
 * 它们在真机上都表现为「律师以为项目建好了 / 以为档案建好了」：
 *
 * 1. **建项目失败必须留在弹窗里说明**：关掉弹窗等于把已经填好的当事人/收费全丢掉，人还得
 *    从头再打一遍。所以 `onSubmit` 抛错时只显示原因，不 `onOpenChange(false)`。
 * 2. **金额填了非数字要落 null**：`Number('一万五')` 是 NaN，写进库就是脏数据。
 * 3. **建档失败也要说**：法人缺法定代表人、信用代码撞号都是后端 400，原因必须出现在弹窗里
 *    （`partyApi.error` 那一条），而不是只弹个 toast。
 * 4. 建档成功后 chip 要**立刻**变成已建档：id 记在 chip 那个名字下（客户档案落的是营业执照
 *    全称，和项目名里的简称不一样），否则「＋」永远不消失、律师只能反复点。
 *
 * 案由词库与客户库检索是既有接口，mock 掉；证件识别不涉及。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  listCauseDictionary: vi.fn(),
  searchClientSuggestions: vi.fn(),
  searchCauseSuggestions: vi.fn(),
  onSubmit: vi.fn(),
  onCreateClient: vi.fn(),
  onSearchPartyClients: vi.fn(),
}))

vi.mock('../../api/project-name', () => ({
  listCauseDictionary: api.listCauseDictionary,
  searchClientSuggestions: api.searchClientSuggestions,
  searchCauseSuggestions: api.searchCauseSuggestions,
}))

// OA 扫码窗只在「登录态失效」时自己弹，这里不涉及登录态，只要模块能被解析
vi.mock('../../api/conflict', () => ({
  startOaLogin: vi.fn().mockResolvedValue({ state: 'running', message: '', updated_at: 0 }),
  getOaLoginStatus: vi.fn().mockResolvedValue({ state: 'running', message: '', updated_at: 0 }),
}))

import { NewProjectDialog } from './NewProjectDialog'

function wrap(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}

const NAME = '甲商贸诉某乙公司买卖合同纠纷' // privacy-allow 虚构案名

beforeEach(() => {
  vi.clearAllMocks()
  api.listCauseDictionary.mockResolvedValue(['买卖合同纠纷'])
  api.searchClientSuggestions.mockResolvedValue([])
  api.searchCauseSuggestions.mockResolvedValue([])
  api.onSearchPartyClients.mockResolvedValue([])
  api.onSubmit.mockResolvedValue(undefined)
})

describe('新建项目失败：就地报错', () => {
  it('onSubmit 抛错：显示原因且不关弹窗（已经填好的当事人与收费不能白填）', async () => {
    api.onSubmit.mockRejectedValue(new Error('项目名重复，请换一个'))
    const onOpenChange = vi.fn()
    wrap(<NewProjectDialog open onOpenChange={onOpenChange} onSubmit={api.onSubmit} />)

    fireEvent.change(screen.getByLabelText('项目名称'), { target: { value: '某买卖合同纠纷' } })
    fireEvent.click(screen.getByRole('button', { name: /创建项目/ }))

    expect(await screen.findByText('项目名重复，请换一个')).toBeTruthy()
    expect(onOpenChange).not.toHaveBeenCalledWith(false)
    expect((screen.getByLabelText('项目名称') as HTMLInputElement).value).toBe('某买卖合同纠纷')
  })

  it('建档失败：原因出现在项目弹窗里（不是只弹一个 toast），项目名照旧留着', async () => {
    api.onCreateClient.mockRejectedValue(new Error('法人客户必须填写法定代表人'))
    wrap(
      <NewProjectDialog
        open
        onOpenChange={vi.fn()}
        onCreateClient={api.onCreateClient}
        onSearchPartyClients={api.onSearchPartyClients}
      />,
    )

    fireEvent.change(screen.getByLabelText('项目名称'), { target: { value: '某公司常法顾问项目' } })
    fireEvent.change(screen.getByLabelText('搜索当事人'), { target: { value: '某丙' } })
    fireEvent.click(screen.getByRole('button', { name: /新增当事人/ }))
    fireEvent.click(screen.getByRole('button', { name: '建档并添加' }))

    expect(await screen.findByText('法人客户必须填写法定代表人')).toBeTruthy()
    expect((screen.getByLabelText('项目名称') as HTMLInputElement).value).toBe('某公司常法顾问项目')
  })
})

describe('金额：非数字落 null', () => {
  it('填了非数字（例：「一万五」）落 null，不把 NaN 写进库', async () => {
    wrap(<NewProjectDialog open onOpenChange={vi.fn()} onSubmit={api.onSubmit} />)

    fireEvent.change(screen.getByLabelText('项目名称'), { target: { value: '某买卖合同纠纷' } })
    fireEvent.change(screen.getByLabelText(/固定 \/ 前期律师费/), { target: { value: '一万五' } })
    fireEvent.change(screen.getByLabelText(/风险比例/), { target: { value: '一点五' } })
    fireEvent.click(screen.getByRole('button', { name: /创建项目/ }))

    await waitFor(() => expect(api.onSubmit).toHaveBeenCalledTimes(1))
    const [payload] = api.onSubmit.mock.calls[0] ?? []
    expect(payload?.fixedAmount).toBeNull()
    expect(payload?.riskRate).toBeNull()
  })

  it('填了数字就按数字提交（同一个入口的另一半）', async () => {
    wrap(<NewProjectDialog open onOpenChange={vi.fn()} onSubmit={api.onSubmit} />)

    fireEvent.change(screen.getByLabelText('项目名称'), { target: { value: '某买卖合同纠纷' } })
    fireEvent.change(screen.getByLabelText(/固定 \/ 前期律师费/), { target: { value: '18000' } })
    fireEvent.change(screen.getByLabelText(/风险比例/), { target: { value: '15' } })
    fireEvent.click(screen.getByRole('button', { name: /创建项目/ }))

    await waitFor(() => expect(api.onSubmit).toHaveBeenCalledTimes(1))
    const [payload] = api.onSubmit.mock.calls[0] ?? []
    expect(payload?.fixedAmount).toBe(18000)
    expect(payload?.riskRate).toBe(15)
  })
})

describe('chip 上建档成功后立刻变成已建档', () => {
  it('id 记在 chip 那个名字下（客户档案落的是营业执照全称，与简称不同）', async () => {
    api.onCreateClient.mockResolvedValue({ id: 33, name: '某乙有限公司' })
    wrap(
      <NewProjectDialog open onOpenChange={vi.fn()} onSubmit={api.onSubmit} onCreateClient={api.onCreateClient} />,
    )

    fireEvent.change(screen.getByLabelText('项目名称'), { target: { value: NAME } })

    // 没接客户库检索时 chip 上的「＋」就是建档入口：名字认出来了，客户库里没有档案
    fireEvent.click(await screen.findByLabelText('给「某乙公司」建档'))
    fireEvent.click(screen.getByRole('button', { name: '建档' }))

    // 建档回来的是全称「某乙有限公司」，但 chip 叫「某乙公司」——「＋」必须消失
    await waitFor(() => expect(screen.queryByLabelText('给「某乙公司」建档')).toBeNull())

    // 而且这个 id 已经挂到项目当事人上（提交时带的不是 null）
    fireEvent.click(screen.getByRole('button', { name: /创建项目/ }))
    await waitFor(() => expect(api.onSubmit).toHaveBeenCalledTimes(1))
    const [payload] = api.onSubmit.mock.calls[0] ?? []
    expect(payload?.parties).toContainEqual({ name: '某乙公司', clientId: 33, role: 'PRINCIPAL' })
  })
})
