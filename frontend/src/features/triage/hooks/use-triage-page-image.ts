import { useEffect, useState } from 'react'

import { fetchTriagePageBlob } from '../api'

interface PageImageState {
  url: string | null
  loading: boolean
  error: boolean
}

/** 按需拉取带鉴权的 PDF 页面渲染图（JPEG blob → ObjectURL，卸载时自动释放）。 */
export function useTriagePageImage(
  messageId: number | null,
  partIndex: number,
  page: number,
  width: number,
  enabled = true,
): PageImageState {
  const [state, setState] = useState<PageImageState>({ url: null, loading: false, error: false })

  useEffect(() => {
    if (!enabled || messageId == null || page < 1) {
      setState({ url: null, loading: false, error: false })
      return
    }
    let cancelled = false
    let objectUrl: string | null = null
    setState({ url: null, loading: true, error: false })

    void fetchTriagePageBlob(messageId, partIndex, page, width)
      .then((blob) => {
        if (cancelled) return
        objectUrl = URL.createObjectURL(blob)
        setState({ url: objectUrl, loading: false, error: false })
      })
      .catch(() => {
        if (cancelled) return
        setState({ url: null, loading: false, error: true })
      })

    return () => {
      cancelled = true
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [enabled, messageId, partIndex, page, width])

  return state
}
