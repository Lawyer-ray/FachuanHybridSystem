/**
 * 律师视角 · 顾问项目页：**复用真实非诉详情页的展示件**
 *
 * - `DetailHeader`（页头 + 面包屑 + 合同 meta）
 * - `NonLitTermBar`（服务期轴 + 服务事项刻度）
 * - `AdvisorWorkbench`（顾问工作台：剩余/事项/交付率/续签）
 * - `ServiceItemStream`（服务事项流）
 *
 * 数据换成演示 fixture，组件、版式、文案全部是真的；右栏因为真实 `DetailRail`
 * 会拉发票接口，这里用同一套 `Card/RailSection/KV` 原语拼一份只读事实卡。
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
import type { ActivityFixture } from '../types'
import { DEMO_TARGETS as T } from '../types'

function todayStr(): string {
  const n = new Date()
  return `${n.getFullYear()}-${String(n.getMonth() + 1).padStart(2, '0')}-${String(n.getDate()).padStart(2, '0')}`
}

export type AiState = 'waiting' | 'running' | 'done'

export function ProjectView({
  note,
  aiState,
  findingsCount,
  onStartReview,
  activity,
}: {
  note: string
  aiState: AiState
  findingsCount: number
  onStartReview: () => void
  activity: ActivityFixture[]
}) {
  const today = todayStr()
  return (
    <Suspense fallback={<LoadingBlock text="正在加载项目页…" className="min-h-screen" />}>
      <main className="app-page-enter @container mx-auto max-w-[1280px] px-[30px] pt-[26px] pb-20 min-[1400px]:max-w-[1400px] max-[680px]:px-3 max-[680px]:pt-4">
        <DetailHeaderLazy deal={DEMO_DEAL} onOpenActions={() => undefined} />

        <NonLitTermBarLazy
        from={DEMO_DEAL.from}
        to={DEMO_DEAL.to}
        today={today}
        isSpecial={false}
        tree={[]}
        serviceItems={DEMO_SERVICE_ITEMS}
      />

      <div className="grid items-start gap-[18px] @min-[1100px]:grid-cols-[minmax(0,1fr)_340px]">
        <div className="flex min-w-0 flex-col gap-[18px]">
          <div data-demo={T.materialCard}>
            <Card>
              <RailSection
                title="客户来稿 · 保安服务合同"
                action={<Pill>{aiState === 'done' ? `AI 初审完成 · ${findingsCount} 条` : aiState === 'running' ? 'AI 初审中…' : '待审查'}</Pill>}
              >
                <div className="flex items-start gap-3">
                  <span className="grid size-9 flex-none place-items-center rounded-[8px] bg-status-blue/10 text-status-blue">
                    <FileText className="size-4" aria-hidden />
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-[13px] font-[620]">{CONTRACT_NAME}</div>
                    <div className="mt-0.5 text-[11px] text-muted-foreground">客户法务 · 刚刚上传 · 中英双语 · 8 条</div>
                  </div>
                  <span data-demo={T.startReview}>
                    <ActionButton dark onClick={onStartReview}>
                      {aiState === 'done' ? '打开复审台' : '查看 AI 初审'}
                    </ActionButton>
                  </span>
                </div>

                <blockquote className="mt-3 rounded-[8px] border border-border-light bg-secondary/40 px-3 py-2 text-[12px] leading-[1.7] text-secondary-foreground">
                  <span className="font-[620] text-foreground">客户留言：</span>
                  {note}
                </blockquote>

                {aiState === 'running' && (
                  <div className="mt-3 flex items-center gap-2 text-[11.5px] text-status-blue">
                    <span className="size-1.5 animate-pulse rounded-full bg-status-blue" />
                    AI 正在逐条比对合同与泰国法 playbook…
                  </div>
                )}
                {aiState === 'done' && (
                  <div className="mt-3 text-[11.5px] text-status-green">
                    AI 初审完成：{findingsCount} 条建议（高风险 1 / 中 1 / 低 1），等待律师复审。
                  </div>
                )}
              </RailSection>
            </Card>
          </div>

          <div data-demo={T.advisor}>
            <AdvisorWorkbenchLazy deal={DEMO_DEAL} items={DEMO_SERVICE_ITEMS} today={today} />
          </div>

          <div data-demo={T.serviceStream}>
            <ServiceItemStreamLazy
              items={DEMO_SERVICE_ITEMS}
              note={`本服务期 ${DEMO_DEAL.from} 至 ${DEMO_DEAL.to} 内的服务事项与交付物`}
              onAdd={() => undefined}
            />
          </div>
        </div>

          <DemoRail activity={activity} />
        </div>
      </main>
    </Suspense>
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
          <div className="text-[12px] leading-[1.7] text-muted-foreground">
            客户法务通过上传链接提交 1 份合同，并留言说明项目背景；材料已自动归入本项目。
          </div>
        </RailSection>
        <RailSection title="协作动态">
          {activity.length === 0 ? (
            <p className="text-[11.5px] text-muted-foreground">还没有动作。</p>
          ) : (
            <ul className="space-y-1.5">
              {activity.map((a) => (
                <li key={a.id} className="flex items-baseline gap-2 text-[11.5px] text-muted-foreground">
                  <span className="tabular-nums text-[10.5px] text-muted-foreground/70">{a.at}</span>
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
