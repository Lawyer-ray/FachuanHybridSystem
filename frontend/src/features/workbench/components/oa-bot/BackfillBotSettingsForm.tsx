import { useId } from 'react'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { FAILURE_STOP_THRESHOLD, type IntervalPreset } from '../../utils/backfill-bot'

/** 启用开关：`components/ui` 里没有 Switch，用原生 button + `aria-pressed`（读屏能听到开关状态） */
function EnableSwitch({ on, disabled, onToggle }: { on: boolean; disabled: boolean; onToggle: () => void }) {
  return (
    <div className="flex items-center justify-between">
      <span className="text-small text-muted-foreground">{on ? '已启用' : '已停用'}</span>
      <button
        type="button"
        aria-label="启用 OA 案号回填机器人"
        aria-pressed={on}
        disabled={disabled}
        onClick={onToggle}
        className={
          'inline-flex h-[22px] w-[38px] flex-none items-center rounded-full border px-[2px] transition-colors disabled:opacity-50 ' +
          (on ? 'justify-end border-foreground bg-foreground' : 'justify-start border-input bg-secondary')
        }
      >
        <span className="size-[16px] rounded-full bg-background shadow-sm" />
      </button>
    </div>
  )
}

/**
 * 已配置状态下的设置区：**开没开 / 从哪个时间点开始扫 / 多久扫一次**，外加两个写操作按钮。
 *
 * 版面是三段固定结构，别往中间塞东西：
 * ① 开关独占一行（`justify-between`，文字左、开关右，对齐整张弹窗的右边界）；
 * ② 两列等宽网格 + `items-start`——两个标签同一基线、两个控件同一高度。
 *   之前是 `items-end` + 左列多一行提示，导致两列底部对齐、标签被顶成高低不平；
 *   提示继续留在输入框下面（不并进 label，否则读屏与 `getByLabelText` 的标签文字会被污染）：
 * ③ 按钮自占一行，不挂在网格尾巴上。
 *
 * 红条（连续失败被后端自动停用）紧挨开关：它回答的正是「开关为什么自己变灰了」。
 * 「上次结果 / 本轮进度」是另一件事，在 `BackfillBotSummary`。
 * 本组件只管展示与受控取值，读写与轮询都在容器 `OaBackfillBotPanel` 里。
 */
export interface BackfillBotSettingsFormProps {
  /** 已启用：开关的 `aria-pressed` 与左侧文案都读它 */
  isEnabled: boolean
  /** 任一写操作在飞：开关与「保存设置」一起禁用 */
  saving: boolean
  /** 连续失败次数；达到阈值就出红条 */
  consecutiveFailures: number
  /** 后端给的自动停用原因（可能为空串，空则不出第二行） */
  disabledReason: string
  /** 时间起点草稿（`<input type="date">` 的原生值） */
  watchSince: string
  onWatchSinceChange: (value: string) => void
  /** 频率草稿（分钟数） */
  intervalMinutes: number
  onIntervalMinutesChange: (value: number) => void
  intervalOptions: IntervalPreset[]
  /** 草稿与服务器状态不同才允许保存 */
  scheduleDirty: boolean
  onToggleEnabled: () => void
  onSave: () => void
  /** 手动触发在飞或正有一轮在跑：不能再起一轮 */
  runBusy: boolean
  onRunNow: () => void
}

export function BackfillBotSettingsForm({
  isEnabled,
  saving,
  consecutiveFailures,
  disabledReason,
  watchSince,
  onWatchSinceChange,
  intervalMinutes,
  onIntervalMinutesChange,
  intervalOptions,
  scheduleDirty,
  onToggleEnabled,
  onSave,
  runBusy,
  onRunNow,
}: BackfillBotSettingsFormProps) {
  const sinceId = useId()
  const sinceHintId = useId()
  const freqId = useId()

  return (
    <>
      <EnableSwitch on={isEnabled} disabled={saving} onToggle={onToggleEnabled} />

      {consecutiveFailures >= FAILURE_STOP_THRESHOLD ? (
        <div
          role="alert"
          className="rounded-card border border-status-red/40 bg-status-red-bg px-2.5 py-2 text-small text-status-red-fg"
        >
          <div className="font-medium">连续失败已自动停用，请检查 OA 登录状态</div>
          {disabledReason ? <div className="mt-0.5 opacity-80">{disabledReason}</div> : null}
        </div>
      ) : null}

      <div className="grid grid-cols-2 items-start gap-x-3">
        <div className="flex flex-col gap-1">
          <label htmlFor={sinceId} className="text-small font-medium">
            时间起点
          </label>
          <Input
            id={sinceId}
            type="date"
            value={watchSince}
            aria-describedby={sinceHintId}
            onChange={(e) => onWatchSinceChange(e.target.value)}
            className="h-8 w-full text-small"
          />
          <span id={sinceHintId} className="text-meta text-muted-foreground">
            此前的项目不扫
          </span>
        </div>

        <div className="flex flex-col gap-1">
          <label htmlFor={freqId} className="text-small font-medium">
            扫描频率
          </label>
          <select
            id={freqId}
            value={String(intervalMinutes)}
            onChange={(e) => onIntervalMinutesChange(Number(e.target.value))}
            className="h-8 w-full rounded-card border border-input bg-background px-2 text-small outline-none focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px]"
          >
            {intervalOptions.map((o) => (
              <option key={o.minutes} value={String(o.minutes)}>
                {o.label}
              </option>
            ))}
          </select>
        </div>
      </div>

      <div className="flex items-center gap-2">
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={!scheduleDirty || saving}
          aria-busy={saving}
          onClick={onSave}
        >
          保存设置
        </Button>
        <Button type="button" size="sm" disabled={runBusy} aria-busy={runBusy} onClick={onRunNow}>
          立即跑一次
        </Button>
      </div>
    </>
  )
}
