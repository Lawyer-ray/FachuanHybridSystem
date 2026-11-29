// @vitest-environment jsdom
/**
 * 归档检查清单面板：对标 Django admin 那张清单的准入判定与几个批量动作。
 *
 * 钉四件事：
 * 1. **必填项不齐就不许归档**（可选缺不影响），原因写在抬头里；
 * 2. 清单默认收起，摘要与「确认归档」常驻；
 * 3. 精简视图过滤口径与 admin 一致（只留模板项 + 已完成项）；
 * 4. 批量动作真的打到归档端点（`/archive/generate-folder` 等）。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  getArchiveChecklist: vi.fn(),
  generateArchiveFolder: vi.fn(),
  syncCaseMaterials: vi.fn(),
  scaleArchiveToA4: vi.fn(),
  toggleCompactArchive: vi.fn(),
  uploadArchiveItem: vi.fn(),
  deleteArchiveMaterial: vi.fn(),
  confirmArchive: vi.fn(),
}))
vi.mock('../../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../api')>()),
  ...api,
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

import { ArchiveChecklistPanel } from './ArchiveChecklistPanel'

function wrap(ui: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}

function item(over: Record<string, unknown>) {
  return {
    template: null,
    auto_detect: null,
    material_ids: [],
    materials: [],
    has_case_material: false,
    ...over,
  }
}

/** 诉讼清单：2 项齐、1 项必填未完成（起诉状，可从案件材料同步） */
function checklist(over: Record<string, unknown> = {}) {
  return {
    archive_category: 'litigation',
    archive_category_label: '诉讼/仲裁',
    compact_archive: false,
    items: [
      item({ code: 'lt_1', name: '案卷封面', required: true, completed: true, template: 'case_cover', source: 'template' }),
      item({
        code: 'lt_4',
        name: '委托合同、风险告知书',
        required: true,
        completed: true,
        source: 'contract',
        material_ids: [11],
        materials: [
          { id: 11, original_filename: '委托合同.pdf', category: 'contract_original', source: 'contract', source_label: '合同正本', order: 0 },
        ],
      }),
      item({ code: 'lt_9', name: '起诉状', required: true, completed: false, source: 'case', has_case_material: true }),
      item({ code: 'lt_5', name: '收费凭证', required: false, completed: false, source: 'contract' }),
    ],
    completed_count: 2,
    total_count: 3,
    required_completed_count: 2,
    required_total_count: 3,
    completion_percentage: 66.7,
    ...over,
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  api.getArchiveChecklist.mockResolvedValue(checklist())
})

describe('ArchiveChecklistPanel', () => {
  it('必填项没齐：抬头说缺谁，确认归档禁用', async () => {
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} />)

    expect(screen.getByText('归档检查清单')).toBeTruthy()
    // 等清单真的回来（类别徽章来自响应）——否则断言会跑在 loading 上
    expect(await screen.findByText('诉讼/仲裁')).toBeTruthy()
    expect(screen.getByText('2/3')).toBeTruthy()
    expect(screen.getByText(/缺 1 项必填：起诉状/)).toBeTruthy()
    expect(api.getArchiveChecklist).toHaveBeenCalledWith(448)

    const btn = screen.getByRole('button', { name: '确认归档' }) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
    // 收起状态不渲染清单本体：抽屉里 12~20 项不能默认铺满
    expect(screen.queryByText('案卷封面')).toBeNull()
  })

  it('展开后逐项列出，模板项与来源都有标记；批量动作真的打到归档端点', async () => {
    api.generateArchiveFolder.mockResolvedValue({ success: true, generated_docs: ['a.pdf', 'b.pdf'], archive_dir: '/x', errors: [] })
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} />)
    await screen.findByText('诉讼/仲裁')

    fireEvent.click(screen.getByRole('button', { name: /清单 4/ }))

    expect(screen.getByText('案卷封面')).toBeTruthy()
    expect(screen.getByText('起诉状')).toBeTruthy()
    // 来源标签：模板项 = 系统生成；合同项 = 合同正本；案件项在未完成时提示可同步
    expect(screen.getByText('系统生成')).toBeTruthy()
    // 「合同正本」既出现在清单项来源标签上，也出现在材料自身的来源标签上
    expect(screen.getAllByText('合同正本').length).toBeGreaterThan(1)
    expect(screen.getByText('可从案件材料同步')).toBeTruthy()
    // 已有材料名展示出来
    expect(screen.getByText('委托合同.pdf')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '生成归档文件夹' }))
    await waitFor(() => expect(api.generateArchiveFolder).toHaveBeenCalledWith(448))
  })

  it('精简视图：未完成的非模板项不显示（与 admin 同口径）', async () => {
    api.getArchiveChecklist.mockResolvedValue(checklist({ compact_archive: true }))
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} />)
    await screen.findByText('诉讼/仲裁')

    // 精简下 visibleItems 只剩模板项 + 已完成项，共 2 项
    fireEvent.click(screen.getByRole('button', { name: /清单 2/ }))

    expect(screen.getByText('案卷封面')).toBeTruthy()
    expect(screen.getByText('委托合同、风险告知书')).toBeTruthy()
    expect(screen.queryByText('起诉状')).toBeNull()
    expect(screen.queryByText('收费凭证')).toBeNull()
  })
})
