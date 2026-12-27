// @vitest-environment jsdom
/**
 * 日志时间轴的三条真实口径：
 * - 空态就是空态（不画一条光秃秃的脊线）
 * - 正文里的长 URL 切成「查看链接」——法院短信的送达链接动辄 200+ 字符
 * - 附件没有原件时**不做成按钮**（点开只会得到空白页），有原件才可预览
 * - 同内容合并后显示 `×N`，点开看每次的日期（「第一次是什么时候」是律师要的）
 */

import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { CaseLogTimeline } from './CaseLogTimeline'
import type { TimelineEntry } from './detail-domain'

function entry(over: Partial<TimelineEntry> = {}): TimelineEntry {
  return {
    key: 'k1',
    date: '2026-03-04',
    text: '收到法院送达的开庭传票',
    who: '主办律师',
    attN: 0,
    atts: [],
    n: 1,
    dates: ['2026-03-04'],
    ...over,
  }
}

describe('CaseLogTimeline：案件日志时间轴', () => {
  it('没有日志时给空态 + 可操作引导，不画脊线', () => {
    render(<CaseLogTimeline entries={[]} onOpenAttachment={vi.fn()} />)
    expect(screen.getByText('还没有项目日志')).toBeTruthy()
    // 空态不只一句灰字：告诉律师去哪写第一笔（卡头「＋ 记日志」）
    expect(screen.getByText(/点上方「＋ 记日志」/)).toBeTruthy()
  })

  it('正文里的长 URL 切成「查看链接」，纯文本段照常显示', () => {
    render(
      <CaseLogTimeline
        entries={[entry({ text: '送达链接 https://example.test/d?sign=abc 请查收' })]}
        onOpenAttachment={vi.fn()}
      />,
    )
    const link = screen.getByRole('link', { name: /查看链接/ })
    expect(link.getAttribute('href')).toBe('https://example.test/d?sign=abc')
    expect(screen.getByText(/请查收/)).toBeTruthy()
  })

  it('有原件的附件可点预览；没有原件的只作文字且标明未上传', () => {
    const onOpen = vi.fn()
    render(
      <CaseLogTimeline
        entries={[
          entry({
            atts: [
              { id: 1, name: '开庭传票_test.pdf', mediaUrl: '/media/a/开庭传票_test.pdf' },
              { id: 2, name: '证据清单.pdf', mediaUrl: '' },
            ],
          }),
        ]}
        onOpenAttachment={onOpen}
      />,
    )
    // chip 用短名（去掉 _ 后缀与扩展名）
    expect(screen.getByText(/📎 开庭传票/)).toBeTruthy()
    fireEvent.click(screen.getByTitle('预览 开庭传票_test.pdf'))
    expect(onOpen).toHaveBeenCalledWith('/media/a/开庭传票_test.pdf')
    // 没原件的那个不是按钮
    expect(screen.queryByTitle('预览 证据清单.pdf')).toBeNull()
    expect(screen.getByTitle('证据清单.pdf（原件未上传）')).toBeTruthy()
  })

  it('同内容合并：点 ×N 展开每次的日期', () => {
    render(
      <CaseLogTimeline
        entries={[entry({ n: 3, dates: ['2026-01-02', '2026-02-03', '2026-03-04'] })]}
        onOpenAttachment={vi.fn()}
      />,
    )
    const more = screen.getByRole('button', { name: '×3' })
    expect(more.getAttribute('aria-expanded')).toBe('false')
    fireEvent.click(more)
    expect(more.getAttribute('aria-expanded')).toBe('true')
    expect(screen.getByText(/各次：2026-01-02、2026-02-03、2026-03-04/)).toBeTruthy()
  })

  it('没有署名也没合并时不画落款', () => {
    render(<CaseLogTimeline entries={[entry({ who: '' })]} onOpenAttachment={vi.fn()} />)
    expect(screen.queryByText('主办律师')).toBeNull()
  })
})
