/**
 * 归档工作台的「扫描导入」演出：纸质卷宗 12 页 → OCR 认出是哪一类 → 自动归位到清单项。
 *
 * ## 为什么要有这一段
 *
 * 工作台一打开就是 8/15 的静态快照：观众只看到「还差 7 项」，看不到这 7 项是怎么补齐的。
 * 这一站要讲的恰恰是后半句「扫描仪一次进 12 页，机器自己认类别、自己归位」。
 *
 * ## 为什么面板里只有一行计数（2026-12-03 用户两次实指）
 *
 * 原来每次识别都往面板里追加一行「第 N 页 → 识别为：X（0.98）→ 已归位到第 M 项」，
 * 十二行字把面板撑成一截控制台输出，而**真正该被看的是下面的清单**——识别结果本来就该
 * 长在那里面（材料出现、清单项变绿）。接着又指「扫描仪不需要进度条」：n/12 已经写着进度，
 * 再叠一条横条只是把面板再撑高一截。所以现在面板只剩：
 *
 * - 一行「扫描仪 · 12 页 / 已识别 n/12」；
 * - 暂停 / 跳过 / 重播（只在需要时出现）。
 *
 * 一句话：这一段只报**计数**，内容是清单。⚠️ 别再往这里加日志或进度条。
 *
 * ## 识别结果去哪了
 *
 * 每推进一页通过 `onFiled` 交给上层（`ArchiveWorkbenchDialog` → `ArchiveChecklistPanel`），
 * 由清单把「扫描归位」的材料**直接插进对应的清单项**（带一次淡入），完成度跟着涨。
 * 脚本与派生规则在 `scan-replay.ts`（纯数据，没有 React），面板只负责播放位置。
 *
 * ## 边界
 *
 * - **不发请求、不写库**：插入的「扫描归位」行只活在这次工作台会话里（见 `ArchiveItemRow`
 *   的 `scanDocs`）。关掉工作台即消失，刷新也不会留下任何东西。
 * - 「确认归档」的可用性**不跟着演出变**（只认服务端数据）：演出可以演「补齐了」，
 *   但不可逆动作不能靠一段动画解锁。
 * - 暂停 / 跳过只动本面板的播放位置；卸载即清定时器。
 * - 系统要求减少动效时直接铺满终态（逐页推进是装饰）。
 */

import { useEffect, useMemo, useState } from 'react'
import { CheckCircle2, Pause, Play, RotateCcw, ScanLine, SkipForward } from 'lucide-react'

import { pacedMs, useDemoPace } from '@/features/demo'

import { SCAN_PAGES, scanFiledAt, type ScanFiledState } from './scan-replay'

/**
 * 逐页间隔（**正常速度**）：12 页 × 450ms ≈ 5.4s。
 *
 * 现场默认是「慢放」档（×2 → 900ms/页 ≈ 11s）：讲稿这一段要边说边指，
 * 一页 450ms 等于话还没说完就翻过去了。这里只写正常速度，慢放由演示 feature 统一乘。
 */
const SCAN_PAGE_MS = 450

/**
 * jsdom 没有 matchMedia（`undefined`）：裸调用会炸测试，必须走可选链。
 * 减少动效只在挂载时读一次：它是系统级偏好，本次停留期间不会变（与 `PendingRuns` 同口径）。
 */
function prefersReducedMotion(): boolean {
  return typeof window !== 'undefined' && !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
}

/**
 * @param enabled 演示深链才为 true（`?demoSection=archive`）；false 时整个面板不渲染。
 * @param onFiled 每推进一页调用一次，把「哪一项多了哪份扫描件」交给上层去长在清单里。
 *                上层要用 `useCallback` 固定引用（本组件按引用比较，别每次渲染传新的）。
 */
export function DemoScanReplay({
  enabled = false,
  onFiled,
}: {
  enabled?: boolean
  onFiled?: (state: ScanFiledState) => void
}) {
  const [reduced] = useState(prefersReducedMotion)
  const [revealed, setRevealed] = useState(() => (prefersReducedMotion() ? SCAN_PAGES.length : 0))
  const [paused, setPaused] = useState(false)
  // 现场切「慢放/正常/快」时，下一拍立刻换节拍（不重播、不跳页）
  const pace = useDemoPace()
  const stepMs = pacedMs(SCAN_PAGE_MS, pace)

  const total = SCAN_PAGES.length
  const done = revealed >= total

  // 一次只排一页：暂停 = 不再排下一拍，继续 = 重新排，不需要记录剩余时间。
  useEffect(() => {
    if (!enabled || reduced || paused || revealed >= total) return
    const id = window.setTimeout(() => setRevealed((n) => n + 1), stepMs)
    return () => window.clearTimeout(id)
  }, [enabled, reduced, paused, revealed, total, stepMs])

  // 归位结果由页号派生（不另存一份状态），暂停/跳过/重播都不会和计数对不上
  const filed = useMemo(() => scanFiledAt(revealed), [revealed])

  useEffect(() => {
    if (!enabled) return
    onFiled?.(filed)
  }, [enabled, filed, onFiled])

  if (!enabled) return null

  return (
    // 一行到底：无外壳/无底色，靠上面那条发丝线与工具栏分开（它住在清单卡片里）
    <section aria-label="扫描导入" className="border-t border-border-light px-3.5 py-1.5">
      <div className="flex items-center gap-1.5">
        {done ? (
          <CheckCircle2 className="size-3 flex-none text-status-green" aria-hidden />
        ) : paused ? (
          <Pause className="size-3 flex-none text-muted-foreground" aria-hidden />
        ) : (
          <ScanLine className="size-3 flex-none animate-pulse text-muted-foreground" aria-hidden />
        )}
        <span className="min-w-0 flex-1 truncate text-[11px] text-muted-foreground tabular-nums" aria-live="polite">
          扫描仪 · {total} 页 / 已识别 {revealed}/{total}
        </span>
        {!reduced &&
          (done ? (
            <button
              type="button"
              onClick={() => {
                setPaused(false)
                setRevealed(0)
              }}
              className="inline-flex flex-none items-center gap-0.5 rounded-[5px] border border-border px-1.5 py-0.5 text-[10px] hover:bg-secondary"
            >
              <RotateCcw className="size-2.5" aria-hidden />
              重播
            </button>
          ) : (
            <>
              <button
                type="button"
                onClick={() => setPaused((v) => !v)}
                className="inline-flex flex-none items-center gap-0.5 rounded-[5px] border border-border px-1.5 py-0.5 text-[10px] hover:bg-secondary"
              >
                {paused ? <Play className="size-2.5" aria-hidden /> : <Pause className="size-2.5" aria-hidden />}
                {paused ? '继续' : '暂停'}
              </button>
              <button
                type="button"
                onClick={() => setRevealed(total)}
                className="inline-flex flex-none items-center gap-0.5 rounded-[5px] border border-border px-1.5 py-0.5 text-[10px] hover:bg-secondary"
              >
                <SkipForward className="size-2.5" aria-hidden />
                跳过
              </button>
            </>
          ))}
      </div>
    </section>
  )
}
