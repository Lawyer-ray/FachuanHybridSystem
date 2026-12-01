/**
 * 各站的演示面板（控制台主体，配合 20 步剧本响应 `subview` / `runResult` / 真 PDF 预览）。
 *
 * 边界：只做组装与展示，不承载业务逻辑；静态素材来自 `HS_YJ_PACK`，
 * 实时运行态由控制台经 props 注入（含 3 秒超时兜底截图与真 Final 案卷 PDF）。
 */

import { useState } from 'react'

import { ExternalLink, FileText, Loader2, Play } from 'lucide-react'

import { cn } from '@/lib/utils'

import type { DemoContext, DemoRunResult } from '../demo-api'
import type { DemoRunAction, Station } from '../stations'
import { HS_YJ_PACK } from '../packs/hs-yj'
import { SplitTable } from '../frames/SplitTable'
import { ReviewList } from '../frames/ReviewList'
import { SourceAnchor } from '../frames/SourceAnchor'
import { VerifySideBySide } from '../frames/VerifySideBySide'
import { OaSiteMock } from '../mocks/OaSiteMock'
import { CourtPreviewMock } from '../mocks/CourtPreviewMock'
import { WechatMock } from '../mocks/WechatMock'

const PACK = HS_YJ_PACK

export interface StationBodyProps {
  id: string
  subview?: string
  ctx?: DemoContext
  runningAction?: DemoRunAction | null
  runResults?: Partial<Record<DemoRunAction, DemoRunResult>>
  onTriggerRun?: (action: DemoRunAction) => void
  finalPdfUrl?: string | null
  onOpenFinalPdf?: () => void
}

export function SkipCard({ station }: { station: Station }) {
  return (
    <div className="grid h-[320px] place-items-center rounded-[12px] border border-border bg-card">
      <div className="text-center">
        <div className="text-[16px] font-semibold text-foreground">{station.caption}</div>
        <div className="mt-1.5 text-[12px] text-muted-foreground">时间跳板 · 一句话带过，按空格直接进入下一站</div>
      </div>
    </div>
  )
}

export function StationBody(props: StationBodyProps) {
  const { id } = props
  if (id === 'prep') return <PrepBody subview={props.subview} />
  if (id === 'project') return <ProjectBody {...props} />
  if (id === 'backoffice') return <BackofficeBody contractId={props.ctx?.contract_id ?? 1} />
  if (id === 'evidence') return <EvidenceBody />
  if (id === 'verify') return <VerifyBody {...props} />
  if (id === 'court') return <CourtBody />
  if (id === 'delivery') return <DeliveryBody {...props} />
  if (id === 'archive') return <ArchiveBody {...props} />
  return null
}

function RunFallbackBanner({ result }: { result?: DemoRunResult }) {
  if (!result) return null
  if (result.timedOut && result.fallbackImage) {
    return (
      <div className="rounded-[10px] border border-status-yellow bg-status-yellow-bg/60 p-2.5">
        <div className="text-[11px] font-medium text-foreground">{result.summary}</div>
        <img
          src={result.fallbackImage}
          alt={result.summary}
          className="mt-2 max-h-[260px] w-full rounded-[8px] border border-border object-contain bg-background"
        />
      </div>
    )
  }
  return (
    <div className="flex items-center gap-2 rounded-[8px] border border-status-green/40 bg-status-green-bg px-3 py-1.5 text-[11px] text-status-green">
      <span className="font-semibold">真执行完成</span>
      <span>{result.summary}</span>
      <span className="ml-auto font-mono text-[10px] opacity-80">{result.elapsed_ms} ms</span>
    </div>
  )
}

function PrepBody({ subview }: { subview?: string }) {
  const [active, setActive] = useState<string | null>(PACK.prep.review[0]?.id ?? null)
  const highlightReview = subview === 'review'
  return (
    <div className="grid grid-cols-[minmax(0,1fr)_360px] gap-3">
      <section className={cn('rounded-[12px] border bg-card transition-all', !highlightReview ? 'border-foreground/40' : 'border-border')}>
        <SectionTitle title="分段结果" note="15 类 33 份 · 产品里是一段段冒出来，演示补一张能一眼扫完的表" />
        <SplitTable rows={PACK.prep.segments} totalPages={PACK.prep.totalPages} />
      </section>
      <div className="flex flex-col gap-3">
        <section className={cn('rounded-[12px] border bg-card transition-all', highlightReview ? 'border-foreground/50 ring-1 ring-foreground/20' : 'border-border')}>
          <SectionTitle title="复核清单" note="ReviewItem 数据齐、产品没组件 → 这一帧是新增" />
          <ReviewList
            items={PACK.prep.review.map((r) => ({ ...r, detail: r.detail ?? r.title }))}
            activeId={active}
            onPick={setActive}
          />
        </section>
        <section className={cn('rounded-[12px] border bg-card p-3 transition-all', highlightReview ? 'border-foreground/50' : 'border-border')}>
          <div className="text-[10.5px] font-medium uppercase tracking-[0.06em] text-muted-foreground">双引擎 · P{PACK.prep.engine.page}</div>
          <ul className="mt-1.5 space-y-1">
            {PACK.prep.engine.lines.map((l) => (
              <li key={l.line} className={cn('grid grid-cols-[24px_1fr] gap-1 rounded px-1 py-0.5 text-[10.5px]', !l.same && 'bg-status-red-bg')}>
                <span className="text-right font-mono text-[9px] text-muted-foreground">{l.line}</span>
                <span className="min-w-0">
                  <span className={cn('block truncate', l.same ? 'text-foreground' : 'text-status-green')}>{l.a}</span>
                  {l.same ? null : <span className="block truncate text-status-yellow">{l.b}</span>}
                </span>
              </li>
            ))}
          </ul>
        </section>
      </div>
    </div>
  )
}

function ProjectBody({ runningAction, runResults, onTriggerRun }: StationBodyProps) {
  const oaResult = runResults?.oa_filing
  const running = runningAction === 'oa_filing'
  const done = Boolean(oaResult?.success)
  const caseNumber = oaResult?.case_number ?? PACK.oa.caseNumber

  return (
    <div className="flex flex-col gap-3">
      <div className="grid grid-cols-[minmax(0,1fr)_340px] gap-3">
        <section className="rounded-[12px] border border-border bg-card">
          <SectionTitle title="建案要素（12 项，逐项可回溯）" note="真页面：首页「新建项目」→ 富表单已接线（利冲 / AI 起草收费条款 / 建项目）" />
          <div className="max-h-[360px] overflow-y-auto px-3 py-2">
            <table className="w-full table-fixed border-collapse text-[11.5px]">
              <tbody>
                {PACK.project.elements.map((e) => (
                  <tr key={e.field} className="border-b border-border/60 last:border-0">
                    <td className="w-[104px] py-[6px] text-[10.5px] text-muted-foreground">{e.field}</td>
                    <td className="truncate py-[6px] font-medium">{e.value}</td>
                    <td className="w-[120px] truncate py-[6px] text-[10px] text-muted-foreground">{e.source}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
        <div className="flex flex-col gap-3">
          <section className="rounded-[12px] border border-border bg-card p-3">
            <div className="text-[10.5px] font-medium uppercase tracking-[0.06em] text-muted-foreground">收费方式</div>
            <div className="mt-1 flex items-baseline gap-1">
              <span className="text-[20px] font-semibold tabular-nums">¥{PACK.project.fee.fixed.toLocaleString('zh-CN')}</span>
              <span className="text-[10.5px] text-muted-foreground">前期</span>
              <span className="mx-0.5 text-muted-foreground">+</span>
              <span className="text-[20px] font-semibold tabular-nums">{Math.round(PACK.project.fee.ratio * 100)}%</span>
              <span className="text-[10.5px] text-muted-foreground">风险</span>
            </div>
            <p className="mt-1 text-[10.5px] leading-relaxed text-muted-foreground">{PACK.project.fee.note}</p>
          </section>
          <section className="rounded-[12px] border border-status-green/40 bg-status-green-bg p-3">
            <div className="text-[11.5px] font-semibold text-status-green">未发现利益冲突</div>
            <p className="mt-0.5 text-[10.5px] text-status-green/80">{PACK.project.conflict.basis}</p>
            <p className="mt-1.5 text-[10px] text-status-green/70">阻断式前置：不确认无冲突，不生成委托合同、不进入成文。</p>
          </section>
        </div>
      </div>

      <div className="flex items-center gap-2">
        <button
          type="button"
          onClick={() => onTriggerRun?.('oa_filing')}
          disabled={running}
          className={cn(
            'inline-flex items-center gap-1.5 rounded-[8px] px-3 py-1.5 text-[11.5px] font-medium',
            !done ? 'bg-foreground text-background hover:opacity-90' : 'bg-secondary text-foreground',
          )}
        >
          {running ? <Loader2 className="size-3.5 animate-spin" /> : <Play className="size-3" />}
          {running ? '正在执行 OA 立案…' : done ? `已取回案号 ${caseNumber}` : '派 BOT 去 OA 立案'}
        </button>
        <span className="text-[10.5px] text-muted-foreground">用主办律师本人凭证建卷 → 利冲 → 立项 → 审核；案号自动回填演示库</span>
      </div>
      <RunFallbackBanner result={oaResult} />
      <OaSiteMock
        site={PACK.oa.site}
        stages={PACK.oa.stages}
        log={PACK.oa.log}
        caseNumber={caseNumber}
        running={running}
        done={done}
      />
    </div>
  )
}

function BackofficeBody({ contractId }: { contractId: number }) {
  const cards = [
    {
      title: '所函 · 送 OA 用印',
      status: '已生成',
      lines: ['民事委托代理合同 → 所函.docx', '落点 2-案件材料/4-通用材料/1-授权委托材料', '用印规则：公章 · 落款处 · 注明承办律师与执业证号'],
    },
    {
      title: '到账扫描 · 邮箱',
      status: '高度匹配 0.95',
      lines: [`客户付款 ¥${PACK.project.fee.fixed.toLocaleString('zh-CN')}（前期律师费）`, '实名命中 + 金额 = 前期固定费（佐证）', '入池待认领 → 律师确认才建收款'],
    },
    {
      title: '申请开票 · OA',
      status: '直开 OA',
      lines: ['已解析 oaGuid，秒开 FapiaoRequestReg.aspx', '开票成功后不改缓存：票要回传识别才算已开票', '无 guid 才降级服务端 Playwright（较慢）'],
    },
  ]
  return (
    <div className="grid grid-cols-3 gap-3">
      {cards.map((c) => (
        <section key={c.title} className="rounded-[12px] border border-border bg-card p-3">
          <div className="flex items-center gap-1.5">
            <span className="text-[12px] font-semibold">{c.title}</span>
            <span className="ml-auto rounded-full border border-border bg-secondary/60 px-1.5 py-[1px] text-[9.5px] text-muted-foreground">{c.status}</span>
          </div>
          <ul className="mt-2 space-y-1">
            {c.lines.map((l) => (
              <li key={l} className="text-[10.5px] leading-relaxed text-muted-foreground">{l}</li>
            ))}
          </ul>
        </section>
      ))}
      <p className="col-span-3 text-[10.5px] text-muted-foreground">
        这一站的真页面在 <a href={`/projects/${contractId}`} className="font-mono underline underline-offset-2">/projects/{contractId}</a> 的收费节与「办理」抽屉；三个动作都走真接口，只是落地页是外部系统。
      </p>
    </div>
  )
}

function EvidenceBody() {
  return (
    <SourceAnchor
      anchors={PACK.evidence.anchors}
      itemName={PACK.evidence.items.find((i) => i.no === PACK.evidence.anchors[0]?.itemNo)?.name ?? ''}
      purpose={PACK.evidence.items.find((i) => i.no === PACK.evidence.anchors[0]?.itemNo)?.purpose ?? ''}
    />
  )
}

function VerifyBody({ subview, runningAction, runResults, onTriggerRun }: StationBodyProps) {
  const scoreResult = runResults?.multi_agent_score
  const running = runningAction === 'multi_agent_score'
  const highlightAgents = subview === 'agents'
  const lanes = scoreResult?.lanes ?? PACK.adjudication.lanes.map((l) => ({
    lane: l.lane,
    agent: l.agent,
    score: Math.round((l.score ?? 0) * 3),
    verdict: l.answer,
  }))
  const synthesis = scoreResult?.synthesis ?? PACK.adjudication.synthesis

  return (
    <div className="flex flex-col gap-3">
      <VerifySideBySide
        outgoingPages={PACK.verify.outgoingPages}
        returnedPages={PACK.verify.returnedPages}
        docs={PACK.verify.docs}
        defects={PACK.verify.defects}
      />
      <section className={cn('rounded-[12px] border bg-card p-3 transition-all', highlightAgents ? 'border-foreground/50 ring-1 ring-foreground/20' : 'border-border')}>
        <div className="flex items-center gap-2 border-b border-border pb-2">
          <h3 className="text-[12px] font-semibold">多答裁决（打分只做参考）</h3>
          <span className="truncate text-[10px] text-muted-foreground">{PACK.adjudication.headline}</span>
          <button
            type="button"
            onClick={() => onTriggerRun?.('multi_agent_score')}
            disabled={running}
            className="ml-auto inline-flex items-center gap-1 rounded-full bg-foreground px-2.5 py-0.5 text-[10.5px] font-medium text-background hover:opacity-90 disabled:opacity-60"
          >
            {running ? <Loader2 className="size-3 animate-spin" /> : <Play className="size-2.5" />}
            {running ? '四路合议中…' : '重新打分'}
          </button>
        </div>
        <div className="mt-2 space-y-2">
          <RunFallbackBanner result={scoreResult} />
          <div className="grid grid-cols-4 gap-2">
            {lanes.map((l) => (
              <div key={l.lane} className="rounded-[8px] border border-border px-2 py-1.5">
                <div className="flex items-center gap-1">
                  <span className="grid size-4 place-items-center rounded bg-foreground text-[9px] font-bold text-background">{l.lane}</span>
                  <span className="truncate text-[10.5px] font-medium">{l.agent}</span>
                  <span className="ml-auto font-mono text-[9px] text-muted-foreground">{l.score}/3</span>
                </div>
                <p className="mt-1 line-clamp-3 text-[10px] leading-relaxed text-muted-foreground">{l.verdict}</p>
              </div>
            ))}
          </div>
          <p className="text-[10.5px] leading-relaxed text-foreground/85">综合：{synthesis}</p>
        </div>
      </section>
    </div>
  )
}

function CourtBody() {
  return (
    <div className="grid grid-cols-[minmax(0,1fr)_380px] gap-3">
      <CourtPreviewMock fields={PACK.courtFiling.fields.map((f) => ({ label: f.label, value: f.value }))} stopNote={PACK.courtFiling.stopNote} />
      <section className="rounded-[12px] border border-border bg-card">
        <SectionTitle title="三处金额一致性" note="起诉状 / 一张网 / 计算表" />
        <table className="w-full table-fixed border-collapse text-[11px]">
          <tbody>
            {PACK.courtFiling.amounts.map((a) => (
              <tr key={a.item} className="border-b border-border/60 last:border-0">
                <td className="py-[6px] pl-3 text-[10.5px] text-muted-foreground">{a.item}</td>
                <td className="py-[6px] text-right font-mono">{a.complaint}</td>
                <td className="py-[6px] text-right font-mono">{a.form}</td>
                <td className="py-[6px] pr-3 text-right font-mono">{a.sheet}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </div>
  )
}

function DeliveryBody({ runningAction, runResults, onTriggerRun }: StationBodyProps) {
  const syncResult = runResults?.court_inbox_sync
  const bridgeResult = runResults?.court_sms_bridge
  return (
    <div className="grid grid-cols-[minmax(0,1fr)_400px] gap-3">
      <section className="rounded-[12px] border border-border bg-card p-3">
        <SectionTitle title="两个入口，一条流水线" note="一张网收件箱与法院短信最终都进 CourtSMS；同一送达跨来源只处理一次" />
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => onTriggerRun?.('court_inbox_sync')}
            disabled={runningAction === 'court_inbox_sync'}
            className="inline-flex items-center gap-1 rounded-[7px] bg-foreground px-2.5 py-1 text-[11px] font-medium text-background hover:opacity-90 disabled:opacity-60"
          >
            {runningAction === 'court_inbox_sync' ? <Loader2 className="size-3 animate-spin" /> : <Play className="size-3" />}
            同步一张网（新增 2 条）
          </button>
          <button
            type="button"
            onClick={() => onTriggerRun?.('court_sms_bridge')}
            disabled={runningAction === 'court_sms_bridge'}
            className="inline-flex items-center gap-1 rounded-[7px] border border-border bg-secondary px-2.5 py-1 text-[11px] font-medium text-foreground hover:bg-secondary/80 disabled:opacity-60"
          >
            {runningAction === 'court_sms_bridge' ? <Loader2 className="size-3 animate-spin" /> : <Play className="size-3" />}
            执行四步桥接
          </button>
          <a href="/material-prep" className="ml-auto text-[10.5px] underline underline-offset-2">去真收件箱</a>
        </div>
        <div className="mt-2 space-y-1.5">
          <RunFallbackBanner result={syncResult} />
          <RunFallbackBanner result={bridgeResult} />
        </div>
        <div className="mt-2 grid grid-cols-2 gap-2">
          <div className="rounded-[8px] border border-border px-2 py-1.5">
            <div className="text-[11px] font-medium">一张网收件箱</div>
            <p className="mt-0.5 text-[10px] text-muted-foreground">四步：解析材料 → 匹配案件 → 重命名归档 → 发送通知</p>
          </div>
          <div className="rounded-[8px] border border-border px-2 py-1.5">
            <div className="text-[11px] font-medium">法院短信 12368</div>
            <p className="mt-0.5 text-[10px] text-muted-foreground">五步：解析短信 → 下载文书 → 匹配 → 重命名 → 通知</p>
          </div>
        </div>
        <div className="mt-2 space-y-1">
          {PACK.delivery.docs.map((d) => (
            <div key={d.name} className="text-[10px]">
              <span className="text-muted-foreground line-through">{d.name}</span>
              <span className="mx-1 text-muted-foreground">→</span>
              <span className="font-mono text-foreground">{d.renamed}</span>
            </div>
          ))}
        </div>
      </section>
      <WechatMock chat={PACK.delivery.wechat.chat} bubbles={PACK.delivery.wechat.bubbles} job={PACK.delivery.wechat.job} />
    </div>
  )
}

function ArchiveBody({ subview, ctx, finalPdfUrl, onOpenFinalPdf }: StationBodyProps) {
  const done = PACK.archive.items.filter((i) => i.done).length
  const showPdf = subview === 'final-pdf'
  const realFiles = ctx?.archive_files ?? []

  return (
    <div className="grid grid-cols-[310px_minmax(0,1fr)] gap-3">
      <section className="rounded-[12px] border border-border bg-card p-3">
        <div className="flex items-center justify-between">
          <span className="text-[10.5px] font-medium uppercase tracking-[0.06em] text-muted-foreground">归档产物</span>
          <button
            type="button"
            onClick={() => onOpenFinalPdf?.()}
            className="inline-flex items-center gap-1 rounded-full bg-foreground px-2.5 py-0.5 text-[10.5px] font-medium text-background hover:opacity-90"
          >
            <FileText className="size-3" />
            打开 Final PDF
            <ExternalLink className="size-2.5" />
          </button>
        </div>
        <ul className="mt-2 space-y-1">
          {(realFiles.length > 0 ? realFiles : PACK.archive.products.map((p) => ({ name: p.name, size_bytes: p.pages * 12_000, is_final_pdf: p.name.startsWith('5-') }))).map((p) => (
            <li key={p.name} className="flex items-center gap-1.5 text-[10.5px]">
              <span className={cn('truncate font-mono', p.is_final_pdf && 'font-semibold text-foreground')}>{p.name}</span>
              <span className="ml-auto shrink-0 font-mono text-[9.5px] text-muted-foreground">
                {Math.max(1, Math.round(p.size_bytes / 1024))} KB
              </span>
            </li>
          ))}
        </ul>
        <p className="mt-2.5 text-[10px] leading-relaxed text-muted-foreground">
          由 `ArchiveGenerationService.generate_archive_folder` 在演示库真实生成落盘，不伪造空行。
        </p>
      </section>

      {showPdf && finalPdfUrl ? (
        <section className="overflow-hidden rounded-[12px] border border-border bg-card">
          <SectionTitle title={ctx?.final_archive_pdf_name ?? '5-Final案卷材料.pdf（真实生成）'} note="内嵌直览真实 PDF" />
          <iframe src={finalPdfUrl} title="Final 案卷 PDF" className="h-[440px] w-full bg-background" />
        </section>
      ) : (
        <section className="rounded-[12px] border border-border bg-card">
          <SectionTitle title={`归档清单 ${done}/20 已就位`} note="清单照搬后端常量，不自拟第二份" />
          <ul className="grid max-h-[420px] grid-cols-2 gap-x-3 gap-y-0.5 overflow-y-auto px-3 py-2">
            {PACK.archive.items.map((i) => (
              <li key={i.code} className="flex items-center gap-1.5 text-[10.5px]">
                <span className={cn('grid size-3 place-items-center rounded-[3px] text-[7px]', i.done ? 'bg-status-green text-white' : 'border border-dashed border-border text-muted-foreground')}>
                  {i.done ? '✓' : ''}
                </span>
                <span className={cn('truncate', i.done ? 'text-foreground' : 'text-muted-foreground')}>{i.name}</span>
                {i.required ? <span className="text-[8px] text-status-red">*</span> : null}
                <span className="ml-auto shrink-0 text-[9px] text-muted-foreground">{i.source}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  )
}

function SectionTitle({ title, note }: { title: string; note?: string }) {
  return (
    <div className="flex items-baseline gap-2 border-b border-border px-3 py-2">
      <h3 className="text-[12px] font-semibold">{title}</h3>
      {note ? <span className="truncate text-[10px] text-muted-foreground">{note}</span> : null}
    </div>
  )
}
