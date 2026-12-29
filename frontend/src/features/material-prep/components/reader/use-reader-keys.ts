import { useEffect, useRef } from 'react'
import { useReader } from '../../store'

export interface ReaderKeyReplayHooks {
  canReplay: boolean
  replayActive: boolean
  onStartReplay: () => void
  onStopReplay: () => void
}

/**
 * 阅读器全局键位：
 *   - Esc 逐级退出（推演回放 → OCR 待确认 → 选页模式 → 有选页 → 取字态 → 关闭阅读器）
 *   - Option/Alt + Shift + R 隐藏快捷键：自动分段后唤醒多机器人识别回放
 *   - S（无修饰键）合并当前选中页
 *   - R / Shift+R 把选中页顺时针 / 逆时针转 90°（倒着送纸扫出来的页最常用）
 * 输入框内不劫持。直读 store.getState()，不随状态重建 listener。
 */
export function useReaderKeys(replay?: ReaderKeyReplayHooks) {
  const replayRef = useRef(replay)
  useEffect(() => {
    replayRef.current = replay
  }, [replay])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement
      if (t && t.closest && t.closest('input, textarea, select')) return
      const rp = replayRef.current
      if (e.altKey && e.shiftKey && (e.code === 'KeyR' || e.key === 'R' || e.key === 'r')) {
        if (rp && rp.canReplay && !rp.replayActive) {
          e.preventDefault()
          rp.onStartReplay()
        }
        return
      }
      const s = useReader.getState()
      if (e.key === 'Escape') {
        // 已被更上层的弹层（Radix Dialog 的 Esc 关闭）消费：让路，不越级关阅读器
        if (e.defaultPrevented) return
        e.preventDefault()
        if (rp?.replayActive) {
          rp.onStopReplay()
          return
        }
        if (s.ocrPending) {
          s.setOcrPending(null)
          s.setPickInfo(-1)
        } else if (s.selMode) {
          s.clearSel()
          s.toggleSelMode()
        } else if (s.selPages.length) {
          s.clearSel()
        } else if (s.pickInfo >= 0) {
          s.setPickInfo(-1)
        } else {
          s.close()
        }
        return
      }
      // 旋转：只对「已选中的页」生效。没选中就不动——盲转当前页会让律师
      // 不知道该页到底转没转（页流里一屏十几页，转错一页很难找回来）。
      if ((e.key === 'r' || e.key === 'R') && !e.metaKey && !e.ctrlKey && !e.altKey) {
        if (s.selPages.length) {
          e.preventDefault()
          s.rotatePages(s.selPages, e.shiftKey ? -90 : 90)
        }
        return
      }
      if ((e.key === 's' || e.key === 'S') && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey) {
        if (s.selPages.length) {
          e.preventDefault()
          s.applySel()
        }
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])
}
