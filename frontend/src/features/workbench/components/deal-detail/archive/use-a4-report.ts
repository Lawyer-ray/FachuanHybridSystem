import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'

import { getArchiveA4Report, type ArchiveA4Miss } from '../../../api'

/**
 * 「A4 体检」的 query key。
 *
 * 单独一条（不塞进清单回包）：体检要打开每份 PDF 数页面尺寸（实测 14 份 ≈ 33ms），
 * 比清单贵、但比清单变得慢——上传/同步/生成之后才需要重算，所以 staleTime 给到 60s。
 */
export const archiveA4Key = (contractId: number) => ['workbench', 'archive-a4', contractId] as const

/**
 * 归档材料的 A4 体检：哪几份材料不是 A4（只读）。
 *
 * ## 为什么它值一条独立 query
 *
 * 自动转 A4 发生在合并卷宗时，那时只知道「转了几页」；而律师要在**生成之前**就看见
 * 「是哪几份」——上传完一份 Letter 扫描件、或同步进来一份按 Letter 排版的 Word，
 * 清单行上当场就该有小签。这条 query 就是那个小签的数据源。
 *
 * 代价：打开每份 PDF 数页面尺寸 + 解析 docx 的 `sectPr/pgSz`（不调 LibreOffice）。
 * 14 份材料实测 33ms，60s 内不重算；写动作后由 `useArchiveActions.refresh()` 失效。
 */
export function useArchiveA4Report(contractId: number): {
  report: Awaited<ReturnType<typeof getArchiveA4Report>> | null
  pending: boolean
  /** 按材料 id 查「这份不是 A4」：清单行用它挂小签 */
  byMaterialId: Map<number, ArchiveA4Miss>
} {
  const query = useQuery({
    queryKey: archiveA4Key(contractId),
    queryFn: () => getArchiveA4Report(contractId),
    staleTime: 60_000,
  })

  const byMaterialId = useMemo(() => {
    const map = new Map<number, ArchiveA4Miss>()
    for (const miss of query.data?.non_a4 ?? []) map.set(miss.material_id, miss)
    return map
  }, [query.data])

  return { report: query.data ?? null, pending: query.isPending, byMaterialId }
}
