/**
 * 外部系统 mock ①：律所 OA（2010 年代 ASP.NET 后台的观感）。
 *
 * ## 这个文件干什么
 * 铺一个「看起来就是 OA」的落地页：上方站点卡、左边阶段映射表、右边执行日志。
 * 日志在 `running` 时一行一行冒出来，`done` 时全部出现并给出回填的案号。
 *
 * ## 边界在哪
 * - **纯展示**：不 fetch、不发请求、不 import 任何 `@/features` 模块；内容全部来自 props。
 * - **逐行出现的节奏由本组件的时钟控制**（`OA_LOG_REVEAL_MS`）：父级只要给完整 `log`
 *   与 `running` / `done`，不必自己切数组；父级若已经切片，这里只是再放慢一点点。
 * - 站点地址与登录态一律写「演示占位」——假地址写成真地址，观众会以为真的连了 OA。
 *
 * ## 为什么不那样做
 * - 不贴真实 OA 截图：截图会随 OA 版本漂移，观众也分不清「真跑过」和「提前截的图」。
 * - 不用产品内的 StatusBadge / 圆角卡片：这一页要伪装外部系统（宋体 12px、表格线、
 *   蓝色链接色），产品内组件一出现就露馅。
 * - 不做「登录 / 重试 / 提交」按钮：任何可点的东西都会被当成真能力。
 */

import { useEffect, useState } from 'react'
import { Check, FileText, Loader2 } from 'lucide-react'

import { cn } from '@/lib/utils'

/** OA 执行日志的一行（与素材包 `oa.log` 同形） */
export interface OaLogLine {
  stage: string
  message: string
  ms: number
  ok: boolean
}

/** 日志逐行出现的间隔：全场演示按秒讲，6 行 ≈ 1.1 秒走完 */
const OA_LOG_REVEAL_MS = 180

interface OaSiteMockProps {
  /** 站点名，如「金诚同达OA」 */  // privacy-allow
  site: string
  /** 本系统阶段 → OA 页面的映射表 */
  stages: { label: string; value: string }[]
  /** 完整执行日志；`running` 时由本组件逐行揭示 */
  log: OaLogLine[]
  /** OA 回填的案号（`done` 之后才出现） */
  caseNumber: string
  running: boolean
  done: boolean
}

export function OaSiteMock({ site, stages, log, caseNumber, running, done }: OaSiteMockProps) {
  const [revealed, setRevealed] = useState(0)

  useEffect(() => {
    if (done) {
      setRevealed(log.length)
      return
    }
    if (!running) {
      setRevealed(0)
      return
    }
    if (revealed >= log.length) return
    const timer = window.setTimeout(() => setRevealed((n) => n + 1), OA_LOG_REVEAL_MS)
    return () => window.clearTimeout(timer)
  }, [done, running, revealed, log.length])

  /** `done` 走全长，其余按揭示进度截断（父级把 log 切短也不会渲染出界） */
  const visible = done ? log : log.slice(0, Math.min(revealed, log.length))
  const inFlight = running && !done && visible.length < log.length

  return (
    <div className="rounded-[6px] border border-border bg-secondary/60 p-3 font-serif text-[12px] leading-[1.7] text-foreground">
      {/* 上方站点卡 */}
      <div className="overflow-hidden rounded-[3px] border border-border bg-card">
        <div className="flex flex-wrap items-center gap-2 border-b border-border bg-secondary/60 px-3 py-1.5">
          <span className="size-2 flex-none rounded-full bg-status-green" aria-hidden />
          <span className="font-semibold">{site}</span>
          <span className="rounded-[2px] border border-border bg-card px-1 text-[11px] text-muted-foreground">
            演示占位站点
          </span>
          <span className="ml-auto rounded-[2px] border border-border bg-status-red-bg px-1.5 text-[11px] font-semibold text-status-red">
            外部系统演示页 · 未连接真实 OA · 不点提交
          </span>
        </div>
        <table className="w-full border-collapse text-[12px]">
          <tbody>
            <tr>
              <th className="w-[96px] border border-border bg-secondary/60 px-2 py-1 text-left font-normal text-muted-foreground">
                站点地址
              </th>
              <td className="border border-border px-2 py-1 text-status-blue underline underline-offset-2">
                https://oa.example.internal/filing
              </td>
            </tr>
            <tr>
              <th className="border border-border bg-secondary/60 px-2 py-1 text-left font-normal text-muted-foreground">
                当前会话
              </th>
              <td className="border border-border px-2 py-1">演示占位（未连真实 OA，无凭证）</td>
            </tr>
            <tr>
              <th className="border border-border bg-secondary/60 px-2 py-1 text-left font-normal text-muted-foreground">
                本次动作
              </th>
              <td className="border border-border px-2 py-1">按右侧映射表逐页填报，停在提交前</td>
            </tr>
          </tbody>
        </table>
      </div>

      <div className="mt-3 grid gap-3 md:grid-cols-[minmax(0,1fr)_minmax(0,1.15fr)]">
        {/* 左：阶段映射表 */}
        <div className="overflow-hidden rounded-[3px] border border-border bg-card">
          <div className="border-b border-border bg-secondary/60 px-2 py-1 font-semibold">阶段映射</div>
          <table className="w-full border-collapse text-[12px]">
            <thead>
              <tr className="bg-secondary/60 text-[11px] text-muted-foreground">
                <th className="border border-border px-2 py-1 text-left font-normal">本系统阶段</th>
                <th className="border border-border px-2 py-1 text-left font-normal">OA 页面</th>
              </tr>
            </thead>
            <tbody>
              {stages.map((stage) => (
                <tr key={stage.label}>
                  <td className="border border-border px-2 py-1 align-top">{stage.label}</td>
                  <td className="border border-border px-2 py-1 align-top text-status-blue underline underline-offset-2">
                    {stage.value}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="px-2 py-1 text-[11px] text-muted-foreground">表里只有页面映射，没有凭证，也没有提交动作。</p>
        </div>

        {/* 右：执行日志 */}
        <div className="flex min-h-[220px] flex-col overflow-hidden rounded-[3px] border border-border bg-card">
          <div className="flex items-center gap-1.5 border-b border-border bg-secondary/60 px-2 py-1">
            <FileText className="size-3 flex-none text-muted-foreground" aria-hidden />
            <span className="font-semibold">执行日志</span>
            <span className="text-[11px] tabular-nums text-muted-foreground">
              {visible.length} / {log.length} 行
            </span>
            {running && !done && (
              <span className="ml-auto flex items-center gap-1 text-[11px] text-status-blue">
                <Loader2 className="size-3 animate-spin" aria-hidden />
                执行中
              </span>
            )}
          </div>

          <ul className="flex-1 px-2 py-1.5">
            {visible.map((line, index) => (
              <li key={`${line.stage}-${index}`} className="flex items-baseline gap-1.5">
                <span
                  className={cn(
                    'size-1.5 flex-none rounded-[1px]',
                    line.ok ? 'bg-status-green' : 'bg-status-red',
                  )}
                  aria-hidden
                />
                <span className="w-[84px] flex-none text-muted-foreground">{line.stage}</span>
                <span className={cn('min-w-0 flex-1', line.ok ? 'text-foreground' : 'text-status-red')}>
                  {line.message}
                </span>
                <span className="flex-none tabular-nums text-muted-foreground">{line.ms}ms</span>
              </li>
            ))}

            {inFlight && (
              <li className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                <Loader2 className="size-3 animate-spin" aria-hidden />
                下一行还在跑…
              </li>
            )}

            {!running && !done && (
              <li className="text-[11px] text-muted-foreground">尚未开始：等主持人按「开始演示」。</li>
            )}
          </ul>

          {done && (
            <div className="border-t border-border bg-status-green-bg px-2 py-1.5">
              <div className="flex flex-wrap items-center gap-1.5">
                <Check className="size-3 flex-none text-status-green" aria-hidden />
                <span className="font-semibold text-status-green">案号已回填</span>
                <span className="ml-auto rounded-[2px] border border-border bg-card px-1.5 font-semibold tabular-nums">
                  {caseNumber}
                </span>
              </div>
              <p className="mt-0.5 text-[11px] text-muted-foreground">案号取自演示响应，不写入真实案件。</p>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
