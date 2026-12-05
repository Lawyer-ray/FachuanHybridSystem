// @vitest-environment jsdom
/**
 * 财产线索的列表行（`PropertyClueRow`）—— 纯展示，取数/上传/删除都在 Panel 里。
 *
 * 钉四件事，每件都有具体的坏结果：
 * 1. **附件只有 `media_url` 能点开**：`file_path` 是库内相对路径，拿它拼 URL 一律 404。
 * 2. **长内容默认折叠，可展开**：「展开/收起」不见了，律师就只能看前 3 行。
 * 3. **上传中整行禁用**（`上传中…` 文案），否则连点会重复上传同一份附件。
 * 4. **选完文件立刻清空 input**：不清空的话「同一个文件再传一次」不触发 change，
 *    表现为「点了没反应」。
 */

import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import type { PropertyClue } from '../../types'
import { PropertyClueRow } from './PropertyClueRow'

const LONG = '很长的线索内容'.repeat(30) // > 120 字，会折叠

function clue(over: Partial<PropertyClue> = {}): PropertyClue {
  return {
    id: 11,
    clue_type: 'bank',
    clue_type_label: '银行账户',
    content: '开户行：某银行某支行',
    updated_at: '2026-12-04T10:00:00Z',
    attachments: [],
    ...over,
  } as PropertyClue
}

function setup(over: Partial<PropertyClue> = {}, extra: { uploading?: boolean } = {}) {
  const handlers = {
    onEdit: vi.fn(),
    onDelete: vi.fn(),
    onUpload: vi.fn(),
    onDeleteAttachment: vi.fn(),
  }
  render(<PropertyClueRow clue={clue(over)} uploading={extra.uploading ?? false} {...handlers} />)
  return handlers
}

describe('基本呈现', () => {
  it('类型徽章用中文名，正文原样，附件数与更新时间都在', () => {
    setup()
    expect(screen.getByText('银行账户')).toBeTruthy()
    expect(screen.getByText('开户行：某银行某支行')).toBeTruthy()
    expect(screen.getByText('0 个附件')).toBeTruthy()
    expect(screen.getByText(/更新于/)).toBeTruthy()
  })

  it('正文为空时写「未填写内容」，不是留一片空白', () => {
    setup({ content: '   ' })
    expect(screen.getByText('未填写内容')).toBeTruthy()
  })

  it('未知类型原样显示类型码（后端先加了类型也不会变成空白）', () => {
    setup({ clue_type: 'crypto', clue_type_label: undefined } as never)
    expect(screen.getByText('crypto')).toBeTruthy()
  })
})

describe('长内容折叠', () => {
  it('超过 120 字才有「展开」，点了变「收起」', () => {
    setup({ content: LONG })
    const toggle = screen.getByRole('button', { name: '展开' })
    fireEvent.click(toggle)
    expect(screen.getByRole('button', { name: '收起' })).toBeTruthy()
  })

  it('短内容不给折叠开关（没有可折的东西就别放按钮）', () => {
    setup({ content: '短内容' })
    expect(screen.queryByRole('button', { name: '展开' })).toBeNull()
  })

  it('换行超过 3 行同样折叠', () => {
    setup({ content: '一\n二\n三\n四' })
    expect(screen.getByRole('button', { name: '展开' })).toBeTruthy()
  })
})

describe('附件', () => {
  it('有 media_url → 可点开的链接；没有 → 纯文本（库内相对路径拼 URL 会 404）', () => {
    setup({
      attachments: [
        { id: 1, file_name: '流水.pdf', media_url: '/media/a.pdf', file_path: 'x/a.pdf' },
        { id: 2, file_name: '内部.xlsx', media_url: null, file_path: 'x/b.xlsx' },
      ] as never,
    })

    const link = screen.getByRole('link', { name: '流水.pdf' })
    expect(link.getAttribute('href')).toBe('/media/a.pdf')
    expect(screen.getByText('内部.xlsx').tagName).not.toBe('A')
    expect(screen.getByText('2 个附件')).toBeTruthy()
  })

  it('点附件上的「删除」把整条附件回给上层', () => {
    const h = setup({
      attachments: [{ id: 3, file_name: '流水.pdf', media_url: '/media/a.pdf' }] as never,
    })
    // 附件行上有一个「删除」，行尾还有一个「删除整条线索」——这里要的是前者
    const attachmentList = screen.getByRole('list')
    fireEvent.click(within(attachmentList).getByRole('button', { name: '删除' }))
    expect(h.onDeleteAttachment).toHaveBeenCalledWith(
      expect.objectContaining({ id: 3, file_name: '流水.pdf' }),
    )
  })
})

describe('行内动作与上传', () => {
  it('编辑 / 删除分别回调（删除是危险色，但同名的两个按钮要分得开）', () => {
    const h = setup()
    fireEvent.click(screen.getByRole('button', { name: '编辑' }))
    expect(h.onEdit).toHaveBeenCalled()
    // 没有附件时只有行尾那一个「删除」
    fireEvent.click(screen.getByRole('button', { name: '删除' }))
    expect(h.onDelete).toHaveBeenCalled()
  })

  it('选文件后回调 onUpload，并把 input 清空（否则同一个文件再传一次不触发）', () => {
    const h = setup()
    const input = screen.getByLabelText('选择财产线索附件') as HTMLInputElement
    const file = new File(['x'], '流水.pdf', { type: 'application/pdf' })

    fireEvent.change(input, { target: { files: [file] } })

    expect(h.onUpload).toHaveBeenCalledWith(file)
    expect(input.value).toBe('')
  })

  it('上传中：动作文案变「上传中…」且全部禁用（连点会重复上传）', () => {
    setup({}, { uploading: true })
    expect(screen.getByRole('button', { name: '上传中…' })).toBeTruthy()
    for (const name of ['编辑', '上传中…', '删除']) {
      expect((screen.getByRole('button', { name }) as HTMLButtonElement).disabled).toBe(true)
    }
    expect((screen.getByLabelText('选择财产线索附件') as HTMLInputElement).disabled).toBe(true)
  })
})
