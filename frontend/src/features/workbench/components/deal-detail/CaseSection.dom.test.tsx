// @vitest-environment jsdom
/**
 * 案件卡正文门禁：文件夹绑定查询只挡「文件夹视图」与「空日志回退」（在途时不先闪
 * 「还没有项目日志」）；日志正文来自 props 的 c.logs，与绑定无关，在途时照常渲染。
 * 占位统一走 LoadingBlock（role="status" + aria-live），不是裸文本块。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({ getCaseFolderBinding: vi.fn() }))
vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  ...api,
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

import type { DealCase } from '../../types'
import { CaseSection } from './CaseSection'

const base: DealCase = {
  id: 1, name: '某银行诉某公司借款合同纠纷', proc: '一审', prev: null, groupKey: '', groupName: '', ref: '',
  numbers: [], st: '', done: false, auth: '', auths: [], cause: '', target: null, preserv: null,
  from: '', partyRows: [], parties: [], logs: [], logReminders: [], contacts: [],
}

function renderCase(logs: DealCase['logs']) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <CaseSection c={{ ...base, logs }} ambiguous={false} highlighted={false} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

// 永挂起的绑定查询：把「在途」这一帧钉住
beforeEach(() => {
  api.getCaseFolderBinding.mockReturnValue(new Promise(() => {}))
})
describe('CaseSection 正文不被无关的绑定查询挡住', () => {
  it('绑定查询在途：已有日志照常渲染', () => {
    renderCase([{ id: 1, when: '2025-04-02 09:00', who: '黄某', text: '收到法院送达的开庭传票', attN: 0, atts: [], rem: '', remToday: false }])
    expect(screen.getByText(/收到法院送达的开庭传票/)).toBeTruthy()
    expect(screen.queryByText('正在读取案件材料…')).toBeNull()
  })
  it('日志为空且绑定在途：占位是能播报的 LoadingBlock，不先闪「还没有项目日志」', () => {
    renderCase([])
    expect(screen.getByRole('status').textContent).toContain('正在读取案件材料…')
    expect(screen.queryByText('还没有项目日志')).toBeNull()
  })
})
