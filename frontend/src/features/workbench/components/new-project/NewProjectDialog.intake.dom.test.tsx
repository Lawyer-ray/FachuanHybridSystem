// @vitest-environment jsdom
/**
 * 「从合同文件识别」这一条线（新版对话框）。
 *
 * 钉住的是四件当初断掉的事：
 * 1. 选一份合同 → 调注入的 `onAnalyzeContract` → 项目名 / 类型 / 收费 / 当事人**回填到表单**；
 * 2. 回填的东西必须真的进**提交载荷**——旧版把草稿存成独立状态、提交走另一条出口，
 *    律师在表单里改的字段压根没提交，屏幕上看到的是 A、落库的是 B；
 * 3. 解析失败只给可读原因：已填内容一个都不动，「创建项目」也不许被锁住；
 * 4. 解析中不许提交（名字马上就变，建出来是半截项目名）。
 *
 * 上传本身是注入的副作用，这里不发真实请求；案由词库与客户库回查是既有接口，mock 掉。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { IntakeAnalyzeResult } from '../../api/intake'
import { mapIntakeDraft } from './use-contract-intake'

const api = vi.hoisted(() => ({
  listCauseDictionary: vi.fn(),
  searchClientSuggestions: vi.fn(),
  searchCauseSuggestions: vi.fn(),
  analyze: vi.fn(),
  onSubmit: vi.fn(),
}))

vi.mock('../../api/project-name', () => ({
  listCauseDictionary: api.listCauseDictionary,
  searchClientSuggestions: api.searchClientSuggestions,
  searchCauseSuggestions: api.searchCauseSuggestions,
}))

// OA 扫码窗在「利冲登录态失效」时会自己弹出来，这里不验它，只别让它真去拉后端浏览器
vi.mock('../../api/conflict', () => ({
  startOaLogin: vi.fn().mockResolvedValue({ state: 'running', message: '', updated_at: 0 }),
  getOaLoginStatus: vi.fn().mockResolvedValue({ state: 'running', message: '', updated_at: 0 }),
}))

import { NewProjectDialog } from './NewProjectDialog'

function wrap(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}

const CONTRACT_NAME = '甲商贸诉乙实业买卖合同纠纷' // privacy-allow 虚构案名

/** 后端 `intake/analyze` 的真实回形：只填能确认的格子，其余进 `needs_review` */
const DRAFT: IntakeAnalyzeResult = {
  draft: {
    fields: {
      name: CONTRACT_NAME,
      case_type: 'labor',
      fee_mode: 'SEMI_RISK',
      fixed_amount: '20000',
      custom_terms: '风险部分按实际回款的 15% 计收',
    },
    parties: [
      {
        name: '甲商贸',
        role_in_contract: '甲方',
        entity_type: 'legal',
        id_number: '',
        legal_representative: '',
        address: '',
        suggested_role: 'PRINCIPAL',
        match_kind: 'exact_name',
        client_id: 61,
        client_label: '甲商贸',
      },
      {
        name: '乙实业',
        role_in_contract: '乙方',
        entity_type: 'legal',
        id_number: '',
        legal_representative: '',
        address: '',
        suggested_role: 'OPPOSING',
        match_kind: 'none',
        client_id: null,
        client_label: '',
      },
    ],
    lawyers: [],
    needs_review: ['fixed_amount'],
    warnings: ['全风险收费但检测到金额「20000」，请确认是否应填前期律师费'],
    confidence: {},
    source_quotes: {},
    notes: '',
    raw_title: '',
    document_kind: 'contract',
  },
  document: {
    filename: '委托合同.docx',
    paragraph_count: 30,
    table_count: 2,
    char_count: 4200,
    truncated: false,
    analyzed_at: '',
  },
  warnings: [],
  model: '平台默认',
}

function contractFile() {
  return new File(['x'], '委托合同.docx', {
    type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  })
}

/** 对话框走 Radix Portal，文件输入渲染在 document.body 下，不在 render 的 container 里 */
function fileInput(): HTMLInputElement {
  const input = document.querySelector('input[type=file]')
  if (!(input instanceof HTMLInputElement)) throw new Error('对话框里没有文件选择框')
  return input
}

beforeEach(() => {
  vi.clearAllMocks()
  api.listCauseDictionary.mockResolvedValue(['买卖合同纠纷'])
  api.searchClientSuggestions.mockResolvedValue([])
  api.searchCauseSuggestions.mockResolvedValue([])
  api.onSubmit.mockResolvedValue(undefined)
  api.analyze.mockResolvedValue(DRAFT)
})

describe('新建项目：从合同文件识别', () => {
  it('未知 suggested_role 不产生角色覆盖，保留名册当前身份供律师确认', () => {
    const unknownRole = {
      ...DRAFT,
      draft: {
        ...DRAFT.draft,
        parties: [{ ...DRAFT.draft.parties[0]!, suggested_role: 'UNKNOWN' }],
      },
    }

    expect(mapIntakeDraft(unknownRole).parties).toEqual([{ name: '甲商贸', clientId: 61 }])
  })

  it('选一份合同 → 名称/类型/收费/当事人回填，并原样进提交载荷', async () => {
    wrap(
      <NewProjectDialog open onOpenChange={vi.fn()} onSubmit={api.onSubmit} onAnalyzeContract={api.analyze} />,
    )

    fireEvent.change(fileInput(), { target: { files: [contractFile()] } })

    await waitFor(() => expect(api.analyze).toHaveBeenCalledWith(expect.any(File)))
    await waitFor(() =>
      expect((screen.getByLabelText('项目名称') as HTMLInputElement).value).toBe(CONTRACT_NAME),
    )

    // 类型：按草稿选中「劳动仲裁」，并且算**手选**（之后不再被名字推断覆盖）
    expect(screen.getByRole('button', { name: '劳动仲裁' }).getAttribute('aria-pressed')).toBe('true')
    // 收费：半风险 + 前期律师费 + 条款原文
    expect(screen.getByRole('button', { name: '半风险收费' }).getAttribute('aria-pressed')).toBe('true')
    expect((screen.getByLabelText(/前期律师费/) as HTMLInputElement).value).toBe('20000')
    expect((document.querySelector('textarea') as HTMLTextAreaElement).value).toBe(DRAFT.draft.fields.custom_terms)
    // 摘要只报可核对的事实：哪份文件、哪些字段要人看一眼、模型的提醒
    expect(screen.getByText(/已按 委托合同\.docx 回填/)).toBeTruthy()
    expect(screen.getByText(/待复核：前期律师费/)).toBeTruthy()
    expect(screen.getByText(DRAFT.draft.warnings[0]!)).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '创建项目' }))

    await waitFor(() => expect(api.onSubmit).toHaveBeenCalledTimes(1))
    const payload = api.onSubmit.mock.calls[0]![0]
    expect(payload.name).toBe(CONTRACT_NAME)
    expect(payload.caseType).toBe('labor')
    expect(payload.causeOfAction).toBe('买卖合同纠纷')
    expect(payload.feeMode).toBe('SEMI_RISK')
    expect(payload.fixedAmount).toBe(20000)
    expect(payload.customTerms).toBe(DRAFT.draft.fields.custom_terms)
    // 当事人：后端已按全称匹配到客户档案的那个带 id 进名册，没匹配到的留空待建档
    const byName = Object.fromEntries(payload.parties.map((p: { name: string }) => [p.name, p]))
    expect(byName['甲商贸']).toEqual({ name: '甲商贸', clientId: 61, role: 'PRINCIPAL' })
    expect(byName['乙实业']).toMatchObject({ clientId: null, role: 'OPPOSING' })
  })

  it('合同写了服务期与签约日 → 三格日期都回填并在提交载荷里带走（以前日期整块被丢掉）', async () => {
    api.analyze.mockResolvedValue({
      ...DRAFT,
      draft: {
        ...DRAFT.draft,
        fields: {
          ...DRAFT.draft.fields,
          start_date: '2026-01-01',
          end_date: '2027-12-31',
          specified_date: '2026-12-22',
        },
      },
    })
    wrap(
      <NewProjectDialog open onOpenChange={vi.fn()} onSubmit={api.onSubmit} onAnalyzeContract={api.analyze} />,
    )

    fireEvent.change(fileInput(), { target: { files: [contractFile()] } })

    await waitFor(() => expect((screen.getByLabelText('服务期开始') as HTMLInputElement).value).toBe('2026-01-01'))
    expect((screen.getByLabelText('服务期结束') as HTMLInputElement).value).toBe('2027-12-31')
    expect((screen.getByLabelText('项目日期') as HTMLInputElement).value).toBe('2026-12-22')

    fireEvent.click(screen.getByRole('button', { name: '创建项目' }))
    await waitFor(() => expect(api.onSubmit).toHaveBeenCalledTimes(1))
    const payload = api.onSubmit.mock.calls[0]![0]
    expect(payload.startDate).toBe('2026-01-01')
    expect(payload.endDate).toBe('2027-12-31')
    expect(payload.specifiedDate).toBe('2026-12-22')
  })

  it('解析失败：显示后端给的原因，已填内容不动、照旧能创建', async () => {
    api.analyze.mockRejectedValue({
      data: { message: '这份 PDF 没有文字层，扫描件请先 OCR 后再上传' },
    })
    wrap(
      <NewProjectDialog open onOpenChange={vi.fn()} onSubmit={api.onSubmit} onAnalyzeContract={api.analyze} />,
    )

    fireEvent.change(screen.getByLabelText('项目名称'), { target: { value: '手写的项目名' } })
    fireEvent.change(fileInput(), { target: { files: [contractFile()] } })

    expect(await screen.findByText('这份 PDF 没有文字层，扫描件请先 OCR 后再上传')).toBeTruthy()
    // 识别只是「帮填」：失败不覆盖、不阻断
    expect((screen.getByLabelText('项目名称') as HTMLInputElement).value).toBe('手写的项目名')
    expect(screen.getByRole('button', { name: '创建项目' }).hasAttribute('disabled')).toBe(false)
  })

  it('解析中锁住「创建项目」，且同一份文件改完能再选一次', async () => {
    let release: (value: IntakeAnalyzeResult) => void = () => {}
    api.analyze.mockImplementation(
      () => new Promise<IntakeAnalyzeResult>((resolve) => {
        release = resolve
      }),
    )
    wrap(
      <NewProjectDialog open onOpenChange={vi.fn()} onSubmit={api.onSubmit} onAnalyzeContract={api.analyze} />,
    )

    fireEvent.change(screen.getByLabelText('项目名称'), { target: { value: '手写的项目名' } })
    fireEvent.change(fileInput(), { target: { files: [contractFile()] } })

    expect(await screen.findByText(/正在解析合同/)).toBeTruthy()
    expect(screen.getByRole('button', { name: '创建项目' }).hasAttribute('disabled')).toBe(true)
    // 文件框被清空：同一份文件（例如律师刚改完）再选一次也要能触发解析
    expect(fileInput().value).toBe('')

    release(DRAFT)
    await waitFor(() => expect((screen.getByLabelText('项目名称') as HTMLInputElement).value).toBe(CONTRACT_NAME))
    expect(screen.getByRole('button', { name: '创建项目' }).hasAttribute('disabled')).toBe(false)
  })

  it('没接上传端点时按钮保持禁用（不假装能识别）', () => {
    wrap(<NewProjectDialog open onOpenChange={vi.fn()} onSubmit={api.onSubmit} />)
    expect(screen.getByLabelText('从合同文件识别').hasAttribute('disabled')).toBe(true)
  })
})

describe('新建项目：把合同拖进窗口', () => {
  /** jsdom 没有真的 DataTransfer，按事件契约给个最小对象就够（只用到 types / files / dropEffect） */
  function fileDrag(files: File[] = [contractFile()]) {
    return { dataTransfer: { files, types: ['Files'], dropEffect: '' } }
  }

  /**
   * 拖放挂在 **window** 上（`useWindowFileDrop`），不是面板：面板边界不是用户的边界——
   * 在面板外一点点松手，浏览器会直接打开文件、把填了一半的表单整个冲掉。
   * 所以这里在「面板内的子元素」和「body」上各拖一次，都算数。
   */
  it('拖一份合同到窗口任意位置 → 松开就能识别，不需要先去点图标', async () => {
    wrap(
      <NewProjectDialog open onOpenChange={vi.fn()} onSubmit={api.onSubmit} onAnalyzeContract={api.analyze} />,
    )

    // 拖到「收费」那一片（面板深处的子元素，既不是输入框也不是图标）
    const target = screen.getByRole('group', { name: '收费方式' })
    fireEvent.dragOver(target, fileDrag())
    expect(screen.getByText('松开即识别这份合同')).toBeTruthy()

    // 在面板外（body）松手也一样：窗口级接管，且不会让浏览器去打开这个文件
    const dropped = fireEvent.drop(document.body, fileDrag())
    expect(dropped).toBe(false) // 返回 false = defaultPrevented，浏览器不会拿它当导航

    await waitFor(() => expect(api.analyze).toHaveBeenCalledWith(expect.any(File)))
    await waitFor(() =>
      expect((screen.getByLabelText('项目名称') as HTMLInputElement).value).toBe(CONTRACT_NAME),
    )
    expect(screen.queryByText('松开即识别这份合同')).toBeNull()
  })

  it('拖的不是文件（选中文字 / 链接）→ 不弹提示层，也不拦默认行为', () => {
    wrap(
      <NewProjectDialog open onOpenChange={vi.fn()} onSubmit={api.onSubmit} onAnalyzeContract={api.analyze} />,
    )

    const notPrevented = fireEvent.dragOver(document.body, {
      dataTransfer: { types: ['text/plain'], files: [], dropEffect: '' },
    })

    expect(notPrevented).toBe(true)
    expect(screen.queryByText('松开即识别这份合同')).toBeNull()
    expect(api.analyze).not.toHaveBeenCalled()
  })

  it('拖着文件直接离开窗口（没有 drop、也没有 dragleave）：提示层自己收起', async () => {
    wrap(
      <NewProjectDialog open onOpenChange={vi.fn()} onSubmit={api.onSubmit} onAnalyzeContract={api.analyze} />,
    )

    fireEvent.dragOver(document.body, fileDrag())
    expect(screen.getByText('松开即识别这份合同')).toBeTruthy()

    // 心跳（dragover）停了 → 半秒内收起。这条替代了不可靠的 dragenter/dragleave 配对。
    await waitFor(() => expect(screen.queryByText('松开即识别这份合同')).toBeNull())
    expect(api.analyze).not.toHaveBeenCalled()
  })

  it('没接上传端点时不接管拖放（不许在页面上凭空弹提示层）', () => {
    wrap(<NewProjectDialog open onOpenChange={vi.fn()} onSubmit={api.onSubmit} />)

    const notPrevented = fireEvent.dragOver(document.body, fileDrag())

    expect(notPrevented).toBe(true)
    expect(screen.queryByText('松开即识别这份合同')).toBeNull()
  })
})
