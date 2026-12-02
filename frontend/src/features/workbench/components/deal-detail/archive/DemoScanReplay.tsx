/**
 * 归档工作台右栏的「扫描导入」演出：纸质卷宗 12 页 → OCR 认出是哪一类 → 自动归位到清单项。
 *
 * ## 为什么要有这一段
 *
 * 工作台一打开就是 11/15 的静态快照：观众只看到「还差 4 项」，看不到这 4 项是怎么补齐的。
 * 这一站要讲的恰恰是后半句「扫描仪一次进 12 页，机器自己认类别、自己归位，人只复核两条」，
 * 所以把逐页识别与两条消歧演一遍，而不是直接把结论摆出来。
 *
 * ## 数字只有一组
 *
 * 页数 / 类别 / 项号都是同一份脚本（见 `SCAN_PAGES`），项号对齐真实诉讼归档清单的**展示序号**
 * （非精简视图）。收尾的「n/n 齐备」直接取清单的 `totalItems`（由调用方传入），不在面板里
 * 另写一个数字——同一屏上两处进度对不上，比不演还糟。
 *
 * ## 边界
 *
 * - **不发请求、不写清单**：这是回放，识别结果是脚本预置的；真数据由上方「归档准入」与
 *   左侧清单负责。演示 URL 之外不渲染（`enabled` 默认 false），正常办案路径零成本。
 * - 暂停 / 跳过只动本面板的播放位置；卸载即清定时器，关掉工作台后不会继续 setState。
 * - 系统要求减少动效时直接铺满终态（逐页推进是装饰，可以省）；这里本来就没有任何数据动作，
 *   所以「不减」的只剩播放控件本身。
 */

import { useEffect, useState } from 'react'
import { CheckCircle2, Pause, Play, RotateCcw, ScanLine, SkipForward, TriangleAlert } from 'lucide-react'

import { pacedMs, useDemoPace } from '@/features/demo'
import { cn } from '@/lib/utils'

/**
 * 逐页间隔（**正常速度**）：12 页 × 450ms ≈ 5.4s。
 *
 * 现场默认是「慢放」档（×2 → 900ms/页 ≈ 11s）：讲稿这一段要边说边指，
 * 一页 450ms 等于话还没说完就翻过去了。这里只写正常速度，慢放由演示 feature 统一乘。
 */
const SCAN_PAGE_MS = 450

type ScanPage =
  | { page: number; kind: 'filed'; doc: string; confidence: number; itemNo: number }
  | { page: number; kind: 'duplicate' }
  | { page: number; kind: 'noText' }

/**
 * 12 页脚本。项号 = 诉讼归档清单的展示序号（非精简视图）：
 * 4 委托合同、风险告知书 / 5 授权委托证明材料 / 6 收费凭证 / 8 起诉书 /
 * 9 阅卷笔录 / 11 调查材料等案件关联材料 / 17 庭审笔录 / 18 判决书、调解书 / 19 监督卡。
 * 第 7 页重复、第 9 页无文本层——这两条消歧就是「人只复核两条」那句话的落点。
 */
const SCAN_PAGES: readonly ScanPage[] = [
  { page: 1, kind: 'filed', doc: '委托代理合同', confidence: 0.98, itemNo: 4 },
  { page: 2, kind: 'filed', doc: '授权委托书', confidence: 0.96, itemNo: 5 },
  { page: 3, kind: 'filed', doc: '风险告知书', confidence: 0.94, itemNo: 4 },
  { page: 4, kind: 'filed', doc: '民事起诉状', confidence: 0.97, itemNo: 8 },
  { page: 5, kind: 'filed', doc: '证据目录', confidence: 0.91, itemNo: 11 },
  { page: 6, kind: 'filed', doc: '律师费电子发票', confidence: 0.93, itemNo: 6 },
  { page: 7, kind: 'duplicate' },
  { page: 8, kind: 'filed', doc: '阅卷笔录', confidence: 0.93, itemNo: 9 },
  { page: 9, kind: 'noText' },
  { page: 10, kind: 'filed', doc: '庭审笔录', confidence: 0.95, itemNo: 17 },
  { page: 11, kind: 'filed', doc: '民事调解书', confidence: 0.98, itemNo: 18 },
  { page: 12, kind: 'filed', doc: '办案质量监督卡', confidence: 0.92, itemNo: 19 },
]

function pageText(p: ScanPage): string {
  if (p.kind === 'duplicate') return `第 ${p.page} 页与已有电子件重复，已跳过`
  if (p.kind === 'noText') return `第 ${p.page} 页无文本层，转人工`
  return `第 ${p.page} 页 → 识别为：${p.doc}（${p.confidence.toFixed(2)}）→ 已归位到第 ${p.itemNo} 项`
}

/** jsdom 没有 matchMedia（`undefined`）：裸调用会炸测试，必须走可选链。 */
function prefersReducedMotion(): boolean {
  return typeof window !== 'undefined' && !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
}

/**
 * @param enabled    演示深链才为 true（`?demoSection=archive`）；false 时整个面板不渲染。
 * @param totalItems 清单的 `total_count`：收尾「n/n 齐备」用它的同一个数字，不另写。
 */
export function DemoScanReplay({ enabled = false, totalItems }: { enabled?: boolean; totalItems: number }) {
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

  if (!enabled) return null

  return (
    <section
      aria-label="扫描导入"
      className="mt-4 rounded-[10px] border border-border-light bg-secondary/25 px-2.5 py-2"
    >
      <div className="flex items-center gap-1.5">
        {done ? (
          <CheckCircle2 className="size-3 flex-none text-status-green" aria-hidden />
        ) : paused ? (
          <Pause className="size-3 flex-none text-muted-foreground" aria-hidden />
        ) : (
          <ScanLine className="size-3 flex-none animate-pulse text-muted-foreground" aria-hidden />
        )}
        <span className="min-w-0 flex-1 truncate text-[11px] text-muted-foreground tabular-nums">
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

      <div className="mt-1 h-[3px] overflow-hidden rounded-full bg-secondary" aria-hidden>
        <div
          className="h-full rounded-full bg-foreground transition-[width] duration-300"
          style={{ width: `${total === 0 ? 0 : Math.round((revealed / total) * 100)}%` }}
        />
      </div>

      <ul className="mt-1.5 flex flex-col gap-1">
        {SCAN_PAGES.slice(0, revealed).map((p) => (
          <li key={p.page} className="flex items-start gap-1.5 text-[10.5px] leading-[1.5]">
            {p.kind === 'filed' ? (
              <CheckCircle2 className="mt-[1px] size-3 flex-none text-status-green" aria-hidden />
            ) : p.kind === 'duplicate' ? (
              <SkipForward className="mt-[1px] size-3 flex-none text-muted-foreground/70" aria-hidden />
            ) : (
              <TriangleAlert className="mt-[1px] size-3 flex-none text-status-yellow" aria-hidden />
            )}
            <span
              className={cn(
                'min-w-0',
                p.kind === 'filed'
                  ? 'text-muted-foreground'
                  : p.kind === 'duplicate'
                    ? 'text-muted-foreground/80'
                    : 'text-status-yellow',
              )}
            >
              {pageText(p)}
            </span>
          </li>
        ))}
      </ul>

      {done && (
        <p className="mt-2 flex items-start gap-1.5 border-t border-border-light pt-1.5 text-[11px] text-status-green">
          <CheckCircle2 className="mt-[1px] size-3 flex-none" aria-hidden />
          <span aria-live="polite">
            回放结束：材料已识别并归位（清单共 {totalItems} 项，以左侧实际状态为准）
          </span>
        </p>
      )}

      <p className="mt-1.5 text-[10px] leading-[1.5] text-muted-foreground/80">
        演示回放：识别结果为脚本预置，不改动上方清单数据。
      </p>
    </section>
  )
}
