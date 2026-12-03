// @vitest-environment jsdom
/**
 * 控制台的渲染冒烟：逐站点一遍，确认每一站都能无错渲染。
 *
 * ═══ 为什么用 `?step=` 直达，而不是点站导航 ═══
 * 控制台已经是**步驱动**的甲板（16 步 / 10 站，步进是 `executeStep(stepIdx + 1)`）。
 * 点左侧站名走 `jumpToStation → executeStep(idx, { stayInConsole: true })`，而
 * `executeStep` 对「路由里要拼真实 id」的 `goto` 步会先看 `ctxReady`：没等到后端上下文
 * 就只把目标存进 `pendingStepRef` 并**原样返回**，界面停在原步。jsdom 没有后端，
 * 于是点 ④⑦⑧⑨ 这类站名后正文不动，断言「找不到 法穿 SI Copilot」——那不是页面坏了，
 * 是单测卡在了「等 id」这一步。
 *
 * `initialStepIndex()` 读 `?step=<0-based 步序>`，直达任何一步都不经过 `ctxReady`。
 * 拿它渲染，每一站的真正文都能出来，断言就还在测「这一站长什么样」而不是「导航能不能走」。
 *
 * 站 → 首步步序见 `stations.ts` 的 `DEMO_STEPS`：
 * ① #1 / ② #2 / ③ #3 / ④ #5 / ⑤ #6 / ⑥ #8 / ⑦ #10 / ⑧ #12 / ⑨ #14 / ⑩ #16。
 */

import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { DemoConsolePage } from './DemoConsolePage'

/**
 * 渲染在「某一步」上。
 *
 * `?step=` 是 0-based 步序，这里收 1-based 的「步号」，免得调用方自己减一
 * （步号直接抄 `stations.ts`，与排片表对得上）。
 */
function renderAtStep(stepNo: number) {
  window.history.replaceState({}, '', `?step=${stepNo - 1}`)
  // 开场介绍页（第 1 页）会挡住站内容：这些用例测的是「这一站长什么样」，
  // 直接标记本场已过开场，别让封面参与断言。
  sessionStorage.setItem('fachuan.demo.opening', 'done')
  return render(<DemoConsolePage />)
}

describe('DemoConsolePage：逐站渲染无错', () => {
  it('默认落在 ① 预处理，展示分段结果表与复核清单', () => {
    renderAtStep(1)
    expect(screen.getByText('分段结果')).toBeTruthy()
    expect(screen.getByText('复核清单')).toBeTruthy()
  })

  it('③ 合同与 OA：自动生成委托代理合同 + 派 BOT 去律所 OA 立案', () => {
    renderAtStep(3)
    expect(screen.getAllByText(/委托代理合同/).length).toBeGreaterThan(0)
    expect(screen.getAllByText(/OA 案号回填机器人/).length).toBeGreaterThan(0)
  })

  it('④ AI 起草：法穿 SI Copilot 律师-AI 交互与起诉状预览', () => {
    renderAtStep(5)
    expect(screen.getAllByText(/法穿 SI Copilot/).length).toBeGreaterThan(0)
    expect(screen.getByText(/民 事 起 诉 状/)).toBeTruthy()
  })

  it('⑤ 证据回源：锚点帧渲染出原件与页码，且口径与产品真实能力一致（块级，不是「只到页级」）', () => {
    renderAtStep(6)
    expect(screen.getByText(/原件 · 第 \d+ 页/)).toBeTruthy()
    // 产品已到块级：双击右栏正文 → 回原页 + 框出对应块（SegmentRow.tsx 的双击定位）
    expect(screen.getAllByText(/双击右栏正文的那一行/).length).toBeGreaterThan(0)
    // 旧口径「产品当前只到页级」是低估，不能再出现
    expect(screen.queryByText(/只到页级/)).toBeNull()
  })

  it('⑥ 回传验真：并排对照 + 多答裁决', () => {
    renderAtStep(8)
    expect(screen.getAllByText(/逐件核对|页面对照/).length).toBeGreaterThan(0)
    expect(screen.getByText(/多答裁决/)).toBeTruthy()
  })

  it('⑦ 一张网立案：1:1 真实代码 6 步预览页与执业红线锁止', () => {
    renderAtStep(10)
    expect(screen.getByText(/1:1 映射真实一张网脚本/)).toBeTruthy()
    expect(screen.getByText(/系统不代点提交/)).toBeTruthy()
  })

  it('⑧ 法院送达：微信桌面端文件传输助手 + 转发给客户按钮', () => {
    renderAtStep(12)
    expect(screen.getAllByText('文件传输助手').length).toBeGreaterThan(0)
    expect(screen.getByText(/转发给客户/)).toBeTruthy()
  })

  it('⑨ 极速归档：20 项规范清单 + 自动提交律所 OA 归档', () => {
    renderAtStep(14)
    expect(screen.getByText(/归档清单 \d+\/20/)).toBeTruthy()
    // 文案会随演出状态在「立即提交 / 一键提交 / 重新提交」之间变（见 use-archive-replay），
    // 所以只钉「提交入口在」，不钉某一个措辞
    expect(screen.getByRole('button', { name: /提交/ })).toBeTruthy()
  })

  it('站内步进：点「下一步」在不需要真实 id 的步骤间推进（③ 生成合同 → 回填案号）', () => {
    renderAtStep(3)
    // 步号徽章形如「③ 合同与 OA · #3」——站名 + 当前步号都在这一枚徽章里
    expect(screen.getByText(/③ 合同与 OA · #3/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /下一步/ }))
    expect(screen.getByText(/③ 合同与 OA · #4/)).toBeTruthy()
  })
})
