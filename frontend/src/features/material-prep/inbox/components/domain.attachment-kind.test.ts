/**
 * `inbox/domain.ts` 的附件判型兜底（node 环境）。
 *
 * 为什么单独一份：`inbox/domain.test.ts` 已覆盖主流口径（大写后缀、常见 image/*、
 * Office 归 other），剩下没钉的是**名字字段缺失时的降级**——而这条恰恰是线上真会遇到的
 * 形状：后端把 `filename` 归一成「一定有值」是较晚才做的事，早期入库的附件
 * `filename` 是空串、真名只在 `original_filename` 里。判型只看 `filename` 时，
 * 这些附件会一律落进 `other`：缩略图有、点开却说「该类型不支持在线预览」。
 *
 * 文件放在 `components/` 下而不是 `inbox/`：本次补测只允许在 `inbox/components/`
 * 与 `doc-verify/` 下新增测试文件（其他目录由并行任务负责），所以用 `../domain` 引入。
 */
import { describe, expect, it } from 'vitest'

import { attachmentKind } from '../domain'
import type { InboxAttachment } from '../types'

function att(over: Partial<InboxAttachment> = {}): InboxAttachment {
  return {
    filename: 'a.pdf',
    original_filename: 'a.pdf',
    custom_filename: null,
    size: 100,
    content_type: 'application/pdf',
    part_index: 0,
    page_count: 5,
    expanded_from: null,
    ...over,
  }
}

describe('attachmentKind：名字字段缺失时的降级', () => {
  it('filename 为空时用 original_filename 判 PDF（老数据只有原始名）', () => {
    expect(attachmentKind(att({ filename: '', original_filename: '受理通知书.PDF', content_type: '' }))).toBe('pdf')
  })

  it('filename 为空时用 original_filename 判位图（否则缩略图有、点开却说不能预览）', () => {
    expect(attachmentKind(att({ filename: '', original_filename: '现场.JPEG', content_type: '' }))).toBe('image')
    expect(attachmentKind(att({ filename: '', original_filename: '截图.webp', content_type: '' }))).toBe('image')
  })

  it('两个名字都没有、也没有 content_type 时落 other：宁可只能下载，也不要拿空类型去喂 pdf.js', () => {
    expect(attachmentKind(att({ filename: '', original_filename: null, content_type: '' }))).toBe('other')
  })
})

describe('attachmentKind：content_type 带参数', () => {
  it('`application/pdf; charset=binary` 仍判 pdf（真实响应头常带参数）', () => {
    expect(attachmentKind(att({ filename: '', original_filename: null, content_type: 'application/pdf; charset=binary' }))).toBe(
      'pdf',
    )
  })

  it('大小写混写同样认（`IMAGE/PNG`）', () => {
    expect(attachmentKind(att({ filename: '', original_filename: null, content_type: 'IMAGE/PNG' }))).toBe('image')
  })
})
