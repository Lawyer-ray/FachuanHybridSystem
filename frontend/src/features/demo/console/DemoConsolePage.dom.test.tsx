// @vitest-environment jsdom
/**
 * 控制台的渲染冒烟：八站逐站点一遍，确认没有哪一站会把整页炸掉。
 *
 * ## 为什么值得有这条测试
 *
 * 控制台是「演示当天现场打开」的页面：真机演示时崩一站，后面全演不了。而它同时
 * 挂了 4 个展示帧、3 个外部系统 mock 和一张素材包——任何一处 props 契约漂了
 * （例如 pack 字段改名、mock 的 props 变了）都会在**进站那一刻**才炸。
 * 这条用例把「进每一站」这个动作固化下来，改素材包或改帧之后跑一次就知道。
 *
 * ## 断言的口径
 *
 * 只断言「这一站的辨识性文字出现了」，不断言布局与样式——样式由设计令牌保证，
 * 测试盯的是「有没有渲染出来、有没有抛错」。
 */

import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { DemoConsolePage } from './DemoConsolePage'

/** 站导航按钮的可访问名就是站标签（如「① 读纸」） */
function goTo(label: string) {
  fireEvent.click(screen.getByRole('button', { name: new RegExp(label) }))
}

describe('DemoConsolePage：八站都能渲染', () => {
  it('默认落在 ① 读纸，展示分段结果表与复核清单', () => {
    render(<DemoConsolePage />)
    expect(screen.getByText('分段结果')).toBeTruthy()
    expect(screen.getByText('复核清单')).toBeTruthy()
  })

  it('② 写纸：建案要素 + 派 BOT 去 OA 立案', () => {
    render(<DemoConsolePage />)
    goTo('② 写纸')
    expect(screen.getByText(/建案要素/)).toBeTruthy()
    expect(screen.getByRole('button', { name: '派 BOT 去 OA 立案' })).toBeTruthy()
  })

  it('②b 后台：所函 / 到账 / 开票三张卡', () => {
    render(<DemoConsolePage />)
    goTo('②b 后台')
    expect(screen.getByText('所函 · 送 OA 用印')).toBeTruthy()
    expect(screen.getByText('到账扫描 · 邮箱')).toBeTruthy()
    expect(screen.getByText('申请开票 · OA')).toBeTruthy()
  })

  it('③ 回源：行级锚点帧渲染出原件与页码', () => {
    render(<DemoConsolePage />)
    goTo('③ 回源')
    expect(screen.getByText(/原件 · 第 \d+ 页/)).toBeTruthy()
    // 产品现状必须写在页面上，防止把「演示展示层」说成系统已有能力
    expect(screen.getByText(/行级锚点是本次演示/)).toBeTruthy()
  })

  it('④ 验纸：并排对照 + 多答裁决', () => {
    render(<DemoConsolePage />)
    goTo('④ 验纸')
    expect(screen.getAllByText(/逐件核对|页面对照/).length).toBeGreaterThan(0)
    expect(screen.getByText(/多答裁决/)).toBeTruthy()
  })

  it('⑤ 递纸：一张网预览页 mock 与「未连接」声明', () => {
    render(<DemoConsolePage />)
    goTo('⑤ 递纸')
    expect(screen.getByText(/未连接一张网/)).toBeTruthy()
  })

  it('⑥ 送达：微信 mock 与双入口说明', () => {
    render(<DemoConsolePage />)
    goTo('⑥ 送达')
    expect(screen.getAllByText('文件传输助手').length).toBeGreaterThan(0)
    expect(screen.getByText('两个入口，一条流水线')).toBeTruthy()
  })

  it('⑦ 归档：产物与 20 项清单', () => {
    render(<DemoConsolePage />)
    goTo('⑦ 归档')
    expect(screen.getByText(/归档清单 \d+\/20/)).toBeTruthy()
    expect(screen.getByText('归档产物')).toBeTruthy()
  })

  it('两个时间跳板只有一句话，不渲染业务内容', () => {
    render(<DemoConsolePage />)
    goTo('⏭ 受理')
    expect(screen.getAllByText(/第 3 天 · 法院受理并短信送达/).length).toBeGreaterThan(0)
  })
})
