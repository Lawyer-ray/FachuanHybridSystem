/**
 * 第 15 步左栏：归档产物「自动生成 → 自动提交 OA」的演出条。
 *
 * ## 为什么这里要演一遍，而不是直接摆 5 行结果
 *
 * 这一站的论点是「机器做搬运与留痕」——封面、登记表、目录、合订卷宗是**机器自己
 * 长出来的**。直接把成品摆在那里，观众只看到 5 个文件名，看不到「自动」二字。
 * 所以把产物按件速度逐件推出来（每件配一枚已归档标记 + 文件大小），全部落地后
 * 再自动把归档包推到律所 OA，回执号留在原地。推进时序见 `use-archive-replay.ts`。
 *
 * ## 为什么保留手动按钮
 *
 * 自动跑完之后主持人可能想再点一次（评委追问「真提交了吗」时最自然的动作）。
 * 按钮因此常驻，文案在已提交后变成「重新提交」，不会因为自动跑过一次就消失。
 *
 * ## 边界
 *
 * 1. **只用传进来的数组**：本组件不发任何请求，自动提交只是回调一次 `onSubmit`；
 *    「提交」在后端是不是模拟，由 `demo-api` 那一层负责说清楚。
 * 2. 减少动效、自动提交的去留，都在 `use-archive-replay.ts` 里做了取舍。
 */

import { CheckCircle2, FileText, Loader2, Play, RotateCcw } from 'lucide-react'

import { cn } from '@/lib/utils'

import type { DemoRunResult } from '../demo-api'
import { useArchiveReplay } from './use-archive-replay'

/** 一件归档产物（`/context` 的 `archive_files` 里那一项）。 */
export interface ArchiveProduct {
  name: string
  size_bytes: number
  is_final_pdf: boolean
}

export interface ArchiveProductsPanelProps {
  files: ArchiveProduct[]
  oaCaseNumber: string
  submitting: boolean
  result?: DemoRunResult
  onSubmit: () => void
  onOpenFinalPdf: () => void
}

export function ArchiveProductsPanel({
  files,
  oaCaseNumber,
  submitting,
  result,
  onSubmit,
  onOpenFinalPdf,
}: ArchiveProductsPanelProps) {
  const { revealed, start, skip, submit, running } = useArchiveReplay(files.length, onSubmit)
  const settled = result != null && !result.timedOut

  return (
    <section className="rounded-[12px] border border-border bg-card p-3.5 shadow-xs">
      <div className="flex items-center justify-between">
        <span className="text-[11.5px] font-semibold text-foreground">归档产物</span>
        <button
          type="button"
          onClick={onOpenFinalPdf}
          className="inline-flex items-center gap-1 rounded-full bg-foreground px-3 py-1 text-[11px] font-medium text-background hover:opacity-90"
        >
          <FileText className="size-3" />
          打开 Final PDF
        </button>
      </div>

      {/* 进度句：观众看的是「它自己在长」，所以主语是机器而不是产物 */}
      <div className="mt-2 flex items-center gap-1.5 text-[10.5px] text-muted-foreground">
        {running ? <Loader2 className="size-3 animate-spin" aria-hidden /> : <CheckCircle2 className="size-3 text-status-green" aria-hidden />}
        <span aria-live="polite">
          {running
            ? `自动生成归档产物 ${revealed}/${files.length}…`
            : submittedLabel(submitting, settled, result)}
        </span>
        {running ? (
          <button
            type="button"
            onClick={skip}
            className="ml-auto rounded-[5px] border border-border px-1.5 py-0.5 text-[10px] hover:bg-secondary"
          >
            跳过
          </button>
        ) : (
          <button
            type="button"
            onClick={start}
            className="ml-auto inline-flex items-center gap-0.5 rounded-[5px] border border-border px-1.5 py-0.5 text-[10px] hover:bg-secondary"
          >
            <RotateCcw className="size-2.5" aria-hidden />
            重播
          </button>
        )}
      </div>
      <div className="mt-1 h-[2px] w-full overflow-hidden rounded-full bg-secondary" aria-hidden>
        <div
          className="h-full rounded-full bg-foreground transition-[width] duration-300 ease-out"
          style={{ width: `${files.length === 0 ? 0 : Math.round((revealed / files.length) * 100)}%` }}
        />
      </div>

      <ul className="mt-2 space-y-1.5">
        {files.map((p, idx) => {
          const shown = idx < revealed
          return (
            <li
              key={p.name}
              className={cn(
                'flex items-center gap-1.5 rounded-[6px] px-2 py-1.5 text-[11px] transition-all duration-300',
                shown ? 'bg-secondary/40 opacity-100' : 'bg-secondary/15 opacity-45',
              )}
            >
              {shown ? (
                <CheckCircle2 className="size-3 shrink-0 text-status-green" aria-hidden />
              ) : (
                <span className="size-3 shrink-0 animate-pulse rounded-full bg-border" aria-hidden />
              )}
              <span className={cn('truncate font-mono', p.is_final_pdf && 'font-semibold text-foreground')}>{p.name}</span>
              <span className="ml-auto shrink-0 font-mono text-[10px] text-muted-foreground">
                {shown ? `${Math.max(1, Math.round(p.size_bytes / 1024))} KB` : '写入中'}
              </span>
            </li>
          )
        })}
      </ul>

      <p className="mt-3 text-[11px] leading-relaxed text-muted-foreground">
        依据律所诉讼归档规范由后端极速合订生成，封面、登记表、目录与 25 页合订 PDF 一次成型。
      </p>

      <div className="mt-3 rounded-[8px] border border-status-green/35 bg-status-green-bg px-2.5 py-2 text-[11px]">
        <div className="flex items-center gap-2">
          <div className="flex min-w-0 items-start gap-1.5 font-semibold leading-snug text-status-green">
            <CheckCircle2 className="mt-0.5 size-3.5 shrink-0" aria-hidden />
            <span>{cardTitle(running, settled)}</span>
          </div>
          <button
            type="button"
            onClick={submit}
            disabled={submitting}
            className="ml-auto inline-flex shrink-0 items-center gap-1 rounded-[7px] bg-foreground px-2.5 py-1 text-[10.5px] font-medium text-background hover:opacity-90 disabled:opacity-60"
          >
            {submitting ? <Loader2 className="size-3 animate-spin" /> : <Play className="size-2.5" />}
            {submitting ? '正在推送…' : settled ? '重新提交' : running ? '立即提交' : '一键提交'}
          </button>
        </div>
        <p className="mt-0.5 text-[10.5px] text-status-green/85">
          绑定案号 {oaCaseNumber} · 自动回传 {files.length} 类归档包并写入 OA 结案归档单。
        </p>
        {result ? <ArchiveSubmitResult result={result} /> : null}
      </div>
    </section>
  )
}

/** 绿色卡片标题：三个状态各说各话，别在还没写完时就说「已齐备」 */
function cardTitle(running: boolean, settled: boolean): string {
  if (running) return '归档完成后自动提交至律所 OA'
  if (settled) return '归档包已推送，回执已留痕'
  return '归档包已齐备，可一键提交至律所 OA'
}

function submittedLabel(submitting: boolean, settled: boolean, result?: DemoRunResult): string {
  if (result?.timedOut) return '响应超时，已切预置终态图'
  if (submitting) return '正在推送归档包至律所 OA…'
  if (settled) return '已推送律所 OA · 回执已留痕'
  return '自动生成完成 · 等待推送律所 OA'
}

/**
 * OA 归档提交的结果块。
 *
 * 为什么超时不能复用绿色的 `RunFallbackBanner`：那张卡会把「真执行完成」四个字
 * 直接印在屏幕上，而超时分支拿到的只是一个预置旧图——分明没真执行却说真执行完了，
 * 正是演示最不该出现的那类话。所以这里单独写一个黄色降级块，文案只说「切了图」。
 */
export function ArchiveSubmitResult({ result }: { result: DemoRunResult }) {
  if (result.timedOut) {
    return (
      <div className="mt-2 rounded-[6px] border border-status-yellow bg-status-yellow-bg/60 px-2 py-1.5">
        <div className="text-[10.5px] font-medium text-foreground">{result.summary}</div>
        {result.fallbackImage ? (
          <img
            src={result.fallbackImage}
            alt={result.summary}
            onError={(e) => {
              e.currentTarget.style.display = 'none'
            }}
            className="mt-1.5 max-h-[180px] w-full rounded-[6px] border border-border bg-background object-contain"
          />
        ) : null}
      </div>
    )
  }
  const records = result.archive_records ?? []
  return (
    <div className="mt-2 space-y-1 rounded-[6px] border border-status-green/40 bg-background/60 px-2 py-1.5">
      <div className="flex items-center gap-1.5 text-[10.5px]">
        <span className="shrink-0 font-semibold text-status-green">已提交</span>
        {result.receipt ? (
          <span className="truncate rounded bg-secondary/70 px-1.5 py-0.5 font-mono text-[10px]">{result.receipt}</span>
        ) : null}
        <span className="ml-auto shrink-0 font-mono text-[10px] text-muted-foreground">{result.elapsed_ms} ms</span>
      </div>
      {records.length > 0 ? (
        // 不再逐件重列：上面那份清单已经把 5 个文件名与大小摆过一遍，
        // 回执块重列一遍会让观众以为「归档了两遍」，也把卡片撑得比整屏还高
        <p className="text-[10px] text-muted-foreground">
          含 {records.length} 类产物 · 合计 {(records.reduce((n, r) => n + r.size_kb, 0) / 1024).toFixed(1)} MB
          {records.some((r) => r.is_final_pdf) ? ' · 含 Final 合订卷宗' : ''}
        </p>
      ) : null}
    </div>
  )
}
