// @vitest-environment jsdom
/**
 * 「新增当事人」弹窗（`NewPartyDialog`）：客户库里没有的人靠它建档。
 *
 * 钉住五件不能错的事：
 *
 * 1. **字段按类型给，不硬凑**：自然人没有「法定代表人」，法人的法定代表人**必填**（后端
 *    `_validate_create_data` 对法人为空的载荷直接 400 `MISSING_LEGAL_REPRESENTATIVE`），
 *    非法人组织的负责人可留空。把这一下发现在按钮上，律师就不会拿到一条看不懂的报错。
 * 2. **身份三档（委托人 / 受益人 / 对方当事人）要能改**：容器只凭它定 `is_our_client`，
 *    弹窗里选错一侧，对方当事人就会被写成本所客户，利冲从此把这名对方当老客户。
 * 3. **识别只做预填**：营业执照 → 法人 + 全称/信用代码/法代，身份证 → 自然人；律师手选过
 *    类型之后证件不许再改它。认出证件却没读出字段时必须直说，否则人对着空表单以为坏了。
 * 4. **识别中不许提交**，且关窗再打开必须把「识别中」归零——否则按钮永远灰着
 *    （上一次识别被 abort 后 `recognizing` 停在 true，`canSubmit` 恒 false）。
 * 5. **关窗要掐掉在途识别**：后端那份识别要跑几十秒，人已经放弃等待了就别再占着连接。
 *
 * 只把 `recognizeIdentityDoc` 换成桩，`partyFromIdDoc` 用真实映射——「营业执照的信用代码
 * 不写进身份证号那格」这类口径正是这条链路最容易写错的地方。
 */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({ recognizeIdentityDoc: vi.fn() }))

// 识别实现已下沉到 `@/lib/identity-doc`（当事人库与工作台共用），mock 边界跟着它走：
// 只把 `recognizeIdentityDoc` 换成桩，`partyFromIdDoc` 保持真实映射。
vi.mock('@/lib/identity-doc', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  recognizeIdentityDoc: api.recognizeIdentityDoc,
}))

import { NewPartyDialog } from './NewPartyDialog'

const ID_CARD = {
  success: true,
  doc_type: 'id_card',
  confidence: 0.93,
  extracted_data: {
    name: '张某某', // privacy-allow 虚构姓名
    id_number: '440101199001010000', // privacy-allow 虚构证件号
    phone: '13800000000', // privacy-allow 虚构手机号
    address: '广州市天河区某某路 5 号',
  },
}

const BUSINESS_LICENSE = {
  success: true,
  doc_type: 'business_license',
  confidence: 0.81,
  extracted_data: {
    company_name: '某乙贸易有限公司', // privacy-allow 虚构企业
    credit_code: '91440101MA5DDDDDDD', // privacy-allow 虚构信用代码
    legal_representative: '周某某', // privacy-allow 虚构姓名
  },
}

function renderDialog(over: Partial<Parameters<typeof NewPartyDialog>[0]> = {}) {
  const onClose = vi.fn()
  const onSubmit = vi.fn()
  const props = {
    open: true,
    defaultName: '张某某',
    defaultRole: 'PRINCIPAL',
    onClose,
    onSubmit,
    ...over,
  }
  const view = render(<NewPartyDialog {...props} />)
  return { ...view, onClose, onSubmit, props }
}

const submitButton = () => screen.getByRole('button', { name: '建档并添加' }) as HTMLButtonElement
const fileInput = () => screen.getByLabelText('选择证件图片') as HTMLInputElement

function pasteImage() {
  const file = new File(['x'], 'id.png', { type: 'image/png' })
  fireEvent.paste(document, { clipboardData: { items: [{ type: 'image/png', getAsFile: () => file }] } })
  return file
}

beforeEach(() => {
  vi.clearAllMocks()
  api.recognizeIdentityDoc.mockResolvedValue(ID_CARD)
})

afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
  Reflect.deleteProperty(URL, 'createObjectURL')
  Reflect.deleteProperty(URL, 'revokeObjectURL')
})

describe('NewPartyDialog 类型与字段', () => {
  it('组织名默认猜成法人：要在「法定代表人」填了之后才能提交', () => {
    renderDialog({ defaultName: '某乙贸易有限公司' })

    expect(screen.getByRole('button', { name: '法人' }).getAttribute('aria-pressed')).toBe('true')
    expect(submitButton().disabled).toBe(true)

    fireEvent.change(screen.getByLabelText('法定代表人'), { target: { value: '周某某' } })

    expect(submitButton().disabled).toBe(false)
  })

  it('自然人没有「法定代表人」这两栏，证件号那格叫身份证号', () => {
    renderDialog({ defaultName: '张某某' })

    expect(screen.getByRole('button', { name: '自然人' }).getAttribute('aria-pressed')).toBe('true')
    expect(screen.queryByLabelText('法定代表人')).toBeNull()
    expect(screen.queryByLabelText('法定代表人身份证号')).toBeNull()
    expect(screen.getByLabelText('身份证号')).toBeTruthy()
    expect(screen.getByLabelText('住址')).toBeTruthy()
    expect(submitButton().disabled).toBe(false)
  })

  it('非法人组织：负责人可留空，字段仍然按类型给', () => {
    renderDialog({ defaultName: '某丁合伙' })

    fireEvent.click(screen.getByRole('button', { name: '非法人组织' }))

    expect(screen.getByLabelText('负责人')).toBeTruthy()
    expect(screen.getByLabelText('法定代表人身份证号')).toBeTruthy()
    expect(screen.getByLabelText('统一社会信用代码')).toBeTruthy()
    expect(submitButton().disabled).toBe(false)
  })

  it('名称为空就不许提交（不许建一个无名客户）', () => {
    renderDialog({ defaultName: '' })

    expect(submitButton().disabled).toBe(true)

    fireEvent.change(screen.getByLabelText('当事人名称'), { target: { value: '张某某' } })

    expect(submitButton().disabled).toBe(false)
  })

  it('打开时以调用方给的名字与身份为准（同一个人改完名字再来）', () => {
    const { rerender, props } = renderDialog({ defaultName: '张某某', defaultRole: 'OPPOSING' })

    expect((screen.getByLabelText('当事人名称') as HTMLInputElement).value).toBe('张某某')
    expect(screen.getByRole('button', { name: '对方当事人' }).getAttribute('aria-pressed')).toBe('true')

    rerender(<NewPartyDialog {...props} defaultName="李某某" defaultRole="BENEFICIARY" />)

    expect((screen.getByLabelText('当事人名称') as HTMLInputElement).value).toBe('李某某')
    expect(screen.getByRole('button', { name: '受益人' }).getAttribute('aria-pressed')).toBe('true')
  })
})

describe('NewPartyDialog 提交载荷', () => {
  it('身份可以在弹窗里改，提交时按新的那一档（容器据此定 is_our_client）', () => {
    const { onSubmit } = renderDialog({ defaultName: '张某某', defaultRole: 'OPPOSING' })

    fireEvent.click(screen.getByRole('button', { name: '受益人' }))
    fireEvent.click(submitButton())

    expect(onSubmit).toHaveBeenCalledWith({ name: '张某某', clientType: 'natural', role: 'BENEFICIARY' })
  })

  it('填了的可选字段才进载荷（空的键不能变成「已填空串」）', () => {
    const { onSubmit } = renderDialog({ defaultName: '张某某' })

    fireEvent.change(screen.getByLabelText('身份证号'), { target: { value: '440101199001010000' } })
    fireEvent.change(screen.getByLabelText('联系电话'), { target: { value: '13800000000' } })  // privacy-allow：测试夹具（虚构数据，非真实当事人/案号/电话）
    fireEvent.change(screen.getByLabelText('住址'), { target: { value: '广州市天河区某某路 5 号' } })
    fireEvent.click(submitButton())

    expect(onSubmit).toHaveBeenCalledWith({
      name: '张某某',
      clientType: 'natural',
      idNumber: '440101199001010000',
      phone: '13800000000',  // privacy-allow：测试夹具（虚构数据，非真实当事人/案号/电话）
      address: '广州市天河区某某路 5 号',
      role: 'PRINCIPAL',
    })
  })

  it('法人的法代与法代身份证号一并透传', () => {
    const { onSubmit } = renderDialog({ defaultName: '某乙贸易有限公司' })

    fireEvent.change(screen.getByLabelText('统一社会信用代码'), { target: { value: '91440101MA5DDDDDDD' } })
    fireEvent.change(screen.getByLabelText('法定代表人'), { target: { value: '周某某' } })
    fireEvent.change(screen.getByLabelText('法定代表人身份证号'), { target: { value: '440101199001010000' } })
    fireEvent.change(screen.getByLabelText('地址'), { target: { value: '广州市海珠区某某路 9 号' } })
    fireEvent.click(submitButton())

    expect(onSubmit).toHaveBeenCalledWith({
      name: '某乙贸易有限公司',
      clientType: 'legal',
      legalRepresentative: '周某某',
      legalRepresentativeIdNumber: '440101199001010000',
      idNumber: '91440101MA5DDDDDDD',
      address: '广州市海珠区某某路 9 号',
      role: 'PRINCIPAL',
    })
  })

  it('「取消」只关窗，不提交', () => {
    const { onClose, onSubmit } = renderDialog()

    fireEvent.click(screen.getByRole('button', { name: '取消' }))

    expect(onClose).toHaveBeenCalledTimes(1)
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('按 Esc 关窗也走 onClose（弹窗自己的关闭手势）', () => {
    const { onClose } = renderDialog()

    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' })

    expect(onClose).toHaveBeenCalled()
  })
})

describe('NewPartyDialog 贴证件识别', () => {
  it('贴身份证：回填名称/证件号/电话/住址，并说明认出了什么、置信度多少', async () => {
    renderDialog({ defaultName: '' })

    pasteImage()

    await waitFor(() => expect((screen.getByLabelText('当事人名称') as HTMLInputElement).value).toBe('张某某'))
    expect((screen.getByLabelText('身份证号') as HTMLInputElement).value).toBe('440101199001010000')
    expect((screen.getByLabelText('联系电话') as HTMLInputElement).value).toBe('13800000000')  // privacy-allow：测试夹具（虚构数据，非真实当事人/案号/电话）
    expect((screen.getByLabelText('住址') as HTMLInputElement).value).toBe('广州市天河区某某路 5 号')
    expect(screen.getByText(/已识别：身份证/)).toBeTruthy()
    expect(screen.getByText(/置信度 93%/)).toBeTruthy()
  })

  it('贴营业执照且没手选过类型：类型跟着证件变法人，全称/信用代码/法代一起填', async () => {
    api.recognizeIdentityDoc.mockResolvedValue(BUSINESS_LICENSE)
    renderDialog({ defaultName: '' })

    pasteImage()

    await waitFor(() => expect(screen.getByRole('button', { name: '法人' }).getAttribute('aria-pressed')).toBe('true'))
    expect((screen.getByLabelText('当事人名称') as HTMLInputElement).value).toBe('某乙贸易有限公司')
    expect((screen.getByLabelText('统一社会信用代码') as HTMLInputElement).value).toBe('91440101MA5DDDDDDD')
    expect((screen.getByLabelText('法定代表人') as HTMLInputElement).value).toBe('周某某')
  })

  it('单独一张法定代表人身份证：只补法代与法代身份证号，类型与名称都不动', async () => {
    api.recognizeIdentityDoc.mockResolvedValue({
      success: true,
      doc_type: 'legal_rep_id_card',
      confidence: 0.7,
      extracted_data: { name: '周某某', id_number: '440101199001010000' }, // privacy-allow 虚构
    })
    renderDialog({ defaultName: '某乙贸易有限公司' })

    pasteImage()

    await waitFor(() => expect((screen.getByLabelText('法定代表人') as HTMLInputElement).value).toBe('周某某'))
    expect((screen.getByLabelText('法定代表人身份证号') as HTMLInputElement).value).toBe('440101199001010000')
    // 这张证件不决定类型：法人还是法人，名称（营业执照全称）不被法代姓名顶掉
    expect(screen.getByRole('button', { name: '法人' }).getAttribute('aria-pressed')).toBe('true')
    expect((screen.getByLabelText('当事人名称') as HTMLInputElement).value).toBe('某乙贸易有限公司')
  })

  it('律师手选过类型后，证件不再改类型（自然人贴到营业执照也还是自然人）', async () => {
    api.recognizeIdentityDoc.mockResolvedValue(BUSINESS_LICENSE)
    renderDialog({ defaultName: '张某某' })

    fireEvent.click(screen.getByRole('button', { name: '自然人' }))
    pasteImage()

    await waitFor(() => expect((screen.getByLabelText('联系电话') as HTMLInputElement).value).toBe(''))
    expect(await screen.findByText(/已识别：营业执照/)).toBeTruthy()
    expect(screen.getByRole('button', { name: '自然人' }).getAttribute('aria-pressed')).toBe('true')
    expect(screen.getByLabelText('身份证号')).toBeTruthy()
  })

  it('认出了证件类型但没读出能填的字段：直说（否则人对着空表单以为功能坏了）', async () => {
    api.recognizeIdentityDoc.mockResolvedValue({
      success: true,
      doc_type: 'business_license',
      confidence: 0.2,
      extracted_data: {},
    })
    renderDialog({ defaultName: '某乙贸易有限公司' })

    pasteImage()

    expect(await screen.findByText(/认出是营业执照，但没读出能填的字段/)).toBeTruthy()
  })

  it('认不出的证件类型原样显示代码，不吞掉排障线索', async () => {
    api.recognizeIdentityDoc.mockResolvedValue({
      success: true,
      doc_type: 'vehicle_license',
      confidence: 0,
      extracted_data: {},
    })
    renderDialog({ defaultName: '' })

    pasteImage()

    expect(await screen.findByText(/认出是vehicle_license，但没读出能填的字段/)).toBeTruthy()
  })

  it('认不出的证件类型但读出了字段：已识别那行原样显示代码（不吞排障线索）', async () => {
    api.recognizeIdentityDoc.mockResolvedValue({
      success: true,
      doc_type: 'vehicle_license',
      confidence: 0.55,
      extracted_data: { name: '张某某' }, // privacy-allow 虚构姓名
    })
    renderDialog({ defaultName: '' })

    pasteImage()

    expect(await screen.findByText(/已识别：vehicle_license/)).toBeTruthy()
    expect(screen.getByText(/置信度 55%/)).toBeTruthy()
    expect((screen.getByLabelText('当事人名称') as HTMLInputElement).value).toBe('张某某')
  })

  it('识别失败（success:false）：显示后端给的原因，表单不清空', async () => {
    api.recognizeIdentityDoc.mockResolvedValue({
      success: false,
      doc_type: 'id_card',
      confidence: 0,
      extracted_data: {},
      error: '图片太模糊，认不出证件',
    })
    renderDialog({ defaultName: '张某某' })

    pasteImage()

    expect(await screen.findByText('图片太模糊，认不出证件')).toBeTruthy()
    expect((screen.getByLabelText('当事人名称') as HTMLInputElement).value).toBe('张某某')
  })

  it('识别失败但后端没给原因：给一句能自己决定的文案', async () => {
    api.recognizeIdentityDoc.mockResolvedValue({
      success: false,
      doc_type: 'id_card',
      confidence: 0,
      extracted_data: {},
      error: '',
    })
    renderDialog()

    pasteImage()

    expect(await screen.findByText('这张图没认出来，可以手填，或换一张更清楚的')).toBeTruthy()
  })

  it('云端 OCR 排队超时：说清「可以先手填」，不停在「请稍后重试」', async () => {
    const timeout = new Error('请求超时，请稍后重试')
    timeout.name = 'TimeoutError'
    api.recognizeIdentityDoc.mockRejectedValue(timeout)
    renderDialog()

    pasteImage()

    expect(await screen.findByText(/识别用时过长已中断：可以先手填/)).toBeTruthy()
  })

  it('选择文件与拖入图片都能触发识别', async () => {
    renderDialog({ defaultName: '' })

    const picked = new File(['x'], 'id.png', { type: 'image/png' })
    fireEvent.change(fileInput(), { target: { files: [picked] } })

    await waitFor(() => expect(api.recognizeIdentityDoc).toHaveBeenCalledTimes(1))
    expect(api.recognizeIdentityDoc.mock.calls[0]?.[0]).toBe(picked)

    const dropped = new File(['y'], 'license.png', { type: 'image/png' })
    fireEvent.drop(fileInput().parentElement!, { dataTransfer: { files: [dropped] } })

    await waitFor(() => expect(api.recognizeIdentityDoc).toHaveBeenCalledTimes(2))
    expect(api.recognizeIdentityDoc.mock.calls[1]?.[0]).toBe(dropped)
  })

  it('拖图片进来时吃掉 dragover（不吃就收不到 drop），没文件时不误识别', async () => {
    renderDialog()

    expect(fireEvent.dragOver(fileInput().parentElement!)).toBe(false)

    fireEvent.drop(fileInput().parentElement!, { dataTransfer: { files: [] } })

    await waitFor(() => expect(screen.getByText(/按 Ctrl\/⌘\+V 粘贴身份证照片/)).toBeTruthy())
    expect(api.recognizeIdentityDoc).not.toHaveBeenCalled()
  })

  it('「选择图片」按钮去点隐藏的 file input（选图入口必须真能打开文件框）', () => {
    renderDialog()
    const clickSpy = vi.spyOn(HTMLInputElement.prototype, 'click')
    try {
      fireEvent.click(screen.getByRole('button', { name: /选择图片/ }))

      expect(clickSpy).toHaveBeenCalledTimes(1)
      expect(clickSpy.mock.instances[0]).toBe(fileInput())
    } finally {
      clickSpy.mockRestore()
    }
  })

  it('粘贴事件里没有 clipboardData（非浏览器粘贴）：不报错、不触发识别', async () => {
    renderDialog()

    expect(() => fireEvent.paste(document)).not.toThrow()
    expect(api.recognizeIdentityDoc).not.toHaveBeenCalled()
    expect(screen.getByText(/按 Ctrl\/⌘\+V 粘贴身份证照片/)).toBeTruthy()
  })

  it('粘贴的不是图片：不触发识别', async () => {
    renderDialog()

    fireEvent.paste(document, { clipboardData: { items: [{ type: 'text/plain', getAsFile: () => null }] } })

    await waitFor(() => expect(screen.getByText(/按 Ctrl\/⌘\+V 粘贴身份证照片/)).toBeTruthy())
    expect(api.recognizeIdentityDoc).not.toHaveBeenCalled()
  })

  it('剪贴板同时带文字和图片、粘在「当事人名称」输入框里：让文本粘贴生效，不吞字也不触发识别', async () => {
    // 网页选区 / Word 里的图文混排复制会同时给出 text/* 与 image/*，这时人要的是粘文字
    renderDialog()
    const nameInput = screen.getByLabelText('当事人名称')
    const file = new File(['x'], 'id.png', { type: 'image/png' })

    // fireEvent 返回 true = 事件没被 preventDefault，浏览器默认的文本粘贴照常执行
    expect(
      fireEvent.paste(nameInput, {
        clipboardData: {
          items: [
            { type: 'text/plain', getAsFile: () => null },
            { type: 'image/png', getAsFile: () => file },
          ],
        },
      }),
    ).toBe(true)

    expect(screen.getByText(/按 Ctrl\/⌘\+V 粘贴身份证照片/)).toBeTruthy()
    expect(screen.queryByText(/识别中/)).toBeNull()
    expect(api.recognizeIdentityDoc).not.toHaveBeenCalled()
  })

  it('焦点在「当事人名称」输入框里、剪贴板只有图片：仍然接管并识别（截图 Ctrl+V 的主用法）', async () => {
    renderDialog()

    const prevented = fireEvent.paste(screen.getByLabelText('当事人名称'), {
      clipboardData: { items: [{ type: 'image/png', getAsFile: () => new File(['x'], 'id.png', { type: 'image/png' }) }] },
    })

    expect(prevented).toBe(false)
    await waitFor(() => expect(api.recognizeIdentityDoc).toHaveBeenCalledTimes(1))
  })

  it('换一张图：释放上一张的预览地址，按钮文案变「换一张」', async () => {
    const createObjectURL = vi.fn(() => 'blob:preview-1')
    const revokeObjectURL = vi.fn()
    Object.defineProperty(URL, 'createObjectURL', { value: createObjectURL, writable: true, configurable: true })
    Object.defineProperty(URL, 'revokeObjectURL', { value: revokeObjectURL, writable: true, configurable: true })
    renderDialog()

    fireEvent.change(fileInput(), { target: { files: [new File(['x'], 'id.png', { type: 'image/png' })] } })
    expect(await screen.findByRole('img', { name: '证件预览' })).toBeTruthy()
    expect(screen.getByRole('button', { name: /换一张/ })).toBeTruthy()

    fireEvent.change(fileInput(), { target: { files: [new File(['y'], 'id2.png', { type: 'image/png' })] } })

    await waitFor(() => expect(revokeObjectURL).toHaveBeenCalledWith('blob:preview-1'))
  })

  it('识别中不许提交；关窗重开后「识别中」归零，按钮不再永远灰着', async () => {
    let resolve: (v: typeof ID_CARD) => void = () => {}
    api.recognizeIdentityDoc.mockReturnValue(new Promise((r) => (resolve = r)))
    const { rerender, props } = renderDialog({ defaultName: '张某某' })

    fireEvent.change(fileInput(), { target: { files: [new File(['x'], 'id.png', { type: 'image/png' })] } })

    expect(await screen.findByText(/识别中…/)).toBeTruthy()
    expect(submitButton().disabled).toBe(true)

    rerender(<NewPartyDialog {...props} open={false} />)
    await act(async () => {
      resolve(ID_CARD)
    })
    rerender(<NewPartyDialog {...props} open />)

    expect(screen.queryByText(/识别中…/)).toBeNull()
    expect(submitButton().disabled).toBe(false)
  })

  it('关窗后那次识别报错：自己掐掉的不算失败，重开也不糊红字', async () => {
    let rejectRecognition: (e: unknown) => void = () => {}
    api.recognizeIdentityDoc.mockImplementation(() => new Promise((_resolve, reject) => (rejectRecognition = reject)))
    const { rerender, props } = renderDialog()

    fireEvent.change(fileInput(), { target: { files: [new File(['x'], 'id.png', { type: 'image/png' })] } })
    expect(await screen.findByText(/识别中…/)).toBeTruthy()

    rerender(<NewPartyDialog {...props} open={false} />)
    await act(async () => {
      rejectRecognition(Object.assign(new Error('识别请求已被中断'), { name: 'AbortError' }))
    })
    rerender(<NewPartyDialog {...props} open />)

    expect(screen.queryByText(/识别请求已被中断/)).toBeNull()
    expect(screen.getByText(/按 Ctrl\/⌘\+V 粘贴身份证照片/)).toBeTruthy()
  })

  it('关窗时掐掉在途识别（后端那份要跑几十秒，人已经不等了）', async () => {
    let signal: AbortSignal | undefined
    api.recognizeIdentityDoc.mockImplementation((_file: File, opts: { signal?: AbortSignal }) => {
      signal = opts.signal
      return new Promise(() => {})
    })
    const { rerender, props } = renderDialog()

    fireEvent.change(fileInput(), { target: { files: [new File(['x'], 'id.png', { type: 'image/png' })] } })
    await waitFor(() => expect(signal).toBeTruthy())
    expect(signal?.aborted).toBe(false)

    rerender(<NewPartyDialog {...props} open={false} />)

    expect(signal?.aborted).toBe(true)
  })
})
