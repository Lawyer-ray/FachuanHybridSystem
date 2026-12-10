// @vitest-environment jsdom
/**
 * ReaderOverlays 对 DocTodoDrawer「已处理」开关的接线（L7 收口）。
 *
 * `DocTodoDrawer` 早就支持 `reviewChecked` / `onToggleReviewed`，而这两个 prop 都是
 * 可选的——调用方不传，生产里就整份清单都没有开关：功能写好了、律师一次也点不到。
 * 这个文件锁的就是这层接线（而不是抽屉自己的渲染，那在 DocTodoDrawer.dom.test.tsx）：
 * 勾一条 → 页级键进草稿 `reviewChecked`（走 store 的 `update` → 防抖落盘）→
 * 该条降到清单末尾，再点一次能撤回。
 *
 * mock 只打外围副作用层：sonner toast、@/lib/pdf、api 的 saveDraft。store 与
 * draft 纯函数保持真实——「键进草稿」这件事必须用真 store 断言才有意义。
 */
import { fireEvent, render, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const { saveDraftMock } = vi.hoisted(() => ({ saveDraftMock: vi.fn() }))

vi.mock('sonner', () => ({ toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))

// 拦掉 pdfjs：这套浮层只用得到 store 的清理函数，加载真模块会把 worker 拉进 jsdom
vi.mock('@/lib/pdf', () => ({ clearPdfDocuments: vi.fn(), loadPdfDocument: vi.fn() }))

vi.mock('../../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../api')>()
  // `update` 的防抖落盘打到 mock，测试环境零网络
  return { ...actual, saveDraft: saveDraftMock }
})

import type { DraftState, PageQualityByMi } from '../../types'
import { useReader } from '../../store'
import { ReaderOverlays } from './ReaderOverlays'

/** 三页证件缺字段：按缺得多的在前排成 P23（3 项）→ P144（1 项）→ P42（0 项） */
const pageQualityByMi: PageQualityByMi = {
  '0': {
    doc_hints: { '23': 'id_card', '42': 'id_card', '144': 'property_cert' },
    doc_missing: {
      '23': { doc: 'id_card', missing: ['姓名', '身份证号', '住址'] },
      '42': { doc: 'id_card', missing: [] },
      '144': { doc: 'property_cert', missing: ['权证号'] },
    },
  },
}

/** 当前形状的草稿（打开时无需迁移）；`reviewChecked` 缺省 = 旧草稿，一条都没勾过 */
function draftWithoutReviewChecked(): DraftState {
  return {
    mats: [{ partIndex: 0, n: 'a0.pdf', k: 'pdf', pages: 3 }],
    segs: [
      { id: 'seg-1', t: '', fn: 'a0.pdf', fnAuto: 'a0.pdf', refs: [{ mi: 0, p: 1 }, { mi: 0, p: 2 }], manual: false },
    ],
    infos: [],
  }
}

/** 开着的待补录抽屉就是 `DocTodoDrawer`；其余浮层在关闭 / 无任务时不渲染 */
function renderOverlays() {
  return render(
    <ReaderOverlays
      inconsistencyOpen={false}
      onInconsistencyOpenChange={vi.fn()}
      inconsistencies={[]}
      docTodoOpen
      onDocTodoOpenChange={vi.fn()}
      pageQualityByMi={pageQualityByMi}
      onGotoAnyPage={vi.fn()}
      autoSplitTask={null}
      selPages={[]}
      selCount={0}
      selCross={false}
      onClearSel={vi.fn()}
      onApplySel={vi.fn()}
    />,
  )
}

/** 清单里的页号顺序（行首就是 P23 这种） */
function rowPages(root: HTMLElement): string[] {
  return Array.from(root.querySelectorAll('[data-doc-todo]')).map(
    (li) => li.textContent?.match(/^P(\d+)/)?.[1] ?? '',
  )
}

function checkboxes(root: HTMLElement): HTMLElement[] {
  return Array.from(root.querySelectorAll('[data-doc-todo]')).map(
    (li) => within(li as HTMLElement).getByRole('checkbox') as HTMLElement,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  saveDraftMock.mockResolvedValue(undefined)
  useReader.getState().resetAll()
  useReader.setState({ openId: 7, draft: draftWithoutReviewChecked(), status: 'ready' })
})

describe('ReaderOverlays 给待补录清单接上「已处理」开关', () => {
  it('每条都渲染出开关（调用方忘了传 prop 时这里是 0 个）', () => {
    const { baseElement } = renderOverlays()
    expect(checkboxes(baseElement)).toHaveLength(3)
  })

  it('点一条：键进草稿 reviewChecked，该条降到末尾但仍留在清单里', async () => {
    const { baseElement } = renderOverlays()
    expect(rowPages(baseElement)).toEqual(['23', '144', '42'])

    // 第二行是 P144（缺 1 项）；键的形态由 reviewKey 定义（种类 + 源 + 页号）
    fireEvent.click(checkboxes(baseElement)[1]!)

    expect(useReader.getState().draft?.reviewChecked).toEqual(['doc_missing:0:144'])
    // 订阅到 store 的变化后重排：已处理降到末尾而不隐藏（律师要能反悔）
    await waitFor(() => expect(rowPages(baseElement)).toEqual(['23', '42', '144']))
    expect(baseElement.querySelectorAll('[data-doc-todo]')[2]?.getAttribute('data-reviewed')).toBe('true')
  })

  it('再点一次撤回：键从草稿移除，顺序恢复', async () => {
    const { baseElement } = renderOverlays()
    fireEvent.click(checkboxes(baseElement)[1]!)
    await waitFor(() => expect(rowPages(baseElement)).toEqual(['23', '42', '144']))

    fireEvent.click(checkboxes(baseElement)[2]!)
    await waitFor(() => expect(rowPages(baseElement)).toEqual(['23', '144', '42']))
    expect(useReader.getState().draft?.reviewChecked).toEqual([])
  })

  it('改动走 store 的草稿通道排队落盘（不是只改组件本地 state）', async () => {
    const { baseElement } = renderOverlays()
    fireEvent.click(checkboxes(baseElement)[0]!)

    // 与其它草稿编辑同一条防抖保存（450ms）路径
    await waitFor(() => expect(saveDraftMock).toHaveBeenCalled(), { timeout: 2000 })
    const [id, saved] = saveDraftMock.mock.calls.at(-1)!
    expect(id).toBe(7)
    expect(saved).toMatchObject({ reviewChecked: ['doc_missing:0:23'] })
  })
})
