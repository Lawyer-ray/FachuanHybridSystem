/**
 * 各站的演示面板（控制台主体，配合 17 步剧本响应 `subview` / `runResult` / 真 PDF 预览）。
 *
 * 边界：只做组装与展示，不承载业务逻辑；静态素材来自 `HS_YJ_PACK`，
 * 实时运行态由控制台经 props 注入（含 3 秒超时兜底截图与真 Final 案卷 PDF）。
 */

import { useState } from 'react'

import { Clock, ExternalLink, Loader2, Play, ShieldCheck } from 'lucide-react'

import { cn } from '@/lib/utils'

import type { DemoContext, DemoRunResult } from '../demo-api'
import type { DemoRunAction, Station } from '../stations'
import { HS_YJ_PACK } from '../packs/hs-yj'
import { AiDraftingStage } from '../frames/AiDraftingStage'
import { SplitTable } from '../frames/SplitTable'
import { ReviewList } from '../frames/ReviewList'
import { SourceAnchor } from '../frames/SourceAnchor'
import { VerifySideBySide } from '../frames/VerifySideBySide'
import { OaSiteMock } from '../mocks/OaSiteMock'
import { CourtPreviewMock } from '../mocks/CourtPreviewMock'
import { ArchiveBody, DeliveryBody, RunFallbackBanner, SectionTitle } from './LateStationPanels'
import { McpSurfacePanel } from './McpSurfacePanel'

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
  const milestones = ['收材拆分', '建案立冲', '起诉递交', '受理送达', '调解结案', '卷宗归档']
  const currentIdx = station.id === 'skip-served' ? 3 : 4
  return (
    <div className="relative overflow-hidden rounded-[14px] border border-border bg-card px-8 py-14 shadow-xs">
      <div className="mx-auto max-w-[680px] text-center">
        <span className="inline-flex items-center gap-1.5 rounded-full border border-border bg-secondary px-3 py-1 font-mono text-[11px] font-semibold text-muted-foreground">
          <Clock className="size-3.5" aria-hidden />
          诉讼时间轴快进
        </span>
        <div className="mt-4 text-[24px] font-bold tracking-tight text-foreground">{station.caption}</div>
        <p className="mt-2 text-[13px] text-muted-foreground">
          按空格或「下一步」立即进入下一业务现场
        </p>
        <div className="mt-8 grid grid-cols-6 gap-2">
          {milestones.map((m, idx) => (
            <div key={m} className="flex flex-col items-center gap-1.5">
              <div
                className={cn(
                  'h-1.5 w-full rounded-full transition-colors',
                  idx < currentIdx ? 'bg-status-green' : idx === currentIdx ? 'bg-foreground' : 'bg-secondary',
                )}
              />
              <span className={cn('text-[11px]', idx === currentIdx ? 'font-semibold text-foreground' : 'text-muted-foreground')}>
                {m}
              </span>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}

export function StationBody(props: StationBodyProps) {
  const { id } = props
  if (id === 'prep') return <PrepBody subview={props.subview} />
  if (id === 'project' || id === 'oa') return <ProjectBody {...props} />
  if (id === 'drafting') return <AiDraftingStage />
  if (id === 'backoffice') return <BackofficeBody contractId={props.ctx?.contract_id ?? 1} />
  if (id === 'evidence') return <EvidenceBody ctx={props.ctx} />
  if (id === 'verify') return <VerifyBody {...props} />
  if (id === 'court') return <CourtBody />
  if (id === 'delivery') return <DeliveryBody {...props} />
  if (id === 'archive') return <ArchiveBody {...props} />
  if (id === 'mcp') return <McpSurfacePanel />
  return null
}

function PrepBody({ subview }: { subview?: string }) {
  const [active, setActive] = useState<string | null>(PACK.prep.review[0]?.id ?? null)
  const highlightReview = subview === 'review'
  return (
    <div className="grid grid-cols-[minmax(0,1fr)_380px] gap-3">
      <section className={cn('rounded-[12px] border bg-card transition-all', !highlightReview ? 'border-foreground/40 shadow-xs' : 'border-border')}>
        <SectionTitle title="分段结果" note="45 页混装一键拆为 15 类 33 份 · 页段无缝覆盖" />
        <SplitTable rows={PACK.prep.segments} totalPages={PACK.prep.totalPages} />
      </section>
      <div className="flex flex-col gap-3">
        <section className={cn('rounded-[12px] border bg-card transition-all', highlightReview ? 'border-foreground/50 shadow-sm ring-1 ring-foreground/20' : 'border-border')}>
          <SectionTitle title="复核清单" note="双引擎分歧自动归集 · 律师一键裁决" />
          <ReviewList
            items={PACK.prep.review.map((r) => ({ ...r, detail: r.detail ?? r.title }))}
            activeId={active}
            onPick={setActive}
          />
        </section>
        <section className={cn('rounded-[12px] border bg-card p-3 transition-all', highlightReview ? 'border-foreground/50' : 'border-border')}>
          <div className="flex items-center justify-between text-[11px] font-semibold text-muted-foreground">
            <span>双引擎文本对照 · 第 {PACK.prep.engine.page} 页</span>
            <span className="font-mono text-[10px]">绿=引擎 A / 黄=引擎 B</span>
          </div>
          <ul className="mt-2 space-y-1">
            {PACK.prep.engine.lines.map((l) => (
              <li key={l.line} className={cn('grid grid-cols-[26px_1fr] gap-1.5 rounded px-1.5 py-1 text-[11px]', !l.same && 'bg-status-red-bg ring-1 ring-status-red/30')}>
                <span className="text-right font-mono text-[10px] text-muted-foreground">{l.line}</span>
                <span className="min-w-0">
                  <span className={cn('block truncate', l.same ? 'text-foreground' : 'font-semibold text-status-green')}>{l.a}</span>
                  {l.same ? null : <span className="block truncate font-medium text-status-yellow">{l.b}</span>}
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
  const contractResult = runResults?.generate_contract
  const oaResult = runResults?.oa_filing
  const generatingContract = runningAction === 'generate_contract'
  const running = runningAction === 'oa_filing'
  const done = Boolean(oaResult?.success)
  const caseNumber = oaResult?.case_number ?? PACK.oa.caseNumber

  return (
    <div className="flex flex-col gap-3">
      {/* 自动生成委托代理合同 + 派 BOT 去律所 OA 立案 */}
      <div className="flex flex-wrap items-center gap-2 rounded-[12px] border border-border bg-card px-3.5 py-2.5 shadow-xs">
        <button
          type="button"
          onClick={() => onTriggerRun?.('generate_contract')}
          disabled={generatingContract}
          className="inline-flex items-center gap-1.5 rounded-[8px] border border-border bg-secondary px-3 py-1.5 text-[11.5px] font-medium text-foreground hover:bg-secondary/80 disabled:opacity-60"
        >
          {generatingContract ? <Loader2 className="size-3.5 animate-spin" /> : <ShieldCheck className="size-3.5 text-status-green" />}
          {generatingContract
            ? '正在生成委托代理合同…'
            : contractResult?.filename
              ? `已生成：${contractResult.filename}`
              : '自动生成委托代理合同（填入当事人 + 18,000+10%）'}
        </button>

        <button
          type="button"
          onClick={() => onTriggerRun?.('oa_filing')}
          disabled={running}
          className={cn(
            'inline-flex items-center gap-1.5 rounded-[8px] px-3 py-1.5 text-[11.5px] font-medium',
            !done ? 'bg-foreground text-background hover:opacity-90' : 'bg-status-green-bg text-status-green',
          )}
        >
          {running ? <Loader2 className="size-3.5 animate-spin" /> : <Play className="size-3" />}
          {running ? 'BOT 正在 OA 立案…' : done ? `OA 已立项 · 案号 ${caseNumber}` : '派 BOT 去律所 OA 立案'}
        </button>

        <a
          href="/projects?oaBot=1"
          className="ml-auto inline-flex items-center gap-1 text-[11.5px] font-medium text-foreground underline underline-offset-4"
        >
          查看每日 OA 案号回填机器人 <ExternalLink className="size-3" />
        </a>
      </div>

      <RunFallbackBanner result={contractResult} />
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
      status: '已生成 · 待用印',
      tone: 'bg-status-yellow-bg text-foreground border-status-yellow/40',
      metric: '所函.docx',
      lines: ['依据《委托代理合同》自动生成标准所函', '归位路径：2-案件材料 / 4-通用材料 / 1-授权委托材料', '用印规范：公章落款处 + 承办律师执业证号'],
    },
    {
      title: '到账扫描 · 邮箱',
      status: '高度匹配 0.95',
      tone: 'bg-status-green-bg text-status-green border-status-green/40',
      metric: `¥${PACK.project.fee.fixed.toLocaleString('zh-CN')}`,
      lines: ['银行到账通知自动解析付款人、金额与附言', '付款人精准命中委托人 + 金额匹配前期固定费', '入池待认领 → 律师一键确认才建收款台账'],
    },
    {
      title: '申请开票 · OA',
      status: 'GUID 秒开 OA',
      tone: 'bg-status-blue-bg text-status-blue border-status-blue/40',
      metric: 'FapiaoRequestReg.aspx',
      lines: ['已自动解析 oaGuid，点击即直开律所开票表单', '严格账实口径：电子发票回传识别后才记已开票', '无 guid 时自动降级 Playwright 辅助填报'],
    },
  ]
  return (
    <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
      {cards.map((c) => (
        <section key={c.title} className="flex flex-col rounded-[12px] border border-border bg-card p-4 shadow-xs">
          <div className="flex items-center gap-2">
            <span className="text-[13.5px] font-semibold text-foreground">{c.title}</span>
            <span className={cn('ml-auto rounded-full border px-2 py-0.5 text-[10.5px] font-semibold', c.tone)}>{c.status}</span>
          </div>
          <div className="mt-2.5 rounded-[8px] bg-secondary/60 px-3 py-2 font-mono text-[13px] font-semibold text-foreground">
            {c.metric}
          </div>
          <ul className="mt-3 space-y-1.5">
            {c.lines.map((l) => (
              <li key={l} className="flex items-start gap-1.5 text-[11.5px] leading-relaxed text-muted-foreground">
                <ShieldCheck className="mt-[3px] size-3.5 shrink-0 text-status-green" aria-hidden />
                <span>{l}</span>
              </li>
            ))}
          </ul>
        </section>
      ))}
      <div className="col-span-full flex items-center justify-between rounded-[10px] border border-border bg-card px-4 py-2.5 text-[12px] text-muted-foreground">
        <span>以上三项均已接入真实项目详情收费节与首页「待认领」工作台。</span>
        <a href={`/projects/${contractId}`} className="inline-flex items-center gap-1 font-medium text-foreground underline underline-offset-4">
          查看项目 #{contractId} 收费节 <ExternalLink className="size-3" />
        </a>
      </div>
    </div>
  )
}

function EvidenceBody({ ctx }: { ctx?: DemoContext }) {
  const packId = ctx?.pack_message_id
  return (
    <div className="flex flex-col gap-3">
      <SourceAnchor
        anchors={PACK.evidence.anchors}
        itemName={PACK.evidence.items.find((i) => i.no === PACK.evidence.anchors[0]?.itemNo)?.name ?? ''}
        purpose={PACK.evidence.items.find((i) => i.no === PACK.evidence.anchors[0]?.itemNo)?.purpose ?? ''}
      />
      {/* 这一帧只是「这句话落在原件哪一行」的展示；真页面里同一件事走的是右栏正文的双击
          （`SegmentRow.tsx:176`）→ 回原页并框出对应块。两句口径必须同源，否则现场
          说的和点的不是同一件事。 */}
      <div className="flex items-center justify-between gap-3 rounded-[10px] border border-border bg-card px-4 py-2.5 text-[12px] text-muted-foreground">
        <span>真页面里更直接：双击右栏正文的那一行，就回到原件那一页并框出对应块（产品到块级，不做印刷行号）。</span>
        {packId ? (
          <a
            href={`/material-prep/${packId}?demoAnchor=evidence&demoPage=33`}
            className="inline-flex shrink-0 items-center gap-1 font-medium text-foreground underline underline-offset-4"
          >
            在真阅读器里双击定位 <ExternalLink className="size-3" />
          </a>
        ) : null}
      </div>
    </div>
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
