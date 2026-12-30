// @vitest-environment jsdom
/**
 * invoice-intake 行组件展示与禁用态（jsdom）。
 *
 * 行只回答四件事：多少钱、谁买的、建议哪个项目、能不能确认。要钉住的：
 * - 无建议 / 非 pending 时「确认绑定」禁用（canConfirm 的两道闸门都要生效）；
 * - 预选收款确定性里「金额与收款不符」单独染黄，其余走灰；
 * - 被排除线索按「原因在前、项目名在后」，因为项目名很长，单行截断时
 *   先丢掉的是最重要的原因（实测踩过）；
 * - 「去开票」按本行合同取律所ID：无合同 / 无 guid 时禁用并把原因写在 title
 *   （不静默失败），有 guid 时走的仍是 `lib/invoice-oa-open.ts` 那一条触发（服务端预填）。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ReactElement, ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { InvoiceIntakeRow } from './InvoiceIntakeRow'
import type { InvoiceCandidate, InvoiceIntake } from '../types'

const contractMock = vi.hoisted(() => ({ getContract: vi.fn() }))
const oaMock = vi.hoisted(() => ({ openInvoiceRequest: vi.fn(), openInvoiceInOA: vi.fn() }))
const takeoverMock = vi.hoisted(() => ({ BrowserTakeoverDialog: vi.fn() }))

/* 行里「去开票」要按合同取律所ID（intake 行没有这两个字段）。走办案域桶出口，
   与组件同一入口。真实 guid 解析 / OA 地址拼装由 `workbench/api/oa-links.test.ts`
   覆盖，这里只给最小桩，让桶不被整个拖进 jsdom。 */
vi.mock('@/features/workbench', () => ({
  getContract: contractMock.getContract,
  oaGuidFromUrl: () => null,
  oaInvoiceUrl: (guid: string) => `https://oa.example/invoice?ProjectID=${guid}`,
  openExternalTab: () => true,
  openInvoiceInOA: oaMock.openInvoiceInOA,
}))
/* 真实现里的 resolveOaGuid 保留：本文件的断言依赖它「契约字段优先」的口径。 */
vi.mock('@/lib/invoice-oa-open', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/invoice-oa-open')>()
  return { ...actual, openInvoiceRequest: oaMock.openInvoiceRequest }
})
vi.mock('@/features/browser-takeover', async () => {
  const React = await import('react')
  return {
    BrowserTakeoverDialog: (props: { open: boolean; sessionId?: string | null }) => {
      takeoverMock.BrowserTakeoverDialog(props)
      return props.open ? React.createElement('div', { 'data-testid': 'takeover-dialog' }) : null
    },
  }
})
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

/** 行内有一个「按合同取律所ID」的 react-query 查询，渲染必须包一层 Provider */
function renderRow(ui: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  return render(ui, {
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  })
}

function candidate(over: Partial<InvoiceCandidate> = {}): InvoiceCandidate {
  return {
    contract_id: 160,
    contract_name: '张某与某公司合同纠纷',
    kind: 'project_code',
    score: 1,
    reasons: ['备注栏项目号命中'],
    caveat: '',
    ...over,
  }
}

function intake(over: Partial<InvoiceIntake> = {}): InvoiceIntake {
  return {
    id: 1,
    invoice_number: '26442000012915552076',
    invoice_date: '2026-11-04',
    total_amount: '2400.00',
    buyer_name: '张三',
    project_code: '2025GZM0001', // privacy-allow 虚构样例，非真实项目号
    remark: '',
    status: 'pending',
    status_label: '待确认',
    suggested_contract_id: 160,
    suggested_contract_name: '张某与某公司合同纠纷',
    suggested_payment_id: null,
    payment_pick_confidence: null,
    payment_pick_note: '',
    payment_options: [],
    confirmed_contract_id: null,
    confirmed_contract_name: null,
    confirmed_payment_id: null,
    invoice_id: null,
    invoice_display_filename: '',
    invoice_folder_subpath: '',
    candidates: [candidate()],
    excluded_hints: [],
    inbox_message_id: 10,
    subject: '',
    sender: '',
    is_red: false,
    red_against_number: '',
    red_confirmation_no: '',
    offset_invoice: null,
    supersedes_intake_id: null,
    superseded_by_intake_id: null,
    reatch_group: null,
    ...over,
  }
}

const noop = () => {}

beforeEach(() => {
  vi.clearAllMocks()
  contractMock.getContract.mockResolvedValue({ law_firm_oa_guid: 'guid-160', law_firm_oa_url: null })
  oaMock.openInvoiceRequest.mockResolvedValue({ ok: true, via: 'server', message: '已打开远程接管，请在页面核对并点保存', sessionId: 's1', url: 'https://ims.jtn.com/x', needOaLogin: false })
})

describe('invoice-intake InvoiceIntakeRow', () => {
  it('展示金额、开票日期、购买方与匹配信号徽标', () => {
    renderRow(<InvoiceIntakeRow intake={intake()} busy={false} onConfirm={noop} onChange={noop} onDetail={noop} />)
    expect(screen.getByText('¥2,400.00')).toBeTruthy()
    expect(screen.getByText('2026-11-04')).toBeTruthy()
    expect(screen.getByText('张三')).toBeTruthy()
    expect(screen.getByText('确定性匹配')).toBeTruthy()
  })

  it('金额未识别 / 日期缺失给占位而不是空白', () => {
    renderRow(
      <InvoiceIntakeRow
        intake={intake({ total_amount: null, invoice_date: null })}
        busy={false}
        onConfirm={noop}
        onChange={noop}
        onDetail={noop}
      />,
    )
    expect(screen.getByText('金额未识别')).toBeTruthy()
    expect(screen.getByText('日期未识别')).toBeTruthy()
  })

  it('购买方缺失给占位', () => {
    renderRow(<InvoiceIntakeRow intake={intake({ buyer_name: '' })} busy={false} onConfirm={noop} onChange={noop} onDetail={noop} />)
    expect(screen.getByText('购买方未识别')).toBeTruthy()
  })

  it('有建议：结论带项目名，确认按钮可点', () => {
    renderRow(<InvoiceIntakeRow intake={intake()} busy={false} onConfirm={noop} onChange={noop} onDetail={noop} />)
    expect(screen.getByText('确定性匹配：张某与某公司合同纠纷')).toBeTruthy()
    expect((screen.getByRole('button', { name: /确认绑定/ }) as HTMLButtonElement).disabled).toBe(false)
  })

  it('无建议：结论提示需人工选择，确认按钮禁用且 title 指路「换个项目」', () => {
    const row = intake({ suggested_contract_id: null, suggested_contract_name: null, candidates: [] })
    renderRow(<InvoiceIntakeRow intake={row} busy={false} onConfirm={noop} onChange={noop} onDetail={noop} />)

    expect(screen.getByText('无可匹配的在办项目，需人工选择')).toBeTruthy()
    const btn = screen.getByRole('button', { name: /确认绑定/ }) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
    expect(btn.title).toBe('系统未给出可信建议，请选「换个项目」')
  })

  it('非 pending 状态：即使有建议也不能确认（canConfirm 第二道闸门）', () => {
    renderRow(
      <InvoiceIntakeRow intake={intake({ status: 'confirmed' })} busy={false} onConfirm={noop} onChange={noop} onDetail={noop} />,
    )
    expect((screen.getByRole('button', { name: /确认绑定/ }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('金额与收款不符：该提示单独染色并带出附注', () => {
    const row = intake({ payment_pick_confidence: 'amount_mismatch', payment_pick_note: '发票比收款多 400.00' })
    renderRow(<InvoiceIntakeRow intake={row} busy={false} onConfirm={noop} onChange={noop} onDetail={noop} />)
    expect(screen.getByText('金额与收款不符（发票比收款多 400.00）')).toBeTruthy()
  })

  it('exact 档不重复附注（预选本就是确定的，无需解释）', () => {
    const row = intake({ payment_pick_confidence: 'exact', payment_pick_note: '不该出现' })
    renderRow(<InvoiceIntakeRow intake={row} busy={false} onConfirm={noop} onChange={noop} onDetail={noop} />)
    expect(screen.getByText('已预选收款')).toBeTruthy()
    expect(screen.queryByText(/不该出现/)).toBeNull()
  })

  it('被排除线索（无建议时）：原因在前、项目名在后（截断时先丢掉次要信息）', () => {
    const row = intake({
      suggested_contract_id: null,
      suggested_contract_name: null,
      excluded_hints: [{ contract_id: 9, contract_name: '已结案的某施工合同纠纷', excluded_by: 'case_closed', note: '案件已结案' }],
    })
    renderRow(<InvoiceIntakeRow intake={row} busy={false} onConfirm={noop} onChange={noop} onDetail={noop} />)
    expect(screen.getByText(/案件已结案：已结案的某施工合同纠纷/)).toBeTruthy()
  })

  it('有可信建议时整块被排除线索不渲染（只看匹配结果，可疑内容不摆出来）', () => {
    const row = intake({
      excluded_hints: [{ contract_id: 9, contract_name: '已结案的某施工合同纠纷', excluded_by: 'case_closed', note: '案件已结案' }],
    })
    renderRow(<InvoiceIntakeRow intake={row} busy={false} onConfirm={noop} onChange={noop} onDetail={noop} />)
    expect(screen.queryByText(/已结案的某施工合同纠纷/)).toBeNull()
  })

  it('红票单独出现：不渲染「确定性匹配」徽标，改渲染红字发票标识，且确认禁用', () => {
    const row = intake({
      is_red: true,
      total_amount: '-40000.00',
      red_against_number: '264420000368336',
      offset_invoice: {
        id: 88,
        invoice_number: '264420000368336',
        total_amount: '40000.00',
        contract_id: 160,
        contract_name: '张某与某公司合同纠纷',
        folder_subpath: '合同/发票',
      },
    })
    renderRow(<InvoiceIntakeRow intake={row} busy={false} onConfirm={noop} onChange={noop} onDetail={noop} />)

    // 绿色「确定性匹配」会把红票读成「可以入账」，这是 D5 要杜绝的误读
    expect(screen.queryByText('确定性匹配')).toBeNull()
    expect(screen.getByText('红字发票')).toBeTruthy()
    // 结论行改成「冲销哪张票」
    expect(screen.getByText('冲销 …368336（¥40,000.00）')).toBeTruthy()
    // 金额保留负号
    expect(screen.getByText('¥-40,000.00')).toBeTruthy()

    const btn = screen.getByRole('button', { name: /确认绑定/ }) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
    expect(btn.title).toContain('冲红并确认重开')
  })

  it('红票金额未识别：占位直说是红票，不是笼统的「金额未识别」', () => {
    const row = intake({ is_red: true, total_amount: null, red_against_number: '264420000368336', offset_invoice: null })
    renderRow(<InvoiceIntakeRow intake={row} busy={false} onConfirm={noop} onChange={noop} onDetail={noop} />)
    expect(screen.getByText('红票金额未识别')).toBeTruthy()
    expect(screen.getByText('冲销 …368336（原票不在系统里）')).toBeTruthy()
  })

  it('busy 时两个绑定按钮都禁用，详情仍可点', () => {
    const onDetail = vi.fn()
    renderRow(<InvoiceIntakeRow intake={intake()} busy onConfirm={noop} onChange={noop} onDetail={onDetail} />)

    expect((screen.getByRole('button', { name: /确认绑定/ }) as HTMLButtonElement).disabled).toBe(true)
    expect((screen.getByRole('button', { name: /换个项目/ }) as HTMLButtonElement).disabled).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: '详情' }))
    expect(onDetail).toHaveBeenCalledTimes(1)
  })
})

/* 「去开票」出口（首页「待认领发票」行）：目标合同 = 本行的建议合同（没有才看已确认），
   没有合同或合同上没有律所ID 时**禁用并把原因写在 title 里**——静默失败会让人以为
   「按钮点了没反应」，而这正是财务线里最容易被忽略的一类卡点。 */
describe('invoice-intake InvoiceIntakeRow：去开票', () => {
  it('行上没有合同：禁用并说明「尚未匹配项目」，也不去读项目', () => {
    const row = intake({ suggested_contract_id: null, suggested_contract_name: null, candidates: [] })
    renderRow(<InvoiceIntakeRow intake={row} busy={false} onConfirm={noop} onChange={noop} onDetail={noop} />)

    const btn = screen.getByRole('button', { name: /去开票/ }) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
    expect(btn.title).toBe('尚未匹配项目，先确认绑定')
    expect(contractMock.getContract).not.toHaveBeenCalled()
  })

  it('合同上没有律所ID：禁用并说明「未关联律所 OA」', async () => {
    contractMock.getContract.mockResolvedValue({ law_firm_oa_guid: null, law_firm_oa_url: null })
    renderRow(<InvoiceIntakeRow intake={intake()} busy={false} onConfirm={noop} onChange={noop} onDetail={noop} />)

    const btn = screen.getByRole('button', { name: /去开票/ }) as HTMLButtonElement
    await waitFor(() => expect(btn.title).toContain('未关联律所 OA'))
    expect(btn.disabled).toBe(true)
    expect(contractMock.getContract).toHaveBeenCalledWith(160)
  })

  it('合同有律所ID：按钮可用，点了走同一个开票触发（无头预填会话，只传合同 id）并弹接管弹窗', async () => {
    renderRow(<InvoiceIntakeRow intake={intake()} busy={false} onConfirm={noop} onChange={noop} onDetail={noop} />)

    const btn = screen.getByRole('button', { name: '去开票' }) as HTMLButtonElement
    // 合同那一路读回来之前是禁用态（title 说「正在读取…」），读到 guid 才可点
    await waitFor(() => expect(btn.disabled).toBe(false))
    fireEvent.click(btn)
    await waitFor(() => expect(oaMock.openInvoiceRequest).toHaveBeenCalledWith({ id: 160 }))
    await waitFor(() => expect(takeoverMock.BrowserTakeoverDialog).toHaveBeenCalled())
    const props = takeoverMock.BrowserTakeoverDialog.mock.calls[0]?.[0]
    expect(props).toMatchObject({ open: true, sessionId: 's1', url: 'https://ims.jtn.com/x' })
    expect(takeoverMock.BrowserTakeoverDialog.mock.calls[0]?.[0].onClose).toBeTypeOf('function')
  })

  it('开票失败：toast.error 提示文案（不弹接管弹窗）', async () => {
    oaMock.openInvoiceRequest.mockResolvedValue({ ok: false, via: 'server', message: '打开开票页失败', sessionId: null, url: '', needOaLogin: false })
    const { toast } = await import('sonner')
    renderRow(<InvoiceIntakeRow intake={intake()} busy={false} onConfirm={noop} onChange={noop} onDetail={noop} />)
    const btn = screen.getByRole('button', { name: '去开票' }) as HTMLButtonElement
    await waitFor(() => expect(btn.disabled).toBe(false))
    fireEvent.click(btn)
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('打开开票页失败'))
    expect(takeoverMock.BrowserTakeoverDialog).not.toHaveBeenCalled()
  })
})
