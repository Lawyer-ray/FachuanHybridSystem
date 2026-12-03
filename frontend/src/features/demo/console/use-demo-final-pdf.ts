import { useEffect, useRef, useState } from 'react'

import { fetchFinalArchivePdfUrl } from './demo-api'

/**
 * 第 15 步用的真 Final 案卷 PDF（blob URL）。
 *
 * 为什么单独一个 hook：`DemoConsolePage` 贴着 450 行硬红线，而这块是"预取 → 复用 →
 * 卸载时 revoke"三段自成一体的小逻辑，和 17 步引擎没有耦合。
 */
export function useDemoFinalPdf(subview: string | undefined): {
  finalPdfUrl: string | null
  openFinalPdf: () => Promise<void>
} {
  const [finalPdfUrl, setFinalPdfUrl] = useState<string | null>(null)
  const pdfUrlRef = useRef<string | null>(null)

  // 翻到 final-pdf 那一步才预取（45 页卷宗 1MB，不该在开场就下）
  useEffect(() => {
    if (subview !== 'final-pdf' || pdfUrlRef.current) return
    let alive = true
    void fetchFinalArchivePdfUrl().then((url) => {
      if (!alive || !url) return
      pdfUrlRef.current = url
      setFinalPdfUrl(url)
    })
    return () => {
      alive = false
    }
  }, [subview])

  // 离开页面时把 blob 还回去（同一份 URL 会复用，不重复 revoke）
  useEffect(() => {
    return () => {
      if (pdfUrlRef.current) URL.revokeObjectURL(pdfUrlRef.current)
    }
  }, [])

  const openFinalPdf = async () => {
    const url = pdfUrlRef.current ?? (await fetchFinalArchivePdfUrl())
    if (!url) return
    pdfUrlRef.current = url
    setFinalPdfUrl(url)
    window.open(url, '_blank', 'noopener,noreferrer')
  }

  return { finalPdfUrl, openFinalPdf }
}
