/**
 * 归档产物地址（纯字符串拼接，node 环境）。
 *
 * 为什么值得单独测：这三个函数是「预览 / 下载」的**唯一** URL 来源，而它们的差别只在
 * 一个 `?preview=1` 与一个 `encodeURIComponent`。写错任一处都不会报错——
 * 表现是「点了下载却在新标签页打开」或「含 `/` 的清单项 404」，都很难从日志看出来。
 * 另外它们返回的是**站点内相对路径**（必须换一次性票据才能打开，见 lib/download-ticket），
 * 这里锁住「不返回绝对 URL」，防止哪天有人顺手拼上 host 让票据失效。
 */
import { describe, expect, it } from 'vitest'

import { archiveFinalPdfUrl, archiveItemUrl, archiveMaterialUrl } from './archive-urls'

describe('archiveItemUrl', () => {
  it('默认是下载地址（不带 preview）', () => {
    expect(archiveItemUrl(77, 'A001')).toBe('/api/v1/contracts/77/archive/download-item/A001')
  })

  it('preview=true 时带 ?preview=1', () => {
    expect(archiveItemUrl(77, 'A001', true)).toBe('/api/v1/contracts/77/archive/download-item/A001?preview=1')
  })

  it('清单项编码里的 / 与空格必须转义（否则路由把它当多一层路径）', () => {
    expect(archiveItemUrl(1, '4/5 委托合同')).toContain('4%2F5%20%E5%A7%94%E6%89%98%E5%90%88%E5%90%8C')
  })

  it('是站点内相对路径，不带 host（否则票据换不进去）', () => {
    for (const url of [archiveItemUrl(1, 'A'), archiveMaterialUrl(1, 2), archiveFinalPdfUrl(1)]) {
      expect(url.startsWith('/api/v1/')).toBe(true)
      expect(url).not.toMatch(/^https?:/)
    }
  })
})

describe('archiveMaterialUrl', () => {
  it('按材料 id 拼预览地址', () => {
    expect(archiveMaterialUrl(77, 12)).toBe('/api/v1/contracts/77/archive/materials/12/preview')
  })
})

describe('archiveFinalPdfUrl', () => {
  it('默认是附件下载', () => {
    expect(archiveFinalPdfUrl(77)).toBe('/api/v1/contracts/77/archive/final-pdf')
  })

  it('preview=true 走 inline（新标签里直接看整卷）', () => {
    expect(archiveFinalPdfUrl(77, true)).toBe('/api/v1/contracts/77/archive/final-pdf?preview=1')
  })
})
