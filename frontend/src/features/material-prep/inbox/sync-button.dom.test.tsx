// @vitest-environment jsdom
/**
 * 收件箱同步按钮测试。
 *
 * 锁定本次新增的语义：**同步按钮作用于当前选中的来源档位**。
 * 三条最容易退化的路径：
 * 1. 档位 → 可访问名随档位变化（按钮只显图标，作用域靠 aria-label / title 表达，
 *    消除「点同步到底同步什么」的歧义）；
 * 2. 档位 → 实际调用的接口/来源集合正确（一张网只同步 court_inbox）；
 * 3. 短信档位置灰且不发请求（它没有「拉新」语义）。
 *
 * 注：材料包档位已移除——材料包升为一级导航（见 ../stages.ts），不再作为
 * 收件箱的一个来源档位出现，因此这里不再测它。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({
  listInbox: vi.fn(),
  listSources: vi.fn(),
  syncAllSources: vi.fn(),
  syncSource: vi.fn(),
}))

vi.mock('./api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./api')>()
  return {
    ...actual,
    listInbox: apiMock.listInbox,
    listSources: apiMock.listSources,
    syncAllSources: apiMock.syncAllSources,
    syncSource: apiMock.syncSource,
  }
})

import { INBOX_SYNC_SPEC } from './constants'
import { SyncButton } from './components/SyncButton'
import { useSyncSources } from './hooks/use-sync-sources'
import type { InboxSourceFilter } from './types'

function wrap(ui: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return <QueryClientProvider client={qc}>{ui}</QueryClientProvider>
}

/** 用一个最小的宿主组件把 hook 接到真实按钮上 */
function Harness({ source }: { source: InboxSourceFilter }) {
  const sync = useSyncSources(source)
  return <SyncButton source={source} sync={sync} />
}

const SOURCES = [
  { id: 1, source_type: 'imap', last_sync_at: '2026-11-04T10:00:00+08:00', last_sync_status: 'success' },
  { id: 2, source_type: 'court_inbox', last_sync_at: '2026-11-04T10:00:00+08:00', last_sync_status: 'success' },
  { id: 3, source_type: 'court_inbox', last_sync_at: '2026-11-04T10:00:00+08:00', last_sync_status: 'success' },
  { id: 4, source_type: 'court_schedule', last_sync_at: '2026-11-04T10:00:00+08:00', last_sync_status: 'success' },
  { id: 5, source_type: 'court_message', last_sync_at: '2026-11-04T10:00:00+08:00', last_sync_status: 'success' },
]

beforeEach(() => {
  vi.clearAllMocks()
  apiMock.listSources.mockResolvedValue(SOURCES)
  apiMock.listInbox.mockResolvedValue([])
  apiMock.syncAllSources.mockResolvedValue({ success: true, message: 'ok' })
  apiMock.syncSource.mockResolvedValue({ success: true, message: 'ok' })
})

describe('同步按钮可访问名跟随档位', () => {
  it.each([
    ['all', '同步全部'],
    ['court_inbox', '同步一张网'],
    ['court_message', '同步一张网通知'],
    ['imap', '同步邮箱'],
  ] as const)('%s 档位的可访问名是「%s」', (source, expected) => {
    render(wrap(<Harness source={source} />))
    expect(screen.getByRole('button', { name: new RegExp(expected) })).toBeTruthy()
  })

  // 法院短信没有 MessageSource：它是短信转发 / admin 录入进 CourtSMS 表的，
  // 不存在「拉取」动作，所以这个档位不该有同步按钮。
  it('法院短信档位置灰且提示「短信无需同步」', () => {
    render(wrap(<Harness source="court_sms" />))
    const btn = screen.getByRole('button', { name: /短信无需同步/ })
    expect((btn as HTMLButtonElement).disabled).toBe(true)
  })
})

describe('同步按钮的调用目标', () => {
  it('一张网档位只同步 court_inbox 来源', async () => {
    render(wrap(<Harness source="court_inbox" />))
    fireEvent.click(screen.getByRole('button', { name: /同步一张网/ }))

    await waitFor(() => {
      expect(apiMock.syncSource).toHaveBeenCalledTimes(2)
    })
    const ids = apiMock.syncSource.mock.calls.map((c) => c[0]).sort()
    expect(ids).toEqual([2, 3])
    // 不应调用 sync-all（那是「全部」档位的事）
    expect(apiMock.syncAllSources).not.toHaveBeenCalled()
  })

  it('一张网通知档位只同步 court_message 来源', async () => {
    render(wrap(<Harness source="court_message" />))
    fireEvent.click(screen.getByRole('button', { name: /同步一张网通知/ }))

    await waitFor(() => {
      expect(apiMock.syncSource).toHaveBeenCalledTimes(1)
    })
    expect(apiMock.syncSource.mock.calls[0]?.[0]).toBe(5)
  })

  it('邮箱档位只同步 imap 来源', async () => {
    render(wrap(<Harness source="imap" />))
    fireEvent.click(screen.getByRole('button', { name: /同步邮箱/ }))

    await waitFor(() => {
      expect(apiMock.syncSource).toHaveBeenCalledTimes(1)
    })
    expect(apiMock.syncSource.mock.calls[0]?.[0]).toBe(1)
  })

  it('全部档位走 sync-all 一次，不逐个调用', async () => {
    render(wrap(<Harness source="all" />))
    fireEvent.click(screen.getByRole('button', { name: /同步全部/ }))

    await waitFor(() => {
      expect(apiMock.syncAllSources).toHaveBeenCalledTimes(1)
    })
    expect(apiMock.syncSource).not.toHaveBeenCalled()
  })

  it('法院短信档位点击不发任何同步请求', () => {
    render(wrap(<Harness source="court_sms" />))
    fireEvent.click(screen.getByRole('button', { name: /短信无需同步/ }))

    expect(apiMock.syncAllSources).not.toHaveBeenCalled()
    expect(apiMock.syncSource).not.toHaveBeenCalled()
  })
})

/** 与 use-sync-sources 的 POLL_INTERVAL_MS 对齐（该常量不对外导出） */
const POLL_TICK_MS = 2_000

describe('卸载后停止轮询', () => {
  // 回归：轮询链原本没有取消通道，组件卸载后仍每 2 秒发一次 listSources，
  // 最长到 60 秒上限才停。这里让 last_sync_at 一直不变（= 最坏情况：同步迟迟
  // 不完成），推进若干拍后卸载，再推进同样的拍数，请求数必须原地不动。
  beforeEach(() => {
    vi.useFakeTimers()
  })
  afterEach(() => {
    vi.useRealTimers()
  })

  it('组件卸载后不再发 listSources', async () => {
    const { unmount } = render(wrap(<Harness source="imap" />))
    fireEvent.click(screen.getByRole('button', { name: /同步邮箱/ }))

    // 冲微任务：快照 listSources → 基线 listInbox → syncSource → 进入 2s 等待
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })

    // 先确认轮询确实在跑，否则下面「数量不变」可能只是根本没开始
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_TICK_MS)
    })
    expect(apiMock.listSources.mock.calls.length).toBe(2)

    unmount()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_TICK_MS * 10)
    })
    expect(apiMock.listSources.mock.calls.length).toBe(2)
  })
})

describe('档位 → 同步目标映射表', () => {
  it('日历（court_schedule）不出现在任何具体档位的同步目标里', () => {
    for (const spec of Object.values(INBOX_SYNC_SPEC)) {
      if (Array.isArray(spec.target)) {
        expect(spec.target).not.toContain('court_schedule')
      }
    }
  })

  it('全部档位使用 sync-all 通道', () => {
    expect(INBOX_SYNC_SPEC.all.target).toBe('all')
  })

  it('法院短信没有同步目标', () => {
    expect(INBOX_SYNC_SPEC.court_sms.target).toBeNull()
  })

  it('材料包不再是收件箱的一个档位（已升为一级导航）', () => {
    // 若有人把它加回来，同一份材料会在收件箱与「待处理」重复出现
    expect(INBOX_SYNC_SPEC).not.toHaveProperty('manual_upload,client_upload')
  })
})
