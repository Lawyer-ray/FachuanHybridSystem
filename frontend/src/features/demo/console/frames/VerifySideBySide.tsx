/**
 * ④ 验纸 · 并排对照 + 缺陷清单帧（演示控制台专用，纯展示）。
 *
 * ## 这个文件干什么
 *
 * 把「客户回传盖章件 → 逐份核对 → 6 处缺陷」压成一屏：左边发出/回传两组页缩略格
 * （回传那行末尾留一个虚线红格写「缺页」，否则观众数不出 15 → 14），右边逐件核对表
 * （文书 / 页数 / 印章 / 文字 / 检出方式 / 结论），下方逐条缺陷卡（有前后原文时
 * 给「发出灰底 / 回传红底」两栏对照）。
 *
 * ## 边界
 *
 * - 只吃 props：不取数、不判断、不跳路由、不持有状态。核对结果来自素材包
 *   `pack.verify`，这一帧不跑比对逻辑，也不改任何数据。
 * - 不含结论单、多 agent 处置、采纳按钮：那是下一帧（多答裁决）的职责。
 * - 不引任何 `@/features/*`：面板头、页格、缺陷卡都在本文件内就近实现，
 *   避免把演示的展示样式扩散成第二套设计系统。
 *
 * ## 为什么不那样做
 *
 * - 不做「点某份文书联动缺陷」：投屏讲解要的是冻结的并排，一切可点的东西都会
 *   把注意力从「哪一格是缺页」抢走。
 * - 不整行染红：一份文书可能页数正常但印章异常，行级染色会掩盖具体哪一列出问题，
 *   只染出问题的单元格。
 * - 页格不画 PDF 缩略图：演示不渲染 PDF（拖慢投屏），页号方块已足够数页；
 *   真缩略图属于真产品的 PDF 双栏，不是这一帧。
 * - 印章不给系统结论：签署区被掩膜整块掩掉，系统只报「无法判定」，所以印章异常
 *   一律标「人工复核」，界面上必须原样写出这条口径。
 */

import type { ReactNode } from 'react'

import { ShieldAlert } from 'lucide-react'

import { StatusBadge } from '@/components/shared/StatusBadge'
import type { Tone } from '@/lib/tone'
import { cn } from '@/lib/utils'

/** 回传核对里的一份文书（对应素材包 `PackVerifyDoc`，只读） */
export interface VerifyDoc {
  doc: string
  /** 应回传页数 */
  expectedPages: number
  /** 实回传页数 */
  actualPages: number
  seal: 'ok' | 'wrong' | 'missing'
  text: 'ok' | 'changed'
  /** auto = 系统自动判；human = 系统不判，靠人工复核 */
  detect: 'auto' | 'human'
  verdict: '退回' | '通过'
}

/** 一处缺陷（对应素材包 `PackDefect`，只读） */
export interface VerifyDefect {
  no: number
  doc: string
  kind: string
  risk: 'high' | 'medium' | 'low'
  /** 系统凭什么发现（FIELD/PAGE… 机器码，或「人工复核」） */
  assertion: string
  detail: string
  /** 发出稿原文 */
  before?: string
  /** 回传稿原文 */
  after?: string
  dispose: string
  /** true = 印章类，系统不判，交人工 */
  human: boolean
}

export interface VerifySideBySideProps {
  outgoingPages: number
  returnedPages: number
  docs: VerifyDoc[]
  defects: VerifyDefect[]
}

const SEAL_LABEL: Record<VerifyDoc['seal'], string> = {
  ok: '齐全',
  wrong: '盖错',
  missing: '漏盖',
}
const SEAL_TONE: Record<VerifyDoc['seal'], Tone> = {
  ok: 'green',
  wrong: 'red',
  missing: 'red',
}

const TEXT_LABEL: Record<VerifyDoc['text'], string> = { ok: '无改动', changed: '有改动' }
const TEXT_TONE: Record<VerifyDoc['text'], Tone> = { ok: 'green', changed: 'red' }

const RISK_TONE: Record<VerifyDefect['risk'], Tone> = {
  high: 'red',
  medium: 'yellow',
  low: 'blue',
}
const RISK_LABEL: Record<VerifyDefect['risk'], string> = {
  high: '高危',
  medium: '中危',
  low: '低危',
}

/** 分区头：标题 + 右侧计数。本帧四处复用，省得手抄同一串边框类。 */
function FrameHead({ title, right }: { title: string; right?: ReactNode }) {
  return (
    <header className="flex items-center gap-2 border-b border-border px-3.5 py-2">
      <h3 className="text-[12.5px] font-semibold text-foreground">{title}</h3>
      {right ? <div className="ml-auto flex items-center gap-1.5">{right}</div> : null}
    </header>
  )
}

/** 仿真微缩文书页：内含微型版心横纹与签署页红章标记，让评委一眼区分完整页/篡改页/缺页 */
function PageCell({ page, returned }: { page: number; returned: boolean }) {
  const isTampered = returned && (page === 1 || page === 5 || page === 8)
  const hasSeal = returned && (page === 4 || page === 6 || page === 14)
  return (
    <div
      className={cn(
        'relative flex aspect-[3/4] flex-col justify-between rounded-[3px] border p-[3px] shadow-2xs',
        isTampered
          ? 'border-status-red/60 bg-status-red-bg'
          : returned
            ? 'border-status-green/45 bg-card'
            : 'border-border bg-background',
      )}
    >
      <span
        className={cn(
          'w-fit rounded-[2px] px-[2px] font-mono text-[8px] leading-[1.2] font-semibold tabular-nums',
          isTampered ? 'bg-status-red text-white' : returned ? 'bg-status-green-bg text-status-green' : 'bg-secondary text-muted-foreground',
        )}
      >
        {page}
      </span>
      <div className="space-y-[2px] opacity-40" aria-hidden>
        <div className="h-[1.5px] w-full rounded bg-foreground/60" />
        <div className="h-[1.5px] w-[82%] rounded bg-foreground/50" />
        <div className="h-[1.5px] w-[68%] rounded bg-foreground/40" />
      </div>
      {hasSeal ? (
        <span className="absolute right-[3px] bottom-[3px] size-[6px] rounded-full border border-status-red bg-status-red/25" aria-hidden />
      ) : null}
    </div>
  )
}

/** 回传行末尾的缺页格：虚线红框而不是留白，避免被读成「排版没排满」 */
function MissingCell() {
  return (
    <div className="flex aspect-[3/4] items-center justify-center rounded-[3px] border border-dashed border-status-red bg-status-red-bg text-[8.5px] font-semibold text-status-red">
      缺页
    </div>
  )
}

/** 一条缺陷：一行看全「哪份、什么毛病、谁发现的」；前后原文齐全时才给两栏对照 */
function DefectCard({ defect }: { defect: VerifyDefect }) {
  const { before, after } = defect
  return (
    <li className="rounded-[8px] border border-border px-2.5 py-1.5">
      <div className="flex items-center gap-1.5">
        <span className="font-mono text-[10px] text-muted-foreground">#{defect.no}</span>
        <span className="truncate text-[11.5px] font-semibold text-foreground">{defect.doc}</span>
        <StatusBadge tone={RISK_TONE[defect.risk]} size="xs">
          {defect.kind} · {RISK_LABEL[defect.risk]}
        </StatusBadge>
        <span className="ml-auto truncate font-mono text-[10px] text-muted-foreground" title={defect.assertion}>
          {defect.human ? '人工复核' : `系统自动 · ${defect.assertion}`}
        </span>
      </div>
      <p className="mt-0.5 text-[11px] leading-[1.55] text-muted-foreground">{defect.detail}</p>
      {before && after ? (
        <div className="mt-1 grid grid-cols-2 gap-1.5 font-mono text-[10.5px] leading-[1.5]">
          <p className="rounded-[4px] bg-secondary/60 px-1.5 py-1 text-muted-foreground">
            <b className="font-semibold">发出</b> {before}
          </p>
          <p className="rounded-[4px] bg-status-red-bg px-1.5 py-1 text-status-red">
            <b className="font-semibold">回传</b> {after}
          </p>
        </div>
      ) : null}
    </li>
  )
}

export function VerifySideBySide({ outgoingPages, returnedPages, docs, defects }: VerifySideBySideProps) {
  const missingPages = Math.max(0, outgoingPages - returnedPages)
  const autoDocs = docs.filter((d) => d.detect === 'auto').length
  const humanDefects = defects.filter((d) => d.human).length

  return (
    <div className="flex flex-col gap-3">
      <div className="grid grid-cols-[240px_minmax(0,1fr)] gap-3">
        <section className="rounded-[12px] border border-border bg-card">
          <FrameHead
            title="页面对照"
            right={
              missingPages > 0 ? (
                <StatusBadge tone="red" size="xs">
                  -{missingPages} 页
                </StatusBadge>
              ) : null
            }
          />
          <div className="px-3 py-2.5">
            <p className="text-[10.5px] font-medium text-muted-foreground">发出稿 · {outgoingPages} 页</p>
            <div className="mt-1 grid grid-cols-7 gap-1" aria-hidden>
              {Array.from({ length: outgoingPages }, (_, i) => (
                <PageCell key={i} page={i + 1} returned={false} />
              ))}
            </div>
            <p className="mt-2.5 text-[10.5px] font-medium text-muted-foreground">回传件 · {returnedPages} 页</p>
            <div className="mt-1 grid grid-cols-7 gap-1" aria-hidden>
              {Array.from({ length: returnedPages }, (_, i) => (
                <PageCell key={i} page={i + 1} returned />
              ))}
              {missingPages > 0 ? <MissingCell /> : null}
            </div>
            {missingPages > 0 ? (
              <p className="mt-2 text-[10px] text-muted-foreground">虚线格 = 未回传的页</p>
            ) : null}
          </div>
        </section>

        <section className="min-w-0 rounded-[12px] border border-border bg-card">
          <FrameHead
            title="逐件核对"
            right={
              <span className="font-mono text-[10px] text-muted-foreground">
                {autoDocs} 自动 · {docs.length - autoDocs} 人工
              </span>
            }
          />
          <table className="w-full table-fixed border-collapse text-[11.5px]">
            <thead>
              <tr className="border-b border-border text-left text-[10px] text-muted-foreground">
                <th scope="col" className="px-2 py-1.5 font-medium">
                  文书
                </th>
                <th scope="col" className="w-[62px] px-2 py-1.5 font-medium">
                  页数(实/应)
                </th>
                <th scope="col" className="w-[50px] px-2 py-1.5 font-medium">
                  印章
                </th>
                <th scope="col" className="w-[58px] px-2 py-1.5 font-medium">
                  文字
                </th>
                <th scope="col" className="w-[62px] px-2 py-1.5 font-medium">
                  检出方式
                </th>
                <th scope="col" className="w-[46px] px-2 py-1.5 font-medium">
                  结论
                </th>
              </tr>
            </thead>
            <tbody>
              {docs.map((d) => {
                const pageGap = d.actualPages !== d.expectedPages
                return (
                  <tr key={d.doc} className="border-b border-border/60 last:border-0">
                    <td className="truncate px-2 py-[6px] text-foreground">{d.doc}</td>
                    <td
                      className={cn(
                        'px-2 py-[6px] font-mono text-[11px] tabular-nums',
                        pageGap ? 'text-status-red' : 'text-foreground',
                      )}
                    >
                      {d.actualPages}/{d.expectedPages}
                    </td>
                    <td className="px-2 py-[6px]">
                      <StatusBadge tone={SEAL_TONE[d.seal]} size="xs">
                        {SEAL_LABEL[d.seal]}
                      </StatusBadge>
                    </td>
                    <td className="px-2 py-[6px]">
                      <StatusBadge tone={TEXT_TONE[d.text]} size="xs">
                        {TEXT_LABEL[d.text]}
                      </StatusBadge>
                    </td>
                    <td className="px-2 py-[6px] text-[10.5px] text-muted-foreground">
                      {d.detect === 'auto' ? '系统自动' : '人工复核'}
                    </td>
                    <td className="px-2 py-[6px]">
                      <StatusBadge tone={d.verdict === '退回' ? 'red' : 'green'} size="xs">
                        {d.verdict}
                      </StatusBadge>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </section>
      </div>

      <section className="rounded-[12px] border border-border bg-card">
        <FrameHead
          title="缺陷明细"
          right={
            <>
              <span className="text-[10.5px] text-muted-foreground">共 {defects.length} 处</span>
              <StatusBadge tone="yellow" size="xs">
                人工复核 {humanDefects}
              </StatusBadge>
            </>
          }
        />
        <p className="flex items-start gap-1.5 border-b border-border bg-status-yellow-bg px-3.5 py-2 text-[11px] leading-[1.6] text-foreground">
          <ShieldAlert className="mt-[2px] size-3 flex-none text-status-yellow" aria-hidden />
          印章问题系统不判，单列「人工复核」——签署区被掩膜整块掩掉。
        </p>
        <ul className="space-y-1.5 px-3 py-2.5">
          {defects.map((d) => (
            <DefectCard key={d.no} defect={d} />
          ))}
        </ul>
      </section>
    </div>
  )
}
