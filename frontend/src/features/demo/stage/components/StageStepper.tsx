import { cn } from '@/lib/utils'

import { DEMO_TARGETS, type ProjectFixture } from '../../types'

type StageStep = ProjectFixture['stageSteps'][number]

/** 圆点沿用设计系统的「完成=灰实心 / 当前=黑空心 / 未到=虚线圈」三态，不另造一套色 */
const DOT_CLS: Record<StageStep['state'], string> = {
  done: 'size-[11px] rounded-full bg-muted-foreground/60',
  current: 'size-[11px] rounded-full border-[2.5px] border-foreground',
  todo: 'size-[11px] rounded-full border-[1.5px] border-dashed border-border',
}

const LABEL_CLS: Record<StageStep['state'], string> = {
  done: 'font-medium text-muted-foreground',
  current: 'font-semibold text-foreground',
  todo: 'font-medium text-muted-foreground/70',
}

/**
 * 竖向步骤条：立项 → 来稿 → 协作 → 核验 → 定稿 → 交付（6 步）。
 *
 * 步骤文案与 done/current/todo 由 `ProjectFixture.stageSteps` 给，组件不自己算
 * 进度——演到第几幕是剧本的事，步骤条只负责把「到哪了」画清楚。
 */
export function StageStepper({ steps }: { steps: ProjectFixture['stageSteps'] }) {
  return (
    <ol data-demo={DEMO_TARGETS.stepList} className="flex flex-col">
      {steps.map((step, index) => (
        <li key={step.key} className="flex gap-2.5">
          <span className="flex w-[11px] flex-none flex-col items-center">
            <span className={DOT_CLS[step.state]} aria-hidden />
            {index < steps.length - 1 && <span className="mt-1 w-px flex-1 bg-border" aria-hidden />}
          </span>
          <span
            className={cn(
              'min-w-0 text-[12.5px] leading-[1.4]',
              index < steps.length - 1 && 'pb-3.5',
              LABEL_CLS[step.state],
            )}
          >
            {step.label}
            {step.state === 'current' && (
              <span className="ml-1.5 text-[10px] font-medium text-muted-foreground">当前</span>
            )}
          </span>
        </li>
      ))}
    </ol>
  )
}
