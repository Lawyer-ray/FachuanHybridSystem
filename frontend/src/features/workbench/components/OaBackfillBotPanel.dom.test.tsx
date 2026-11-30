// @vitest-environment jsdom
/**
 * OaBackfillBotPanel（项目列表页页头入口 + 弹窗的「OA 案号回填机器人」）单测（jsdom + 真实 timers）。
 *
 * mock 边界：../api/oa-backfill-bot 三个接口，不连网（照抄同目录 NewProjectDialog.dom.test.tsx
 * 的 setup：`vi.hoisted` 建桩 + `vi.mock` 子模块）。
 *
 * 钉住律师看得见的四条判断，四条任一失效都会让它说错话：
 * 1. **没创建** → 只给「创建机器人」引导（不给半张假表单），点一下 PUT 默认值；
 * 2. **已配置** → 上次运行摘要 / 开关状态 / 时间起点回显；
 * 3. **连续失败 ≥ 3** → 红色提示条 + 后端给的停用原因（这是律师唯一能自救的线索）；
 * 4. **正在跑**（active_session）→ 显示进度，且「立即跑一次」禁用（不能并行起两轮）。
 *
 * 另外补两条写路径：开关点击与「保存设置」必须真的 PUT，且**三项一起发**——
 * 后端 PUT 是整份保存（省略的键被默认值覆盖），只发改动项会把时间起点悄悄改成「现在」。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  getOaBackfillBot: vi.fn(),
  saveOaBackfillBot: vi.fn(),
  runOaBackfillBot: vi.fn(),
}))
vi.mock('../api/oa-backfill-bot', () => ({
  getOaBackfillBot: api.getOaBackfillBot,
  saveOaBackfillBot: api.saveOaBackfillBot,
  runOaBackfillBot: api.runOaBackfillBot,
}))

import type { OaBackfillBotState } from '../api/oa-backfill-bot'

import { OaBackfillBotPanel } from './OaBackfillBotPanel'

/** 已创建的一份典型状态；每个用例只覆盖自己关心的那几个键 */
function botState(over: Partial<OaBackfillBotState> = {}): OaBackfillBotState {
  return {
    exists: true,
    is_enabled: true,
    watch_since: '2026-01-01',
    interval_minutes: 1440,
    schedule_name: 'oa_backfill_bot',
    last_run_at: '2026-03-05T09:30:00+08:00',
    last_finished_at: '2026-03-05T09:32:00+08:00',
    last_summary: {
      filled_count: 3,
      matched_count: 4,
      multiple_count: 1,
      not_found_count: 2,
      error_count: 0,
      processed_count: 6,
      total_count: 6,
    },
    consecutive_failures: 0,
    disabled_reason: '',
    active_session: null,
    ...over,
  }
}

const SWITCH_NAME = '启用 OA 案号回填机器人'

function switchButton(): HTMLElement {
  return screen.getByRole('button', { name: SWITCH_NAME })
}

/**
 * 内容现在收在弹窗里（页头只留一个图标按钮，零纵向占用）。
 * 每个用例先点开入口，再断言律师看得见的东西。
 */
async function openPanel(): Promise<void> {
  fireEvent.click(screen.getByRole('button', { name: 'OA 案号回填机器人' }))
  await screen.findByRole('dialog')
}

beforeEach(() => {
  vi.clearAllMocks()
  api.getOaBackfillBot.mockResolvedValue(botState())
  api.saveOaBackfillBot.mockResolvedValue(botState())
  api.runOaBackfillBot.mockResolvedValue({ session_id: 9, status: 'running', message: '已开始扫描' })
})

describe('OaBackfillBotPanel：页头入口', () => {
  it('默认只占一个按钮，不渲染任何设置表单（工具不跟项目抢视线）', async () => {
    render(<OaBackfillBotPanel />)

    await waitFor(() => expect(api.getOaBackfillBot).toHaveBeenCalledTimes(1))
    expect(screen.getByRole('button', { name: 'OA 案号回填机器人' })).toBeTruthy()
    expect(screen.queryByLabelText('时间起点')).toBeNull()
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('连续失败达 3 次：按钮上挂红点（安静不等于看不见）', async () => {
    api.getOaBackfillBot.mockResolvedValue(botState({ is_enabled: false, consecutive_failures: 3 }))
    render(<OaBackfillBotPanel />)

    const trigger = screen.getByRole('button', { name: 'OA 案号回填机器人' })
    await waitFor(() => expect(trigger.querySelector('.bg-destructive')).toBeTruthy())
  })

  it('一切正常：按钮上不挂红点', async () => {
    render(<OaBackfillBotPanel />)

    const trigger = screen.getByRole('button', { name: 'OA 案号回填机器人' })
    await waitFor(() => expect(api.getOaBackfillBot).toHaveBeenCalledTimes(1))
    expect(trigger.querySelector('.bg-destructive')).toBeNull()
  })
})

describe('OaBackfillBotPanel：未创建', () => {
  it('只给「创建机器人」引导；点一下 PUT 默认值后转成正式表单', async () => {
    api.getOaBackfillBot.mockResolvedValue(botState({ exists: false }))
    render(<OaBackfillBotPanel />)
    await openPanel()

    const create = await screen.findByRole('button', { name: '创建机器人' })
    // 没创建时不给假的开关/日期/频率控件：填了也不知道存到哪
    expect(screen.queryByLabelText('时间起点')).toBeNull()
    expect(screen.queryByRole('button', { name: SWITCH_NAME })).toBeNull()

    fireEvent.click(create)
    // 空 patch = 默认值由后端定，前端不猜一份平行默认口径
    await waitFor(() => expect(api.saveOaBackfillBot).toHaveBeenCalledWith({}))
    // 创建成功后立刻换成正式表单（律师不用刷新页面）
    expect(await screen.findByLabelText('时间起点')).toBeTruthy()
  })
})

describe('OaBackfillBotPanel：已配置', () => {
  it('显示标题/说明、开关状态、时间起点与上次运行摘要', async () => {
    render(<OaBackfillBotPanel />)
    await openPanel()

    expect(await screen.findByText('已回填 3 · 待确认 1 · 未找到 2 · 失败 0')).toBeTruthy()
    expect(screen.getByText('OA 案号回填机器人')).toBeTruthy()
    expect(screen.getByText('按你的 OA 账号定时扫一遍，唯一命中就自动回填案号')).toBeTruthy()
    expect(screen.getByText('上次')).toBeTruthy()
    // 开关是原生 button + aria-pressed，读屏能听到当前是否启用
    expect(switchButton().getAttribute('aria-pressed')).toBe('true')
    expect((screen.getByLabelText('时间起点') as HTMLInputElement).value).toBe('2026-01-01')
    expect(screen.getByText('此前的项目不扫')).toBeTruthy()
  })

  it('点开关立即 PUT，并按返回状态回显；三项一起发（PUT 是整份保存）', async () => {
    api.saveOaBackfillBot.mockResolvedValue(botState({ is_enabled: false }))
    render(<OaBackfillBotPanel />)
    await openPanel()

    await waitFor(() => expect(switchButton().getAttribute('aria-pressed')).toBe('true'))
    fireEvent.click(switchButton())

    // 只发 is_enabled 会让后端的默认值把时间起点改成「现在」、频率改回 1440
    await waitFor(() =>
      expect(api.saveOaBackfillBot).toHaveBeenCalledWith({
        watch_since: '2026-01-01',
        interval_minutes: 1440,
        is_enabled: false,
      }),
    )
    await waitFor(() => expect(switchButton().getAttribute('aria-pressed')).toBe('false'))
  })

  it('改频率后「保存设置」生效，同样把三项一起发', async () => {
    render(<OaBackfillBotPanel />)
    await openPanel()

    const freq = (await screen.findByLabelText('扫描频率')) as HTMLSelectElement
    fireEvent.change(freq, { target: { value: '360' } })

    const saveBtn = screen.getByRole('button', { name: '保存设置' })
    expect(saveBtn).toHaveProperty('disabled', false)
    fireEvent.click(saveBtn)

    await waitFor(() =>
      expect(api.saveOaBackfillBot).toHaveBeenCalledWith({
        watch_since: '2026-01-01',
        interval_minutes: 360,
        is_enabled: true,
      }),
    )
  })
})

describe('OaBackfillBotPanel：连续失败', () => {
  it('失败达 3 次：红色提示条挂在 role="alert" 上，并带出后端的停用原因', async () => {
    api.getOaBackfillBot.mockResolvedValue(
      botState({ is_enabled: false, consecutive_failures: 3, disabled_reason: 'OA 登录已失效（401）' }),
    )
    render(<OaBackfillBotPanel />)
    await openPanel()

    const bar = await screen.findByRole('alert')
    expect(bar.textContent).toContain('连续失败已自动停用，请检查 OA 登录状态')
    expect(bar.textContent).toContain('OA 登录已失效（401）')
    // 已停用：开关回显 false，律师能自己重新打开
    expect(switchButton().getAttribute('aria-pressed')).toBe('false')
    expect(switchButton()).toHaveProperty('disabled', false)
  })

  it('失败不到 3 次：不出红条', async () => {
    api.getOaBackfillBot.mockResolvedValue(botState({ consecutive_failures: 2 }))
    render(<OaBackfillBotPanel />)
    await openPanel()

    await screen.findByText('OA 案号回填机器人')
    expect(screen.queryByRole('alert')).toBeNull()
  })
})

describe('OaBackfillBotPanel：运行中', () => {
  it('有 active_session：显示进度，且「立即跑一次」禁用并标 aria-busy', async () => {
    api.getOaBackfillBot.mockResolvedValue(
      botState({
        active_session: {
          session_id: 12,
          status: 'running',
          progress_message: '第 3/10 条：某某银行诉某某金融借款合同纠纷',
          processed_count: 3,
          total_count: 10,
          error_message: '',
          summary: { filled: 2 },
        },
      }),
    )
    render(<OaBackfillBotPanel />)
    await openPanel()

    expect(await screen.findByText('第 3/10 条：某某银行诉某某金融借款合同纠纷')).toBeTruthy()
    expect(screen.getByText('3 / 10')).toBeTruthy()

    const runBtn = screen.getByRole('button', { name: '立即跑一次' })
    // 两轮并行会对同一批合同重复写库：跑着的时候必须点不动
    expect(runBtn).toHaveProperty('disabled', true)
    expect(runBtn.getAttribute('aria-busy')).toBe('true')
  })

  it('空闲（active_session 为 null）：按钮可点，点击调 run 接口', async () => {
    render(<OaBackfillBotPanel />)
    await openPanel()

    const runBtn = await screen.findByRole('button', { name: '立即跑一次' })
    expect(runBtn).toHaveProperty('disabled', false)
    fireEvent.click(runBtn)

    await waitFor(() => expect(api.runOaBackfillBot).toHaveBeenCalledTimes(1))
    // 起跑后把后端那句中文直接展示给律师
    expect(await screen.findByText('已开始扫描')).toBeTruthy()
  })
})
