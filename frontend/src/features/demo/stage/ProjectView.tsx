/**
 * 律师视角 · 顾问项目页：**复用真实非诉详情页的展示件**
 *
 * - `DetailHeader` / `NonLitTermBar` / `AdvisorWorkbench` / `ServiceItemStream`
 *   从 workbench 桶的 lazy 出口取（静态导出会把整页拖进首屏）。
 *
 * 关键：**材料卡不在 Suspense 里面**。演示第 3 幕切到律师视角后要立刻能点到
 * `material-card`；如果整页都包在 Suspense 里，lazy chunk 没到时目标不存在，
 * 引擎会误报「演示目标不存在」。所以只有那 4 个真实组件各自 Suspense。
 *
 * `readOnly` 用于客户法务视角：同一个项目页，但隐藏「打开复审台」，只给看。
 */

import { Suspense } from 'react'

import { FileText } from 'lucide-react'

import { LoadingBlock } from '@/components/shared/AsyncState'
import {
  ActionButton,
  AdvisorWorkbenchLazy,
  Card,
  DetailHeaderLazy,
  KV,
  NonLitTermBarLazy,
  Pill,
  RailSection,
  ServiceItemStreamLazy,
} from '@/features/workbench'

import { CLIENT_NAME, CONTRACT_NAME, DEMO_DEAL, DEMO_SERVICE_ITEMS } from '../fixtures'
import type { ActivityFixture, RevisionFixture } from '../types'
import { DEMO_TARGETS as T } from '../types'

function todayStr(): string {
  const n = new Date()
  return `${n.getFullYear()}-${String(n.getMonth() + 1).padStart(2, '0')}-${String(n.getDate()).padStart(2, '0')}`
}

export type AiState = 'waiting' | 'running' | 'done'

/** 严重度 → 文案标签：与复审台 `RevisionList` 的「N 高 / N 中 / N 低」同口径，0 档不显示 */
const SEVERITY_LABELS: [RevisionFixture['severity'], string][] = [
  ['high', '高风险'],
  ['medium', '中风险'],
  ['low', '低风险'],
]

export function ProjectView({
  note,
  aiState,
  findings,
  onStartReview,
  activity,
  readOnly = false,
  onBack,
}: {
  note: string
  aiState: AiState
  /** AI 初审的建议：条数与严重度分布都由它算出（不写死数字，避免与 fixture 漂移） */
  findings: RevisionFixture[]
  onStartReview: () => void
  activity: ActivityFixture[]
  /** 客户法务视角：只读，不出现「打开复审台」 */
  readOnly?: boolean
  onBack?: () => void
}) {
  const today = todayStr()
  const breakdown = SEVERITY_LABELS.filter(([sev]) => findings.some((f) => f.severity === sev))
    .map(([sev, label]) => `${label} ${findings.filter((f) => f.severity === sev).length}`)
    .join(' / ')
  return (
    <main className="app-page-enter @container mx-auto max-w-[1280px] px-[30px] pt-[26px] pb-20 min-[1400px]:max-w-[1400px] max-[680px]:px-3 max-[680px]:pt-4">
      {readOnly && (
        <div className="mb-3 flex items-center gap-2 rounded-card border border-status-blue/30 bg-status-blue-bg px-3 py-2 text-small text-status-blue">
          <span className="font-semibold">客户法务视角 · 只读</span>
          <span className="text-status-blue/80">你看到的是律师为你建的项目，材料、留言与进度都在这里。</span>
          {onBack && (
            <button type="button" onClick={onBack} className="ml-auto underline underline-offset-4 hover:text-status-blue">
              返回上传页
            </button>
          )}
        </div>
      )}

      <Suspense fallback={<div className="mb-4 h-[72px]" />}>
        <DetailHeaderLazy deal={DEMO_DEAL} onOpenActions={() => undefined} />
      </Suspense>

      <Suspense fallback={<div className="mb-[18px] h-[44px]" />}>
        <NonLitTermBarLazy
          from={DEMO_DEAL.from}
          to={DEMO_DEAL.to}
          today={today}
          isSpecial={false}
          tree={[]}
          serviceItems={DEMO_SERVICE_ITEMS}
        />
      </Suspense>

      <div className="grid items-start gap-[18px] @min-[1100px]:grid-cols-[minmax(0,1fr)_340px]">
        <div className="flex min-w-0 flex-col gap-[18px]">
          {/* 材料卡是演示的锚点：必须在 Suspense 外立即挂上 */}
          <div data-demo={T.materialCard}>
            <Card>
              <RailSection
                title="客户来稿 · 保安服务合同"
                action={
                  <Pill>
                    {aiState === 'done' ? `AI 初审完成 · ${findings.length} 条` : aiState === 'running' ? 'AI 初审中…' : '待审查'}
                  </Pill>
                }
              >
                <div className="flex items-start gap-3">
                  <span className="grid size-9 flex-none place-items-center rounded-card bg-status-blue/10 text-status-blue">
                    <FileText className="size-4" aria-hidden />
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-body font-[620]">{CONTRACT_NAME}</div>
                    <div className="mt-0.5 text-meta text-muted-foreground">客户法务 · 刚刚上传 · 中英双语 · 8 条</div>
                  </div>
                  {!readOnly && (
                    <span data-demo={T.startReview}>
                      <ActionButton dark onClick={onStartReview}>
                        {aiState === 'done' ? '打开复审台' : '查看 AI 初审'}
                      </ActionButton>
                    </span>
                  )}
                  {readOnly && <Pill>{aiState === 'done' ? '律师复审中' : 'AI 初审中'}</Pill>}
                </div>

                <blockquote className="mt-3 rounded-card border border-border-light bg-secondary/40 px-3 py-2 text-small leading-[1.7] text-secondary-foreground">
                  <span className="font-[620] text-foreground">客户留言：</span>
                  {note}
                </blockquote>

                {aiState === 'running' && (
                  <div className="mt-3 flex items-center gap-2 text-meta text-status-blue">
                    <span className="size-1.5 animate-pulse rounded-full bg-status-blue" />
                    AI 正在逐条比对合同与泰国法 playbook…
                  </div>
                )}
                {aiState === 'done' && (
                  <div className="mt-3 text-meta text-status-green-fg">
                    AI 初审完成：{findings.length} 条建议{breakdown && `（${breakdown}）`}，等待律师复审。
                  </div>
                )}
              </RailSection>
            </Card>
          </div>

          <div data-demo={T.advisor}>
            <Suspense fallback={<LoadingBlock text="正在加载顾问工作台…" />}>
              <AdvisorWorkbenchLazy deal={DEMO_DEAL} items={DEMO_SERVICE_ITEMS} today={today} />
            </Suspense>
          </div>

          <div data-demo={T.serviceStream}>
            <Suspense fallback={<LoadingBlock text="正在加载服务事项…" />}>
              <ServiceItemStreamLazy
                items={DEMO_SERVICE_ITEMS}
                note={`本服务期 ${DEMO_DEAL.from} 至 ${DEMO_DEAL.to} 内的服务事项与交付物`}
                onAdd={() => undefined}
              />
            </Suspense>
          </div>
        </div>

        <DemoRail activity={activity} />
      </div>
    </main>
  )
}

function DemoRail({ activity }: { activity: ActivityFixture[] }) {
  return (
    <div className="space-y-[18px]">
      <Card>
        <RailSection title="合同要素">
          <KV k="合同编号" v={DEMO_DEAL.no} kw={64} />
          <KV k="服务期" v={`${DEMO_DEAL.from} → ${DEMO_DEAL.to}`} kw={64} />
          <KV k="收费" v={DEMO_DEAL.amount ?? '—'} kw={64} />
          <KV k="类型" v="常年顾问 · 跨境" kw={64} />
        </RailSection>
        <RailSection title="当事人">
          <KV k="委托人" v={CLIENT_NAME} kw={64} />
          <KV k="相对方" v="曼谷某保安服务有限公司" kw={64} />
        </RailSection>
        <RailSection title="律师">
          {DEMO_DEAL.team.map((m) => (
            <KV key={m.name} k={m.primary ? '主办' : '协办'} v={m.name} kw={64} />
          ))}
        </RailSection>
        <RailSection title="客户来稿">
          <div className="text-small leading-[1.7] text-muted-foreground">
            客户法务通过上传链接提交 1 份合同，并留言说明项目背景；材料已自动归入本项目。
          </div>
        </RailSection>
        <RailSection title="协作动态">
          {activity.length === 0 ? (
            <p className="text-meta text-muted-foreground">还没有动作。</p>
          ) : (
            <ul className="space-y-1.5">
              {activity.map((a) => (
                <li key={a.id} className="flex items-baseline gap-2 text-meta text-muted-foreground">
                  <span className="text-micro text-muted-foreground/70 tabular-nums">{a.at}</span>
                  <span className="text-foreground">{a.text}</span>
                </li>
              ))}
            </ul>
          )}
        </RailSection>
      </Card>
    </div>
  )
}
