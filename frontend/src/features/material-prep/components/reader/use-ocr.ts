import { useCallback } from 'react'
import { toast } from 'sonner'
import { canvasToBlob, imageRegionBlob, loadPdfDocument, renderPdfPageRegion } from '@/lib/pdf'
import { getPageRot } from '../../draft/page-rotation'
import { fetchAttachmentBytes, ocrImage } from '../../api'
import { matLabel, setInfoSource, setInfoValue } from '../../draft'
import { useReader } from '../../store'
import type { PageRect } from './ui'

/** 标来源 ⇒ 框选 ⇒ RapidOCR 的完整流程：点页记来源、拖框取字、确认填入 */

/** 取字请求代次：换包/关包或再次框选后，旧请求的迟到响应不得再写 store */
let ocrRunSeq = 0

/**
 * 框选取字主流程（模块级函数）。
 *
 * 契约：只经 useReader.getState() 在调用时读所需状态，**不得读取任何
 * 响应式值**（props / hook 内的 state）——调用方 onOcrBox 用 useCallback([])
 * 固化引用以命中 PageCell 的 memo，若此处捕获渲染期快照，会永远拿到首帧值。
 * 收敛到模块级后该约束天然成立（无闭包可捕获），也是它被提出组件外的理由。
 */
async function runOcr(mi: number, p: number, rect: PageRect) {
  const s = useReader.getState()
  const seq = ++ocrRunSeq
  // 「取字态」不等于「有材料包」：openId 为 null 时附件 id 会以 undefined 发出去，
  // 错误又被下面的 catch 收成一句「OCR 识别失败」。没打开包就直接不发请求。
  if (!s.openId) {
    s.setOcrPending(null)
    return
  }
  const openId = s.openId
  const stale = () => seq !== ocrRunSeq || useReader.getState().openId !== openId
  const d = s.draft
  if (!d) return
  const m = d.mats[mi]
  if (!m) {
    s.setOcrPending(null)
    return
  }
  s.setOcrPending({ mi, p, rect, text: '', loading: true })
  // 框是**在屏幕上画的**，而屏幕上的页可能已旋转过（`pageRot`）。所以：抓图
  // 必须按同一角度渲染/裁剪，否则「框里圈的是金额、识别出来的是隔壁的日期」。
  const rotation = getPageRot(d.pageRot, { partIndex: m.partIndex, page: p })
  try {
    let text = ''
    if (m.k === 'pdf') {
      const bytes = await fetchAttachmentBytes(s.openId, m.partIndex)
      const doc = await loadPdfDocument(`${s.openId}:${m.partIndex}`, bytes)
      const canvas = await renderPdfPageRegion(doc, p, rect, 1600, rotation)
      const blob = await canvasToBlob(canvas)
      const res = await ocrImage(blob)
      text = res.blocks.map((b) => b.text).filter(Boolean).join('\n')
    } else if (m.k === 'photo') {
      const bytes = await fetchAttachmentBytes(s.openId, m.partIndex)
      const blob = await imageRegionBlob(bytes, rect, rotation)
      const res = await ocrImage(blob)
      text = res.blocks.map((b) => b.text).filter(Boolean).join(' ')
    } else {
      // Word / Excel 是缩略图占位、没有可拖框的渲染页，所以框选取字在这里
      // 天然不适用；但正文已能整体拿到——引导去用「自动识别」而不是让律师
      // 以为这东西完全没支持（以前只说“暂不支持”，没说那条路能走）。
      toast('Word / Excel 无法拖框取字；用「自动识别」可一次转出全文与表格')
      s.setOcrPending({ mi, p, rect, text: '', loading: false })
      return
    }
    if (stale()) return
    s.setOcrPending({ mi, p, rect, text, loading: false })
  } catch {
    if (stale()) return
    s.setOcrPending({ mi, p, rect, text: '', loading: false })
    toast.error('OCR 识别失败，可重框或手打')
  }
}

export function useReaderOcr() {
  // 固化回调引用：让 Flow → PageCell 的 memo 命中（内部直读 getState，无外部依赖）
  const pickPage = useCallback((mi: number, p: number) => {
    const s = useReader.getState()
    const pi = s.pickInfo
    if (pi < 0) return
    const label = `${matLabel(s.draft?.mats || [], mi)} 第 ${p} 页`
    s.update((d) => setInfoSource(d, pi, label, { mi, p }))
    s.setPickInfo(-1)
    toast.success(`已记来源：${label}`)
  }, [])

  // 固化回调引用（useCallback([])）：命中 PageCell memo；因此 runOcr 及本回调
  // **不得读取响应式值**——需要的运行时状态一律走 useReader.getState()
  const onOcrBox = useCallback((mi: number, p: number, rect: PageRect) => {
    if (useReader.getState().pickInfo < 0) return
    void runOcr(mi, p, rect)
  }, [])

  const ocrOk = useCallback(() => {
    const s = useReader.getState()
    const pend = s.ocrPending
    if (!pend) return
    const di = s.pickInfo
    s.setOcrPending(null)
    s.setPickInfo(-1)
    if (di < 0) return
    const fieldName = s.draft?.infos[di]?.k || '字段'
    const label = `${matLabel(s.draft?.mats || [], pend.mi)} 第 ${pend.p} 页`
    s.update((d) => {
      let nd = setInfoSource(d, di, label, { mi: pend.mi, p: pend.p, rect: pend.rect })
      if (pend.text.trim()) nd = setInfoValue(nd, di, pend.text.trim())
      return nd
    })
    toast.success(`已填入「${fieldName}」`)
  }, [])

  return { pickPage, onOcrBox, ocrOk }
}
