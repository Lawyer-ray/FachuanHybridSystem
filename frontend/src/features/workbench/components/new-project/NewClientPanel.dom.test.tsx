// @vitest-environment jsdom
/**
 * 当事人 chip 上的「当场建档」浮层（`NewClientPanel`）。
 *
 * 钉住四件会留下脏档案的事：
 * 1. **自然人的名称取项目名那一段（不可改）**：改名的正确做法是改项目名。浮层里改出来的名字
 *    与项目名里写的对不上，下次打开 chip 又会变回「未建档 —— 客户档案明明建了。
 * 2. **法人的法定代表人必填**：后端 `_validate_create_data` 对 `client_type == legal` 且法代
 *    为空的载荷直接 400（`MISSING_LEGAL_REPRESENTATIVE`）。把这一下发现在按钮上。
 * 3. **建档入参要带上 chip 那一行的身份（`role`）**：容器只凭它定 `is_our_client`，
 *    漏传就分不出我方 / 对方。
 * 4. **识别只做预填**：身份证不覆盖自然人名称（那是项目名的事），营业执照才带全称；
 *    律师手选过类型之后证件不许再改它。
 *
 * 查企业与证件识别两个接口都换成桩，其它逻辑走真实实现。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({ recognizeIdentityDoc: vi.fn() }))

// 识别实现已下沉到 `@/lib/identity-doc`（当事人库与工作台共用），mock 边界跟着它走；
// 其余导出（`partyFromIdDoc` 等）保持真实，回填口径仍由真实映射决定。
vi.mock('@/lib/identity-doc', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  recognizeIdentityDoc: api.recognizeIdentityDoc,
}))

import type { CompanyHit, CreateClientInput } from './PartyChips'
import { NewClientPanel } from './NewClientPanel'

const HIT: CompanyHit = {
  company_id: 'c1',
  company_name: '某乙贸易有限公司',
  legal_person: '周某某',
  status: '在营',
  phone: '020-11111111',  // privacy-allow：测试夹具（虚构数据，非真实当事人/案号/电话）
}

function renderPanel(over: Partial<Parameters<typeof NewClientPanel>[0]> = {}) {
  const onCreateClient = vi.fn().mockResolvedValue({ id: 11, name: '某乙贸易有限公司' })
  const onCreated = vi.fn()
  const onClose = vi.fn()
  render(
    <NewClientPanel
      partyName="张某某"
      role="PRINCIPAL"
      onCreateClient={onCreateClient}
      onCreated={onCreated}
      onClose={onClose}
      {...over}
    />,
  )
  return { onCreateClient, onCreated, onClose }
}

const createButton = () => screen.getByRole('button', { name: '建档' }) as HTMLButtonElement

function pasteImage() {
  fireEvent.paste(document, {
    clipboardData: { items: [{ type: 'image/png', getAsFile: () => new File(['x'], 'doc.png', { type: 'image/png' }) }] },
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  api.recognizeIdentityDoc.mockResolvedValue({
    success: true,
    doc_type: 'id_card',
    confidence: 0.9,
    extracted_data: { name: '张某某', id_number: '440101199001010000', address: '广州市天河区某某路 5 号' },
  })
})

describe('NewClientPanel 自然人 / 法人', () => {
  it('自然人：名称取项目名那一段且只读，没有法人专属字段', () => {
    renderPanel()

    const name = screen.getByLabelText('当事人名称') as HTMLInputElement
    expect(name.value).toBe('张某某')
    expect(name.readOnly).toBe(true)
    expect(screen.queryByLabelText('企业名称关键词')).toBeNull()
    expect(screen.queryByLabelText('法定代表人')).toBeNull()
    expect(createButton().disabled).toBe(false)
  })

  it('法人：要填法定代表人才能建档，且默认没有企业检索时「查企业」不可点', () => {
    renderPanel()

    fireEvent.click(screen.getByRole('button', { name: '法人' }))

    expect(screen.getByLabelText('企业名称关键词')).toBeTruthy()
    expect(createButton().disabled).toBe(true)
    expect((screen.getByRole('button', { name: /查企业/ }) as HTMLButtonElement).disabled).toBe(true)

    fireEvent.change(screen.getByLabelText('名称'), { target: { value: '某乙贸易有限公司' } })
    expect(createButton().disabled).toBe(true)

    fireEvent.change(screen.getByLabelText('法定代表人'), { target: { value: '周某某' } })
    expect(createButton().disabled).toBe(false)
  })

  it('「关闭」把浮层交还上层（不提交任何东西）', () => {
    const { onClose, onCreateClient } = renderPanel()

    fireEvent.click(screen.getByText('关闭'))

    expect(onClose).toHaveBeenCalledTimes(1)
    expect(onCreateClient).not.toHaveBeenCalled()
  })
})

describe('NewClientPanel 查企业', () => {
  it('关键词为空时不发请求（空词查企业只会拿到一堆无关结果）', () => {
    const onSearchCompany = vi.fn().mockResolvedValue([])
    renderPanel({ onSearchCompany })

    fireEvent.click(screen.getByRole('button', { name: '法人' }))
    fireEvent.change(screen.getByLabelText('企业名称关键词'), { target: { value: '   ' } })
    fireEvent.keyDown(screen.getByLabelText('企业名称关键词'), { key: 'Enter' })

    expect(onSearchCompany).not.toHaveBeenCalled()
  })

  it('没接企业接口时在关键词框里回车：不装作查过（不显示「没搜到企业」）', () => {
    renderPanel()

    fireEvent.click(screen.getByRole('button', { name: '法人' }))
    fireEvent.keyDown(screen.getByLabelText('企业名称关键词'), { key: 'Enter' })

    expect(screen.queryByText('没搜到企业；名称可直接按项目名建')).toBeNull()
    expect((screen.getByRole('button', { name: /查企业/ }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('命中企业后点选：名称/电话/法代按企业档案回填', async () => {
    const onSearchCompany = vi.fn().mockResolvedValue([HIT])
    renderPanel({ onSearchCompany })

    fireEvent.click(screen.getByRole('button', { name: '法人' }))
    fireEvent.click(screen.getByRole('button', { name: /查企业/ }))

    fireEvent.click(await screen.findByText('某乙贸易有限公司'))

    expect(onSearchCompany).toHaveBeenCalledWith('张某某')
    expect((screen.getByLabelText('名称') as HTMLInputElement).value).toBe('某乙贸易有限公司')
    expect((screen.getByLabelText('联系电话') as HTMLInputElement).value).toBe('020-11111111')  // privacy-allow：测试夹具（虚构数据，非真实当事人/案号/电话）
    expect((screen.getByLabelText('法定代表人') as HTMLInputElement).value).toBe('周某某')
    expect(createButton().disabled).toBe(false)
  })

  it('一条都没搜到：明说「名称可直接按项目名建」，不让人以为卡住了', async () => {
    renderPanel({ onSearchCompany: vi.fn().mockResolvedValue([]) })

    fireEvent.click(screen.getByRole('button', { name: '法人' }))
    fireEvent.click(screen.getByRole('button', { name: /查企业/ }))

    expect(await screen.findByText('没搜到企业；名称可直接按项目名建')).toBeTruthy()
  })

  it('查企业失败：给出可读原因，手填照旧能建档', async () => {
    renderPanel({ onSearchCompany: vi.fn().mockRejectedValue(new Error('企业接口没配置')) })

    fireEvent.click(screen.getByRole('button', { name: '法人' }))
    fireEvent.click(screen.getByRole('button', { name: /查企业/ }))

    expect(await screen.findByText('企业接口没配置')).toBeTruthy()
  })
})

describe('NewClientPanel 建档载荷', () => {
  it('自然人：名称取项目名那段，带上身份与填了的可选字段', async () => {
    const { onCreateClient, onCreated } = renderPanel({ role: 'OPPOSING' })

    fireEvent.change(screen.getByLabelText('身份证号'), { target: { value: '440101199001010000' } })
    fireEvent.change(screen.getByLabelText('联系电话'), { target: { value: '13800000000' } })  // privacy-allow：测试夹具（虚构数据，非真实当事人/案号/电话）
    fireEvent.change(screen.getByLabelText('住址'), { target: { value: '广州市天河区某某路 5 号' } })
    fireEvent.click(createButton())

    const expected: CreateClientInput = {
      name: '张某某',
      client_type: 'natural',
      phone: '13800000000',  // privacy-allow：测试夹具（虚构数据，非真实当事人/案号/电话）
      id_number: '440101199001010000',
      address: '广州市天河区某某路 5 号',
      role: 'OPPOSING',
    }
    await waitFor(() => expect(onCreateClient).toHaveBeenCalledWith(expected))
    await waitFor(() => expect(onCreated).toHaveBeenCalledWith({ id: 11, name: '某乙贸易有限公司' }))
  })

  it('自然人什么可选字段都不填：载荷里就没有那些键', async () => {
    const { onCreateClient } = renderPanel()

    fireEvent.click(createButton())

    await waitFor(() =>
      expect(onCreateClient).toHaveBeenCalledWith({
        name: '张某某',
        client_type: 'natural',
        phone: '',
        role: 'PRINCIPAL',
      }),
    )
  })

  it('法人：法定代表人原样透传（后端缺这一格必 400）', async () => {
    const { onCreateClient } = renderPanel()

    fireEvent.click(screen.getByRole('button', { name: '法人' }))
    fireEvent.change(screen.getByLabelText('名称'), { target: { value: '某乙贸易有限公司' } })
    fireEvent.change(screen.getByLabelText('统一社会信用代码'), { target: { value: '91440101MA5EEEEEEE' } })
    fireEvent.change(screen.getByLabelText('法定代表人'), { target: { value: '周某某' } })
    fireEvent.change(screen.getByLabelText('地址'), { target: { value: '广州市海珠区某某路 9 号' } })
    fireEvent.click(createButton())

    await waitFor(() =>
      expect(onCreateClient).toHaveBeenCalledWith({
        name: '某乙贸易有限公司',
        client_type: 'legal',
        phone: '',
        legal_representative: '周某某',
        id_number: '91440101MA5EEEEEEE',
        address: '广州市海珠区某某路 9 号',
        role: 'PRINCIPAL',
      }),
    )
  })

  it('法人只填名称与法代：载荷里没有信用代码 / 地址的键', async () => {
    const { onCreateClient } = renderPanel()

    fireEvent.click(screen.getByRole('button', { name: '法人' }))
    fireEvent.change(screen.getByLabelText('名称'), { target: { value: '某乙贸易有限公司' } })
    fireEvent.change(screen.getByLabelText('法定代表人'), { target: { value: '周某某' } })
    fireEvent.click(createButton())

    await waitFor(() =>
      expect(onCreateClient).toHaveBeenCalledWith({
        name: '某乙贸易有限公司',
        client_type: 'legal',
        phone: '',
        legal_representative: '周某某',
        role: 'PRINCIPAL',
      }),
    )
  })

  it('建档失败：就地显示原因，浮层不关（已经填的内容不能丢）', async () => {
    const onCreateClient = vi.fn().mockRejectedValue(new Error('统一社会信用代码已存在'))
    const onCreated = vi.fn()
    renderPanel({ onCreateClient, onCreated })

    fireEvent.click(createButton())

    expect(await screen.findByText('统一社会信用代码已存在')).toBeTruthy()
    expect(onCreated).not.toHaveBeenCalled()
    expect((screen.getByLabelText('当事人名称') as HTMLInputElement).value).toBe('张某某')
  })
})

describe('NewClientPanel 贴证件预填', () => {
  it('身份证：只补证件号/电话/住址，不动自然人名称（名称是项目名的事）', async () => {
    renderPanel()

    pasteImage()

    await waitFor(() => expect((screen.getByLabelText('身份证号') as HTMLInputElement).value).toBe('440101199001010000'))
    expect((screen.getByLabelText('住址') as HTMLInputElement).value).toBe('广州市天河区某某路 5 号')
    expect((screen.getByLabelText('当事人名称') as HTMLInputElement).value).toBe('张某某')
  })

  it('营业执照：类型跟着证件变法人，并填全称与法定代表人', async () => {
    api.recognizeIdentityDoc.mockResolvedValue({
      success: true,
      doc_type: 'business_license',
      confidence: 0.8,
      extracted_data: {
        company_name: '某乙贸易有限公司',
        credit_code: '91440101MA5DDDDDDD',
        legal_representative: '周某某',
        phone: '020-11111111',  // privacy-allow：测试夹具（虚构数据，非真实当事人/案号/电话）
      },
    })
    renderPanel()

    pasteImage()

    await waitFor(() => expect((screen.getByLabelText('名称') as HTMLInputElement).value).toBe('某乙贸易有限公司'))
    expect((screen.getByLabelText('法定代表人') as HTMLInputElement).value).toBe('周某某')
    expect((screen.getByLabelText('联系电话') as HTMLInputElement).value).toBe('020-11111111')  // privacy-allow：测试夹具（虚构数据，非真实当事人/案号/电话）
    expect((screen.getByLabelText('统一社会信用代码') as HTMLInputElement).value).toBe('91440101MA5DDDDDDD')
    expect(screen.getByRole('button', { name: '法人' }).getAttribute('aria-pressed')).toBe('true')
  })

  it('律师手选过类型后，证件不再改它（点过「法人」再贴身份证仍是法人）', async () => {
    renderPanel()

    fireEvent.click(screen.getByRole('button', { name: '法人' }))
    pasteImage()

    expect(await screen.findByText(/已识别：身份证/)).toBeTruthy()
    expect(screen.getByRole('button', { name: '法人' }).getAttribute('aria-pressed')).toBe('true')
    // 类型没被证件换掉：法人专属的字段仍在，自然人那套标签不出现
    expect(screen.getByLabelText('统一社会信用代码')).toBeTruthy()
    expect(screen.queryByLabelText('住址')).toBeNull()
  })
})
