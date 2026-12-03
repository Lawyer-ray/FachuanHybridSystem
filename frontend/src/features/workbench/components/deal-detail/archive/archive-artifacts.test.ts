/**
 * `readArchiveProducts`：把 `/archive/products` 的读盘结果读成界面形状。
 *
 * 这些断言钉的是三条「不报错但说错话」的约定（都是真机踩过或注释里写明的）：
 * ① `has_folder=false` 时后端**可能仍然回了本该在哪的路径**（绑定文件夹下没有「归档文件夹」
 *    子目录、或云端列目录失败）。直接用它，界面就会显示一个不存在的目录，
 *    而 `finalPdfPath` 还会被拿去 OA 上传 → 404；
 * ② 目录尾斜杠不 normalize 就拼出 `…/归档文件夹//5-Final….pdf`，路径仍然「看起来对」；
 * ③ 读盘读不出「谁没并进卷宗」，`warnings` 必须是空数组——不能凭空造一条残卷警告，
 *    也不能漏成 undefined（界面会 `.length` 崩）。
 */
import { describe, expect, it } from 'vitest'

import type { ArchiveProducts } from '../../../api'

import { readArchiveProducts } from './archive-artifacts'

/** 盘上有一份 19 页整卷的真实形态（＝演示库 project 8） */
function products(over: Partial<ArchiveProducts> = {}): ArchiveProducts {
  return {
    has_folder: true,
    archive_dir: '/media/demo/归档文件夹',
    is_cloud: false,
    files: [
      { name: '1-案卷封面（甲）_20261203.docx', size_bytes: 14414, is_final_pdf: false, modified_at: null },
      {
        name: '5-Final案卷材料（甲）_20261203.pdf',
        size_bytes: 1035844,
        is_final_pdf: true,
        modified_at: '2026-12-03T12:50:00+08:00',
      },
    ],
    final_pdf_name: '5-Final案卷材料（甲）_20261203.pdf',
    final_pdf_page_count: 19,
    final_pdf_size_bytes: 1035844,
    final_pdf_modified_at: '2026-12-03T12:50:00+08:00',
    ...over,
  }
}

describe('readArchiveProducts：有产物时', () => {
  it('拼出 OA 提交用的绝对路径，其余字段照抄后端', () => {
    const a = readArchiveProducts(products())
    expect(a.archiveDir).toBe('/media/demo/归档文件夹')
    expect(a.finalPdfPath).toBe('/media/demo/归档文件夹/5-Final案卷材料（甲）_20261203.pdf')
    expect(a.finalPdfName).toBe('5-Final案卷材料（甲）_20261203.pdf')
    expect(a.finalPdfPageCount).toBe(19)
    expect(a.finalPdfSizeBytes).toBe(1035844)
    expect(a.generatedAt).toBe('2026-12-03T12:50:00+08:00')
    expect(a.docCount).toBe(2)
  })

  it('目录带尾斜杠时先剥掉，不拼出双斜杠路径', () => {
    const a = readArchiveProducts(products({ archive_dir: '/media/demo/归档文件夹///' }))
    expect(a.archiveDir).toBe('/media/demo/归档文件夹')
    expect(a.finalPdfPath).toBe('/media/demo/归档文件夹/5-Final案卷材料（甲）_20261203.pdf')
  })

  it('云端不数页数：页数/大小/时间为 null 时保持 null（不写成 0 页）', () => {
    const a = readArchiveProducts(
      products({
        is_cloud: true,
        archive_dir: 'cloud://bucket/归档文件夹',
        final_pdf_page_count: null,
        final_pdf_size_bytes: null,
        final_pdf_modified_at: null,
      }),
    )
    expect(a.finalPdfPageCount).toBeNull()
    expect(a.finalPdfSizeBytes).toBeNull()
    expect(a.generatedAt).toBeNull()
  })
})

describe('readArchiveProducts：没有产物时不许假装有', () => {
  it('has_folder=false 但后端仍回了目录 → 目录与路径一律当空（不显示不存在的目录、不拿去上传）', () => {
    const a = readArchiveProducts(
      products({ has_folder: false, final_pdf_name: '5-Final案卷材料（甲）_20261203.pdf' }),
    )
    expect(a.archiveDir).toBe('')
    expect(a.finalPdfPath).toBeNull()
    // 文件名本身仍原样带出来（界面可以照实说「盘上找不到这份」）
    expect(a.finalPdfName).toBe('5-Final案卷材料（甲）_20261203.pdf')
  })

  it('has_folder=true 但目录读不出来（null）→ 目录空串、路径 null，不会拼出「/文件名」', () => {
    const a = readArchiveProducts(products({ archive_dir: null as unknown as string }))
    expect(a.archiveDir).toBe('')
    expect(a.finalPdfPath).toBeNull()
  })

  it('还没有整卷（final_pdf_name 为 null）时不给路径：那种情况不该出现「提交到 OA」', () => {
    const a = readArchiveProducts(products({ final_pdf_name: null, final_pdf_page_count: null }))
    expect(a.finalPdfName).toBeNull()
    expect(a.finalPdfPath).toBeNull()
  })

  it('files 缺失时份数算 0（不是 undefined，界面会拿去 toFixed/比较）', () => {
    const a = readArchiveProducts(products({ files: undefined as unknown as ArchiveProducts['files'] }))
    expect(a.docCount).toBe(0)
  })

  it('读盘永远给不出残卷警告：warnings 必须是空数组', () => {
    expect(readArchiveProducts(products()).warnings).toEqual([])
    expect(readArchiveProducts(products({ has_folder: false })).warnings).toEqual([])
  })
})
