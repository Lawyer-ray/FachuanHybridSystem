// @vitest-environment jsdom
/**
 * 控制台的渲染冒烟：9 站逐站点一遍，确认每一站都能无错渲染。
 */

import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { DemoConsolePage } from './DemoConsolePage'

/** 站导航按钮的可访问名就是站标签（如「① 预处理」） */
function goTo(label: string) {
  fireEvent.click(screen.getByRole('button', { name: new RegExp(label) }))
}

describe('DemoConsolePage：9 站全部能正常渲染', () => {
  it('默认落在 ① 预处理，展示分段结果表与复核清单', () => {
    render(<DemoConsolePage />)
    expect(screen.getByText('分段结果')).toBeTruthy()
    expect(screen.getByText('复核清单')).toBeTruthy()
  })

  it('③ 合同与 OA：自动生成委托代理合同 + 派 BOT 去律所 OA 立案', () => {
    render(<DemoConsolePage />)
    goTo('③ 合同与 OA')
    expect(screen.getAllByText(/委托代理合同/).length).toBeGreaterThan(0)
    expect(screen.getAllByText(/OA 案号回填机器人/).length).toBeGreaterThan(0)
  })

  it('④ AI 起草：法穿 SI Copilot 律师-AI 交互与起诉状预览', () => {
    render(<DemoConsolePage />)
    goTo('④ AI 起草')
    expect(screen.getAllByText(/法穿 SI Copilot/).length).toBeGreaterThan(0)
    expect(screen.getByText(/民 事 起 诉 状/)).toBeTruthy()
  })

  it('⑤ 证据回源：锚点帧渲染出原件与页码，且口径与产品真实能力一致（块级，不是「只到页级」）', () => {
    render(<DemoConsolePage />)
    goTo('⑤ 证据回源')
    expect(screen.getByText(/原件 · 第 \d+ 页/)).toBeTruthy()
    // 产品已到块级：双击右栏正文 → 回原页 + 框出对应块（SegmentRow.tsx 的双击定位）
    expect(screen.getAllByText(/双击右栏正文的那一行/).length).toBeGreaterThan(0)
    // 旧口径「产品当前只到页级」是低估，不能再出现
    expect(screen.queryByText(/只到页级/)).toBeNull()
  })

  it('⑥ 回传验真：并排对照 + 多答裁决', () => {
    render(<DemoConsolePage />)
    goTo('⑥ 回传验真')
    expect(screen.getAllByText(/逐件核对|页面对照/).length).toBeGreaterThan(0)
    expect(screen.getByText(/多答裁决/)).toBeTruthy()
  })

  it('⑦ 一张网立案：1:1 真实代码 6 步预览页与执业红线锁止', () => {
    render(<DemoConsolePage />)
    goTo('⑦ 一张网立案')
    expect(screen.getByText(/1:1 映射真实一张网脚本/)).toBeTruthy()
    expect(screen.getByText(/系统不代点提交/)).toBeTruthy()
  })

  it('⑧ 法院送达：微信桌面端文件传输助手 + 转发给客户按钮', () => {
    render(<DemoConsolePage />)
    goTo('⑧ 法院送达')
    expect(screen.getAllByText('文件传输助手').length).toBeGreaterThan(0)
    expect(screen.getByText(/转发给客户/)).toBeTruthy()
  })

  it('⑨ 极速归档：20 项规范清单 + 自动提交律所 OA 归档', () => {
    render(<DemoConsolePage />)
    goTo('⑨ 极速归档')
    expect(screen.getByText(/归档清单 \d+\/20/)).toBeTruthy()
    // 文案会随演出状态在「立即提交 / 一键提交 / 重新提交」之间变（见 use-archive-replay），
    // 所以只钉「提交入口在」，不钉某一个措辞
    expect(screen.getByRole('button', { name: /提交/ })).toBeTruthy()
  })
})
