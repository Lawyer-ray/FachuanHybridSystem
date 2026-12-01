/**
 * 诉讼线演示控制台（真机演示的「讲解台」）。
 *
 * ## 它不是什么
 *
 * 它**不是**一套假的业务页面。每一站的主体都在真系统里：控制台只做三件事——
 *   1. 显示这一站的讲稿、预算与「去真页面」的直达按钮（真路由，新窗口打开，
 *      控制台不丢状态）；
 *   2. 承载 4 个产品里没有的展示帧（分段结果表 / 复核清单 / 行级锚点 / 并排对照）；
 *   3. 承载 3 个外部系统的 mock 落地页（OA / 一张网 / 微信）。
 *
 * ## 为什么用新窗口而不是同窗口跳转
 *
 * 真机演示时主持人要一边讲一边操作：控制台留在自己的窗口里，真页面在另一个窗口，
 * 讲完一站 Alt-Tab 回来切下一站，控制台的进度和讲稿不会丢。
 *
 * ## 数据
 *
 * 全部来自素材包 `HS_YJ_PACK`（法穿测试集 02-诉讼线）。换素材 = 换一个 pack 对象。
 */

import { useEffect, useState } from 'react'

import { ArrowUpRight, ExternalLink, Timer } from 'lucide-react'

import { cn } from '@/lib/utils'

import { STATIONS, TOTAL_SECONDS, type Station } from './stations'
import { HS_YJ_PACK } from './packs/hs-yj'
import { enableDemoMode } from './demo-mode'
import { SplitTable } from './frames/SplitTable'
import { ReviewList } from './frames/ReviewList'
import { SourceAnchor } from './frames/SourceAnchor'
import { VerifySideBySide } from './frames/VerifySideBySide'
import { OaSiteMock } from './mocks/OaSiteMock'
import { CourtPreviewMock } from './mocks/CourtPreviewMock'
import { WechatMock } from './mocks/WechatMock'

const PACK = HS_YJ_PACK

function mmss(sec: number): string {
  return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, '0')}`
}

export function DemoConsolePage() {
  const [index, setIndex] = useState(0)
  const [elapsed, setElapsed] = useState(0)

  // 进控制台即开启演示模式：遥控条会挂在 AppShell 上，跟着真页面走
  useEffect(() => {
    enableDemoMode()
  }, [])

  useEffect(() => {
    const t = window.setInterval(() => setElapsed((n) => n + 1), 1000)
    return () => window.clearInterval(t)
  }, [])

  const station = STATIONS[index]!

  return (
    <div className="min-h-screen bg-secondary/30 pb-10">
      <header className="border-b border-border bg-background">
        <div className="mx-auto flex w-[min(1360px,96vw)] items-center gap-3 py-2.5">
          <div className="grid size-7 place-items-center rounded-[7px] bg-foreground text-[11px] font-bold text-background">法</div>
          <div className="min-w-0">
            <div className="truncate text-[13.5px] font-semibold leading-tight">{PACK.title}</div>
            <div className="truncate text-[10.5px] leading-tight text-muted-foreground">
              {PACK.cause} · {PACK.court} · 标的 {PACK.amount.toLocaleString('zh-CN', { minimumFractionDigits: 2 })}
            </div>
          </div>
          <div className="ml-auto flex items-center gap-2 text-[11px] text-muted-foreground">
            <Timer className="size-3.5" />
            <span className={cn('tabular-nums', elapsed > TOTAL_SECONDS && 'text-status-yellow')}>
              {mmss(elapsed)} / {mmss(TOTAL_SECONDS)}
            </span>
            <a href="/demo-litigation/open-source.html" className="ml-2 inline-flex items-center gap-1 rounded-full border border-border px-2 py-0.5 hover:text-foreground">
              开源成果 <ArrowUpRight className="size-3" />
            </a>
          </div>
        </div>
      </header>

      <div className="mx-auto grid w-[min(1360px,96vw)] grid-cols-[210px_minmax(0,1fr)] gap-3 pt-3">
        {/* 站导航 */}
        <nav className="flex flex-col gap-0.5">
          {STATIONS.map((s, i) => (
            <button
              key={s.id}
              type="button"
              onClick={() => setIndex(i)}
              className={cn(
                'flex items-center gap-2 rounded-[7px] px-2 py-1.5 text-left text-[11.5px] transition-colors',
                i === index ? 'bg-foreground text-background' : 'text-muted-foreground hover:bg-card hover:text-foreground',
              )}
            >
              <span className="truncate font-medium">{s.label}</span>
              <span className={cn('ml-auto tabular-nums', i === index ? 'text-background/60' : 'text-muted-foreground/60')}>
                {s.seconds}s
              </span>
            </button>
          ))}
          <p className="mt-2 px-2 text-[10px] leading-relaxed text-muted-foreground">
            ← / → 切站 · 真页面另开窗口 · 演完按收尾页
          </p>
        </nav>

        {/* 站主体 */}
        <main className="min-w-0">
          <StationHead station={station} />
          {station.kind === 'skip' ? <SkipCard station={station} /> : <StationBody id={station.id} />}
        </main>
      </div>
    </div>
  )
}

function StationHead({ station }: { station: Station }) {
  return (
    <div className="mb-2 flex items-center gap-2 rounded-[10px] border border-border bg-card px-3 py-2">
      <span className="rounded-full bg-foreground px-2 py-[1px] text-[10.5px] font-semibold text-background">{station.label}</span>
      <span className="truncate text-[12px] text-muted-foreground">{station.caption}</span>
      {station.cue ? <span className="ml-auto hidden truncate text-[11.5px] text-foreground xl:block">「{station.cue}」</span> : null}
      {station.path ? (
        <a
          href={station.path}
          target="_blank"
          rel="noreferrer"
          className="ml-2 inline-flex shrink-0 items-center gap-1 rounded-full bg-foreground px-2.5 py-1 text-[11px] font-medium text-background hover:opacity-90"
        >
          打开真页面 <ExternalLink className="size-3" />
        </a>
      ) : null}
    </div>
  )
}

function SkipCard({ station }: { station: Station }) {
  return (
    <div className="grid h-[320px] place-items-center rounded-[12px] border border-border bg-card">
      <div className="text-center">
        <div className="text-[15px] font-medium">{station.caption}</div>
        <div className="mt-1 text-[11.5px] text-muted-foreground">时间跳板 · 一句话带过，直接切下一站</div>
      </div>
    </div>
  )
}

function StationBody({ id }: { id: string }) {
  if (id === 'prep') return <PrepBody />
  if (id === 'project') return <ProjectBody />
  if (id === 'backoffice') return <BackofficeBody />
  if (id === 'evidence') return <EvidenceBody />
  if (id === 'verify') return <VerifyBody />
  if (id === 'court') return <CourtBody />
  if (id === 'delivery') return <DeliveryBody />
  if (id === 'archive') return <ArchiveBody />
  return null
}

function PrepBody() {
  const [active, setActive] = useState<string | null>(PACK.prep.review[0]?.id ?? null)
  return (
    <div className="grid grid-cols-[minmax(0,1fr)_360px] gap-3">
      <section className="rounded-[12px] border border-border bg-card">
        <SectionTitle title="分段结果" note="产品里是一段段冒出来；演示补一张能一眼扫完的表" />
        <SplitTable rows={PACK.prep.segments} totalPages={PACK.prep.totalPages} />
      </section>
      <div className="flex flex-col gap-3">
        <section className="rounded-[12px] border border-border bg-card">
          <SectionTitle title="复核清单" note="ReviewItem 数据齐、产品没组件 → 这一帧是新增" />
          {/* pack 里的 detail 是可选（有些信号只有标题），ReviewList 要求必有 → 在这里归一 */}
          <ReviewList
            items={PACK.prep.review.map((r) => ({ ...r, detail: r.detail ?? r.title }))}
            activeId={active}
            onPick={setActive}
          />
        </section>
        <section className="rounded-[12px] border border-border bg-card p-3">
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

function ProjectBody() {
  return (
    <div className="grid grid-cols-[minmax(0,1fr)_340px] gap-3">
      <section className="rounded-[12px] border border-border bg-card">
        <SectionTitle title="建案要素（12 项，逐项可回溯）" note="真页面：首页「新建项目」→ 富表单已接线（利冲 / AI 起草收费条款 / 建项目）" />
        <div className="max-h-[420px] overflow-y-auto px-3 py-2">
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
  )
}

function BackofficeBody() {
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
      lines: [`已解析 oaGuid，秒开 FapiaoRequestReg.aspx`, '开票成功后不改缓存：票要回传识别才算已开票', '无 guid 才降级服务端 Playwright（较慢）'],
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
              <li key={l} className="text-[10.5px] leading-relaxed text-muted-foreground">
                {l}
              </li>
            ))}
          </ul>
        </section>
      ))}
      <p className="col-span-3 text-[10.5px] text-muted-foreground">
        这一站的真页面在 <span className="font-mono">/projects/{PACK.id === 'hs-yj' ? '1' : '1'}</span> 的收费节与「办理」抽屉；三个动作都走真接口，只是落地页是外部系统。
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

function VerifyBody() {
  return (
    <div className="flex flex-col gap-3">
      <VerifySideBySide
        outgoingPages={PACK.verify.outgoingPages}
        returnedPages={PACK.verify.returnedPages}
        docs={PACK.verify.docs}
        defects={PACK.verify.defects}
      />
      <section className="rounded-[12px] border border-border bg-card p-3">
        <SectionTitle title="多答裁决（打分只做参考）" note={PACK.adjudication.headline} />
        <div className="grid grid-cols-4 gap-2">
          {PACK.adjudication.lanes.map((l) => (
            <div key={l.lane} className="rounded-[8px] border border-border px-2 py-1.5">
              <div className="flex items-center gap-1">
                <span className="grid size-4 place-items-center rounded bg-foreground text-[9px] font-bold text-background">{l.lane}</span>
                <span className="truncate text-[10.5px] font-medium">{l.agent}</span>
                <span className="ml-auto font-mono text-[9px] text-muted-foreground">{Math.round((l.score ?? 0) * 3)}/3</span>
              </div>
              <p className="mt-1 line-clamp-3 text-[10px] leading-relaxed text-muted-foreground">{l.answer}</p>
            </div>
          ))}
        </div>
        <p className="mt-2 text-[10.5px] leading-relaxed text-foreground/80">综合：{PACK.adjudication.synthesis}</p>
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

function DeliveryBody() {
  return (
    <div className="grid grid-cols-[minmax(0,1fr)_400px] gap-3">
      <section className="rounded-[12px] border border-border bg-card p-3">
        <SectionTitle title="两个入口，一条流水线" note="一张网收件箱与法院短信最终都进 CourtSMS；同一送达跨来源只处理一次" />
        <div className="mt-1 grid grid-cols-2 gap-2">
          <div className="rounded-[8px] border border-border px-2 py-1.5">
            <div className="text-[11px] font-medium">一张网收件箱</div>
            <p className="mt-0.5 text-[10px] text-muted-foreground">插件定时抓取 → 收件箱 → 自动桥接</p>
            <p className="mt-1 text-[10px] text-foreground">四步：解析材料 → 匹配案件 → 重命名归档 → 发送通知</p>
          </div>
          <div className="rounded-[8px] border border-border px-2 py-1.5">
            <div className="text-[11px] font-medium">法院短信 12368</div>
            <p className="mt-0.5 text-[10px] text-muted-foreground">短信转发器 → POST /court-sms</p>
            <p className="mt-1 text-[10px] text-foreground">五步：解析短信 → 下载文书 → 匹配 → 重命名 → 通知</p>
          </div>
        </div>
        <div className="mt-2 rounded-[8px] border border-dashed border-border px-2 py-1.5 text-[10px] leading-relaxed text-muted-foreground">
          幂等三级：inbox_message_id → delivery_event_id（跨来源同一条送达只处理一次）→ delivery_event_key 内容查重。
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

function ArchiveBody() {
  const done = PACK.archive.items.filter((i) => i.done).length
  return (
    <div className="grid grid-cols-[300px_minmax(0,1fr)] gap-3">
      <section className="rounded-[12px] border border-border bg-card p-3">
        <div className="text-[10.5px] font-medium uppercase tracking-[0.06em] text-muted-foreground">归档产物</div>
        <ul className="mt-1.5 space-y-1">
          {PACK.archive.products.map((p) => (
            <li key={p.name} className="flex items-center gap-1.5 text-[11px]">
              <span className="font-mono text-[10.5px]">{p.name}</span>
              <span className="ml-auto font-mono text-[9.5px] text-muted-foreground">{p.pages} 页</span>
            </li>
          ))}
        </ul>
        <p className="mt-2 text-[10px] leading-relaxed text-muted-foreground">真页面：项目详情 → 归档工作台（checklist → 同步材料 → 生成 → 停在 confirm）</p>
      </section>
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

// OaSiteMock 在 ② 的「派 BOT」语境里用；控制台先保留入口，真页面另有展示
export function BackofficeOaPreview() {
  return (
    <OaSiteMock
      site={PACK.oa.site}
      stages={PACK.oa.stages}
      log={PACK.oa.log.map((l) => ({ stage: l.stage, message: l.message, ms: l.ms, ok: l.ok }))}
      caseNumber={PACK.oa.caseNumber}
      running={false}
      done
    />
  )
}
