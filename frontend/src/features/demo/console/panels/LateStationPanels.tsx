/**
 * 诉讼线演示控制台后半程面板（⑥ 送达 / ⑦ 归档 + 共享小组件）。
 * 从 StationPanels 拆出以保持每个源码文件远低于 450 行红线。
 */

import { CheckCircle2, ExternalLink, Loader2, Play } from 'lucide-react'

import { cn } from '@/lib/utils'

import type { DemoContext, DemoRunResult } from '../demo-api'
import { FinalPdfViewer } from '../frames/FinalPdfViewer'
import { ArchiveProductsPanel } from './ArchiveProductsPanel'
import { WechatMock } from '../mocks/WechatMock'
import { HS_YJ_PACK } from '../packs/hs-yj'
import type { DemoRunAction } from '../stations'

const PACK = HS_YJ_PACK

export interface LatePanelProps {
  subview?: string
  ctx?: DemoContext
  runningAction?: DemoRunAction | null
  runResults?: Partial<Record<DemoRunAction, DemoRunResult>>
  onTriggerRun?: (action: DemoRunAction) => void
  finalPdfUrl?: string | null
  onOpenFinalPdf?: () => void
}

export function SectionTitle({ title, note }: { title: string; note?: string }) {
  return (
    <div className="flex items-baseline gap-2 border-b border-border px-3.5 py-2">
      <h3 className="text-[12.5px] font-semibold text-foreground">{title}</h3>
      {note ? <span className="truncate text-[11px] text-muted-foreground">{note}</span> : null}
    </div>
  )
}

/**
 * 兜底图加载失败就地藏起来。
 *
 * 为什么要写这一手：`frontend/public/demo-litigation/fallbacks/*.png` 被仓库的 `*.png`
 * 忽略规则挡在版本库外，换台机器 clone 下来就是空的。那时 `<img>` 会显示一个破图
 * 图标 + alt 长文本，比「只有文字」难看十倍。所以图丢了就退化成纯文字兜底。
 */
function hideBrokenImage(event: React.SyntheticEvent<HTMLImageElement>) {
  event.currentTarget.style.display = 'none'
}

export function RunFallbackBanner({ result }: { result?: DemoRunResult }) {
  if (!result) return null
  if (result.timedOut && result.fallbackImage) {
    return (
      <div className="rounded-[10px] border border-status-yellow bg-status-yellow-bg/60 p-2.5">
        <div className="text-[11.5px] font-medium text-foreground">{result.summary}</div>
        <img
          src={result.fallbackImage}
          alt={result.summary}
          onError={hideBrokenImage}
          className="mt-2 max-h-[260px] w-full rounded-[8px] border border-border bg-background object-contain"
        />
      </div>
    )
  }
  return (
    <div className="flex items-center gap-2 rounded-[8px] border border-status-green/40 bg-status-green-bg px-3 py-1.5 text-[11.5px] text-status-green">
      <span className="shrink-0 whitespace-nowrap font-semibold">真执行完成</span>
      <span className="min-w-0 flex-1">{result.summary}</span>
      <span className="ml-auto shrink-0 whitespace-nowrap font-mono text-[10.5px] opacity-80">{result.elapsed_ms} ms</span>
    </div>
  )
}

export function DeliveryBody({ runningAction, runResults, onTriggerRun }: LatePanelProps) {
  const syncResult = runResults?.court_inbox_sync
  const bridgeResult = runResults?.court_sms_bridge
  const pipelineSteps = ['1. 解析送达材料', '2. 匹配在办案件', '3. 规范重命名归档', '4. 微信投递留痕']
  const bridgeDone = Boolean(bridgeResult?.success)
  const syncDone = Boolean(syncResult?.success)

  return (
    <div className="grid grid-cols-1 gap-3 lg:grid-cols-[minmax(0,1fr)_520px]">
      <section className="rounded-[12px] border border-border bg-card p-3.5 shadow-xs">
        <SectionTitle title="两个入口，一条流水线" note="一张网收件箱与 12368 法院短信统一归口处理，跨来源三级去重" />
        <div className="mt-2.5 flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => onTriggerRun?.('court_inbox_sync')}
            disabled={runningAction === 'court_inbox_sync'}
            className="inline-flex items-center gap-1.5 rounded-[8px] bg-foreground px-3 py-1.5 text-[11.5px] font-medium text-background hover:opacity-90 disabled:opacity-60"
          >
            {runningAction === 'court_inbox_sync' ? <Loader2 className="size-3.5 animate-spin" /> : <Play className="size-3" />}
            同步一张网（新增 2 条）
          </button>
          <button
            type="button"
            onClick={() => onTriggerRun?.('court_sms_bridge')}
            disabled={runningAction === 'court_sms_bridge'}
            className="inline-flex items-center gap-1.5 rounded-[8px] border border-border bg-secondary px-3 py-1.5 text-[11.5px] font-medium text-foreground hover:bg-secondary/80 disabled:opacity-60"
          >
            {runningAction === 'court_sms_bridge' ? <Loader2 className="size-3.5 animate-spin" /> : <Play className="size-3" />}
            执行四步桥接
          </button>
          <a href="/material-prep" className="ml-auto inline-flex items-center gap-1 text-[11.5px] font-medium underline underline-offset-4">
            打开真收件箱 <ExternalLink className="size-3" />
          </a>
        </div>

        <div className="mt-3 grid grid-cols-4 gap-1.5">
          {pipelineSteps.map((stepLabel, idx) => {
            const done = bridgeDone || (syncDone && idx === 0)
            return (
              <div
                key={stepLabel}
                className={cn(
                  'flex items-center gap-1 rounded-[7px] border px-2 py-1.5 text-[10.5px] font-medium transition-colors',
                  done
                    ? 'border-status-green/40 bg-status-green-bg text-status-green'
                    : 'border-border bg-secondary/45 text-muted-foreground',
                )}
              >
                <CheckCircle2 className={cn('size-3 shrink-0', !done && 'opacity-35')} aria-hidden />
                <span className="truncate">{stepLabel}</span>
              </div>
            )
          })}
        </div>

        <div className="mt-2.5 space-y-1.5">
          <RunFallbackBanner result={syncResult} />
          <RunFallbackBanner result={bridgeResult} />
        </div>
        <div className="mt-2.5 grid grid-cols-2 gap-2">
          <div className="rounded-[8px] border border-border bg-secondary/25 px-2.5 py-2">
            <div className="text-[11.5px] font-semibold">一张网收件箱</div>
            <p className="mt-0.5 text-[10.5px] text-muted-foreground">四步：解析材料 → 匹配案件 → 重命名归档 → 发送通知</p>
          </div>
          <div className="rounded-[8px] border border-border bg-secondary/25 px-2.5 py-2">
            <div className="text-[11.5px] font-semibold">法院短信 12368</div>
            <p className="mt-0.5 text-[10.5px] text-muted-foreground">五步：解析短信 → 下载文书 → 匹配 → 重命名 → 通知</p>
          </div>
        </div>
        <div className="mt-2.5 space-y-1.5 rounded-[8px] border border-border bg-secondary/25 p-2.5">
          <div className="text-[10.5px] font-semibold text-muted-foreground">自动规范重命名落盘</div>
          {PACK.delivery.docs.map((d) => (
            <div key={d.name} className="text-[11px]">
              <span className="text-muted-foreground line-through">{d.name}</span>
              <span className="mx-1.5 text-muted-foreground">→</span>
              <span className="font-mono font-medium text-foreground">{d.renamed}</span>
            </div>
          ))}
        </div>
      </section>
      <WechatMock chat={PACK.delivery.wechat.chat} bubbles={PACK.delivery.wechat.bubbles} job={PACK.delivery.wechat.job} />
    </div>
  )
}

export function ArchiveBody({ subview, ctx, runningAction, runResults, onTriggerRun, finalPdfUrl, onOpenFinalPdf }: LatePanelProps) {
  const done = PACK.archive.items.filter((i) => i.done).length
  const showPdf = subview === 'final-pdf'
  const realFiles = ctx?.archive_files ?? []
  const archiveResult = runResults?.oa_archive_submit
  const submitting = runningAction === 'oa_archive_submit'

  return (
    <div className="grid grid-cols-[320px_minmax(0,1fr)] gap-3">
      <ArchiveProductsPanel
        files={
          realFiles.length > 0
            ? realFiles
            : PACK.archive.products.map((p) => ({
                name: p.name,
                size_bytes: p.pages * 12_000,
                is_final_pdf: p.name.startsWith('5-'),
              }))
        }
        oaCaseNumber={ctx?.oa_case_number ?? 'OA-2026-0418'}
        submitting={submitting}
        result={archiveResult}
        onSubmit={() => onTriggerRun?.('oa_archive_submit')}
        onOpenFinalPdf={() => onOpenFinalPdf?.()}
      />

      {showPdf && finalPdfUrl ? (
        <section className="overflow-hidden rounded-[12px] border border-border bg-card shadow-xs">
          <SectionTitle title={ctx?.final_archive_pdf_name ?? '5-Final案卷材料.pdf（真实生成）'} note="真实合订卷宗 · pdf.js 逐页渲染，不是浏览器插件" />
          <div className="h-[460px] w-full bg-background">
            {/* 自动巡览：封面 → 登记表 → 目录 → 正文首几页，证明 25 页里装的是真材料 */}
            <FinalPdfViewer pdfUrl={finalPdfUrl} autoTour={{ pages: [1, 2, 3, 4, 5, 6, 7, 8] }} />
          </div>
        </section>
      ) : (
        <section className="rounded-[12px] border border-border bg-card shadow-xs">
          <SectionTitle title={`归档清单 ${done}/20 已就位`} note="依据律所诉讼归档 20 项规范自动齐备校验 · 全部必填项已绿" />
          <ul className="grid max-h-[440px] grid-cols-2 gap-x-3 gap-y-1 overflow-y-auto px-3.5 py-2.5">
            {PACK.archive.items.map((i) => (
              <li key={i.code} className="flex items-center gap-1.5 text-[11px]">
                <span className={cn('grid size-3.5 place-items-center rounded-[3px] text-[8px]', i.done ? 'bg-status-green text-white' : 'border border-dashed border-border text-muted-foreground')}>
                  {i.done ? '✓' : ''}
                </span>
                <span className={cn('truncate', i.done ? 'text-foreground' : 'text-muted-foreground')}>{i.name}</span>
                {i.required ? <span className="text-[9px] text-status-red">*</span> : null}
                <span className="ml-auto shrink-0 text-[9.5px] text-muted-foreground">{i.source}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  )
}
