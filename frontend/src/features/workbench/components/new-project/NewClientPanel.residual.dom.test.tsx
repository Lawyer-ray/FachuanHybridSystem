// @vitest-environment jsdom
/**
 * 建档浮层的两处「**只认自己看得到的东西**」的兜底（`NewClientPanel.dom.test.tsx` 未铺到的半边）：
 *
 * 1. **证件没读出证件号就不许清空那一格**。识别是预填，不是覆盖：
 *    身份证背面 / 照片糊了都可能只认出姓名与住址，手填到一半的证件号被
 *    `setIdNumber(undefined)` 抹掉，律师会以为是自己打错了。
 * 2. **只有回车才查企业**。关键词框是受控输入框，`onKeyDown` 只该认 `Enter`：
 *    把别的按键也当成「查」，律师每打一个字就打一次企业接口。
 *
 * 企业检索与证件识别两个接口都换桩，其余逻辑走真实实现（与既有测试同一套做法）。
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

import type { CompanyHit } from './PartyChips'
import { NewClientPanel } from './NewClientPanel'

const HIT: CompanyHit = {
  company_id: 'c1',
  company_name: '某乙贸易有限公司',
  legal_person: '周某某',
  status: '在营',
  phone: '020-11111111',  // privacy-allow：测试夹具（虚构数据，非真实当事人/案号/电话）
}

function renderPanel(over: Partial<Parameters<typeof NewClientPanel>[0]> = {}) {
  render(
    <NewClientPanel
      partyName="张某某"
      role="PRINCIPAL"
      onCreateClient={vi.fn().mockResolvedValue({ id: 11, name: '某乙贸易有限公司' })}
      onCreated={vi.fn()}
      onClose={vi.fn()}
      {...over}
    />,
  )
}

function pasteImage() {
  fireEvent.paste(document, {
    clipboardData: { items: [{ type: 'image/png', getAsFile: () => new File(['x'], 'doc.png', { type: 'image/png' }) }] },
  })
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('NewClientPanel 贴证件：没识别到的格子一个都不许动', () => {
  it('证件只认出姓名与住址时，手填的证件号原样保留（识别是预填，不是覆盖）', async () => {
    api.recognizeIdentityDoc.mockResolvedValue({
      success: true,
      doc_type: 'id_card',
      confidence: 0.9,
      extracted_data: { name: '张某某', address: '广州市天河区某某路 5 号' },
    })
    renderPanel()

    const idInput = screen.getByLabelText('身份证号') as HTMLInputElement
    fireEvent.change(idInput, { target: { value: '440101199001010000' } })

    pasteImage()

    await waitFor(() => expect((screen.getByLabelText('住址') as HTMLInputElement).value).toBe('广州市天河区某某路 5 号'))
    expect(idInput.value).toBe('440101199001010000')
  })
})

describe('NewClientPanel 查企业：键盘只认回车', () => {
  it('敲字母 / 修饰键都不发请求；回车才查一次', async () => {
    const onSearchCompany = vi.fn().mockResolvedValue([HIT])
    renderPanel({ onSearchCompany })

    fireEvent.click(screen.getByRole('button', { name: '法人' }))
    const keyword = screen.getByLabelText('企业名称关键词')
    fireEvent.change(keyword, { target: { value: '某乙' } })

    fireEvent.keyDown(keyword, { key: 'a' })
    fireEvent.keyDown(keyword, { key: 'Shift' })
    expect(onSearchCompany).not.toHaveBeenCalled()

    fireEvent.keyDown(keyword, { key: 'Enter' })
    await waitFor(() => expect(onSearchCompany).toHaveBeenCalledTimes(1))
    expect(onSearchCompany).toHaveBeenCalledWith('某乙')
    expect(await screen.findByText('某乙贸易有限公司')).toBeTruthy()
  })
})
