// @vitest-environment jsdom
/**
 * 收件箱卡片（卡片墙的单元）。jsdom。
 *
 * 卡片与行是**同源同字段的两种排布**，所以这里不重复行版已经锁过的东西
 * （取数、已读、抽屉），只锁卡片特有的五个风险点：
 *
 * 1. **整卡可点，但卡内没有 onClick**：点附件份数胶囊只预览、绝不选中；
 * 2. **可访问名与行版逐字一致**（`打开：{主题}`）——`InboxView` 的 11 个用例
 *    靠这个名字找"第几条消息"，换形态不该改测试；
 * 3. **未读 / 选中用描边而不是整卡铺色**（卡片面积大，满铺色块在墙里太吵）；
 * 4. **卡内不做"展开附件条"**：多份附件也只给份数胶囊，不给展开箭头——
 *    栅格行高由同排最高的卡决定，一张卡展开会把整排拉高；
 * 5. **主题恒占两行高度**（`min-h`），短主题的卡不会比长主题的矮一截；
 * 6. **「N 份附件未转入」只在源消息真有 `convert_skipped` 时出来**（见末尾 describe）。
 */
import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { InboxCardItem } from './InboxCardItem'
import type { InboxRow } from '../types'

function row(over: Partial<InboxRow> = {}): InboxRow {
  return {
    id: 1,
    subject: '应诉通知书',
    sender: '北京市朝阳区人民法院',
    source_type: 'court_inbox',
    source_name: '一张网',
    is_read: false,
    received_at: '2026-11-26T09:12:00+08:00',
    has_attachments: true,
    attachment_count: 1,
    attachments: [{ filename: '裁定书.pdf', size: 1024, content_type: 'application/pdf', part_index: 0 }],
    converted_message_id: null,
    ...over,
  } as unknown as InboxRow
}

/**
 * 时间断言必须钉死 now：`friendlyTime` 对今天/昨天返回「今天 HH:mm」/「昨天 HH:mm」，
 * 月日又按**本地**时区取。不钉的话，跑在 11 月 26/27 号的人看到「今天 …」，
 * UTC-2 及以西的机器看到「11 月 25 日」，用例会莫名其妙红。
 */
function withFixedNow<T>(fn: () => T): T {
  vi.useFakeTimers()
  vi.setSystemTime(new Date('2026-12-01T10:00:00+08:00'))
  try {
    return fn()
  } finally {
    vi.useRealTimers()
  }
}

function renderCard(over: Partial<InboxRow> = {}, props: { active?: boolean } = {}) {
  const onSelect = vi.fn()
  const onPreview = vi.fn()
  const utils = render(
    <InboxCardItem row={row(over)} active={props.active ?? false} onSelect={onSelect} onPreview={onPreview} />,
  )
  return { ...utils, onSelect, onPreview }
}

describe('InboxCardItem：字段与可访问名', () => {
  it('主题 / 来源 / 发件人 / 时间都在卡内', () => {
    withFixedNow(() => renderCard())
    expect(screen.getByText('应诉通知书')).toBeTruthy()
    // 来源徽章与发件人副标题（`rowSubtitle` 会把来源名和发送人拼起来）
    expect(screen.getAllByText(/一张网/).length).toBeGreaterThan(0)
    expect(screen.getByText(/北京市朝阳区人民法院/)).toBeTruthy()
    expect(screen.getByText('11 月 26 日')).toBeTruthy()
  })

  it('主操作的可访问名与行版逐字一致（`打开：{主题}`），换形态不改测试', () => {
    const { onSelect } = renderCard()
    const opener = screen.getByRole('button', { name: '打开：应诉通知书' })
    fireEvent.click(opener)
    expect(onSelect).toHaveBeenCalledTimes(1)
  })

  it('无主题时退化成「(无主题)」，可访问名不空', () => {
    renderCard({ subject: '' })
    expect(screen.getByRole('button', { name: '打开：(无主题)' })).toBeTruthy()
  })

  it('长主题整段进 DOM（靠 CSS 截两行，不靠截字符串）', () => {
    const long = '【研究中心活动直播】深圳场｜三地联动数智法律系列研讨会暨《数字经济法律场景及实务白皮书》发布活动-11月27日'
    renderCard({ subject: long })
    // 卡片的卖点之一是主题能占两行；若有人改成 slice 截断，这里会红
    expect(screen.getByText(long)).toBeTruthy()
  })
})

describe('InboxCardItem：卡内交互与选中互不串台', () => {
  it('点附件胶囊只预览、不选中（拉伸层是兄弟节点，不是祖先）', () => {
    const { onSelect, onPreview } = renderCard()
    fireEvent.click(screen.getByRole('button', { name: /预览附件/ }))
    expect(onPreview).toHaveBeenCalledTimes(1)
    expect(onPreview.mock.calls[0]![1]).toBe(0) // 预览第一份
    expect(onSelect).not.toHaveBeenCalled()
  })

  it('多份附件也只给份数胶囊，不给展开箭头（避免整排卡片被拉高）', () => {
    renderCard({
      attachment_count: 3,
      attachments: [
        { filename: 'a.pdf', size: 1, content_type: 'application/pdf', part_index: 0 },
        { filename: 'b.pdf', size: 1, content_type: 'application/pdf', part_index: 1 },
        { filename: 'c.pdf', size: 1, content_type: 'application/pdf', part_index: 2 },
      ],
    } as Partial<InboxRow>)
    expect(screen.getByRole('button', { name: /预览 3 份附件中的第一份/ })).toBeTruthy()
    // 行版多份时会出现「展开附件列表」；卡片刻意不提供
    expect(screen.queryByRole('button', { name: /展开附件列表|收起附件列表/ })).toBeNull()
  })

  it('老数据（后端说有附件但没带元信息）只给文字提示，不给假入口', () => {
    renderCard({ attachments: [], has_attachments: true, attachment_count: 2 } as Partial<InboxRow>)
    expect(screen.getByText('2 附件')).toBeTruthy()
    expect(screen.queryByRole('button', { name: /预览附件/ })).toBeNull()
  })

  it('未读用描边 + 小圆点，不铺整卡底色', () => {
    const { container } = renderCard({ is_read: false })
    const card = container.firstElementChild as HTMLElement
    expect(card.className).toContain('border-status-blue/35')
    // 圆点是未读的第二重信号（色弱用户靠它区分），删掉这里会红
    expect(within(card).getByTestId('inbox-card-unread-dot')).toBeTruthy()
    // 整卡铺色会在卡片墙里变成一大块色板——用色块类名反向锁住
    expect(card.className).not.toContain('bg-secondary')
  })

  it('已读卡片不带未读描边、也不带圆点', () => {
    const { container } = renderCard({ is_read: true })
    const card = container.firstElementChild as HTMLElement
    expect(card.className).not.toContain('border-status-blue/35')
    expect(within(card).queryByTestId('inbox-card-unread-dot')).toBeNull()
  })

  it('主题恒占两行高度（min-h = 2 × leading-[1.35]），同排卡片不会参差不齐', () => {
    const { container } = renderCard({ subject: '短' })
    const title = container.querySelector('h4') as HTMLElement
    // 两行预留：短主题的卡与长主题的卡实高一致，否则栅格行里会参差
    expect(title.className).toContain('min-h-[2.7em]')
    expect(title.className).toContain('line-clamp-2')
    // 窄容器收成单行（容器查询，不是视口查询——这个 @ 不能少）
    expect(title.className).toContain('@max-[643px]:line-clamp-1')
  })

  it('抽屉打开中的卡片用 blue 描边 + ring，与未读态可区分', () => {
    const { container } = renderCard({ is_read: true }, { active: true })
    const card = container.firstElementChild as HTMLElement
    expect(card.className).toContain('border-status-blue')
    expect(card.className).toContain('ring-1')
    // `border-status-blue` 是 `border-status-blue/35` 的子串：只断言前者的话，
    // 把 active 写成未读那套也会绿。这里反向排除未读的淡描边。
    expect(card.className).not.toContain('border-status-blue/35')
  })
})

describe('InboxCardItem：未转入的附件', () => {
  const skipMark = (code: string) => ({ at: '2026-12-10T09:00:00+08:00', code })

  it('全部转成功（`convert_skipped` 为 null）→ 不显示徽标', () => {
    renderCard({
      attachment_count: 2,
      attachments: [
        { filename: 'a.pdf', size: 1, content_type: 'application/pdf', part_index: 0, convert_skipped: null },
        { filename: 'b.pdf', size: 1, content_type: 'application/pdf', part_index: 1, convert_skipped: null },
      ],
    } as Partial<InboxRow>)
    expect(screen.queryByText(/份附件未转入/)).toBeNull()
  })

  it('2 份被跳过 → 徽标写清份数，悬停给出每条的原因码', () => {
    renderCard({
      attachment_count: 3,
      attachments: [
        { filename: 'a.pdf', size: 1, content_type: 'application/pdf', part_index: 0 },
        {
          filename: 'b.pdf',
          size: 1,
          content_type: 'application/pdf',
          part_index: 1,
          convert_skipped: skipMark('HTTPSConnectionPool'),
        },
        {
          filename: 'c.pdf',
          size: 1,
          content_type: 'application/pdf',
          part_index: 2,
          convert_skipped: skipMark('TimeoutError'),
        },
      ],
    } as Partial<InboxRow>)
    const badge = screen.getByText('2 份附件未转入')
    expect(badge.getAttribute('title')).toBe(
      'b.pdf：取回失败（HTTPSConnectionPool）\nc.pdf：取回失败（TimeoutError）',
    )
    expect(badge.className).toContain('bg-status-yellow-bg')
    expect(badge.className).toContain('text-status-yellow-fg')
  })

  it('老数据没有 `convert_skipped` 这个键 → 不显示徽标、不崩', () => {
    renderCard()
    expect(screen.queryByText(/份附件未转入/)).toBeNull()
    // 卡片的可访问名不受影响
    expect(screen.getByRole('button', { name: '打开：应诉通知书' })).toBeTruthy()
  })
})

describe('InboxCardItem：徽章', () => {
  it('已转：显示「已转」而不是「可转材料包」', () => {
    renderCard({ converted_message_id: 99 } as Partial<InboxRow>)
    expect(screen.getByText('已转')).toBeTruthy()
    expect(screen.queryByText('可转材料包')).toBeNull()
  })

  it('可转但未转：显示「可转材料包」', () => {
    renderCard()
    expect(screen.getByText('可转材料包')).toBeTruthy()
    expect(screen.queryByText('已转')).toBeNull()
  })

  it('卡片本体是 article，卡内没有嵌套的 button 容器（层序：内容 0 / 拉伸 1 / 交互 2）', () => {
    const { container, onSelect } = renderCard()
    const card = container.firstElementChild as HTMLElement
    expect(card.tagName).toBe('ARTICLE')
    // 拉伸层必须是 direct child，且带 z-[1]
    const opener = within(card).getByRole('button', { name: '打开：应诉通知书' })
    expect(opener.className).toContain('absolute inset-0 z-[1]')
    // 卡内交互按钮浮在它上面（锚点容器把层序固定成 2，见组件的注释）
    const capsule = screen.getByRole('button', { name: /预览附件/ })
    const layer = screen.getByTestId('inbox-card-attachments')
    expect(layer.className).toContain('relative z-[2]')
    expect(layer.contains(capsule)).toBe(true)
    // 卡片本体**不能**有容器 onClick：否则点胶囊会连带开抽屉（拉伸层就白费了）。
    // ⚠️ 不能用 `getAttribute('onclick')` 验——React 19 走根容器事件委托，
    // 永远不写 DOM 的 onclick 属性，那条断言恒真。改成真点一下卡片本体：
    // jsdom 会把事件派发到 article 自己，若容器有 onClick 就会调 onSelect。
    fireEvent.click(card)
    expect(onSelect).not.toHaveBeenCalled()
  })
})
