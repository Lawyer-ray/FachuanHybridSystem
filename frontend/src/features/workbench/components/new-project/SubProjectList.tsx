import { useState } from 'react'
import { Plus, X } from 'lucide-react'

import { isLitigationType } from '@/lib/case-type'

import { Input } from '@/components/ui/input'

import { stageOptionsFor } from '../../contract-enums'

/**
 * 「子项目」编辑器：一个委托下的多个**案件**（= 后端 `Case`）。
 *
 * ═══ 为什么只在诉讼类出现 ═══
 * 子项目就是后端的案件（`POST /cases/cases/full`）。非诉类（`special` / `advisor`）没有案件：
 * 它们的「子项目」是合同文件夹里的 `3-办案/2026.04.27-草拟付款确认书/` 目录，由文件树
 * 认出来（见 `deal-detail/service-items.ts` 抬头那段「为什么不另建一张表」）。给非诉摆一个
 * 「子项目」表单，是让律师把同一件事录两遍，还会建出一批非诉工作台上永远看不见的案件。
 *
 * ═══ 字段为什么是这四个 ═══
 * 严格对着 `CaseCreateFull` 能落的字段，不多造：
 * - 名称 → `case.name`
 * - 案由 → `case.cause_of_action`（留空则继承项目级解析出的案由）
 * - 阶段 → `case.current_stage`，**只列该案型合法阶段**；`intl` 没有阶段，这一格整列不出现
 * - 法院 → `supervising_authorities[0].name`（只有 `cases/full` 能带，`contracts/full` 的
 *   `cases[]` 是七键白名单，带不进去）
 *
 * 标的额同理可落，但这一排已经够密，留给项目页补——那是最常改的字段之一。
 */
export interface SubProjectDraft {
  name: string
  stage: string
  cause: string
  court: string
}

const emptySubProject = (): SubProjectDraft => ({ name: '', stage: '', cause: '', court: '' })

export interface SubProjectPayload {
  subProjects?: SubProjectDraft[]
  seriesCase?: boolean
}

/**
 * 自己管状态，只把「提交时要带什么」交出去（`onChange`）：调用方（对话框）因此不必
 * 为一个可选区块背 4 个 state 与一段派生逻辑。
 */
export function SubProjectList({
  caseType,
  onChange,
}: {
  caseType: string
  onChange: (payload: SubProjectPayload) => void
}) {
  const [enabled, setEnabled] = useState(false)
  const [items, setItems] = useState<SubProjectDraft[]>([])
  const [seriesCase, setSeriesCase] = useState(false)
  const stageOptions = stageOptionsFor(caseType)

  const emit = (nextItems: SubProjectDraft[], nextSeries: boolean, nextEnabled: boolean) => {
    const named = nextItems.filter((s) => s.name.trim().length > 0)
    // 空行只是点了「添加」没填，不交出无名子项目
    onChange(
      isLitigationType(caseType) && nextEnabled && named.length > 0
        ? { subProjects: named, ...(nextSeries && named.length >= 2 ? { seriesCase: true } : {}) }
        : {},
    )
  }

  const apply = (nextItems: SubProjectDraft[]) => {
    setItems(nextItems)
    emit(nextItems, seriesCase, enabled)
  }

  if (!isLitigationType(caseType)) {
    return (
      <p className="text-meta leading-[1.6] text-tertiary-foreground">
        非诉 / 常法项目不建案件：服务事项由合同文件夹识别，建好后在「3-办案」下新建「日期-事项」目录即可。
      </p>
    )
  }

  const patch = (index: number, key: keyof SubProjectDraft, value: string) => {
    apply(items.map((item, i) => (i === index ? { ...item, [key]: value } : item)))
  }

  return (
    <div className="flex flex-col gap-2 rounded-card border border-border-subtle bg-surface-sunken px-3 py-2.5">
      <label className="flex cursor-pointer items-center gap-2 text-small font-[600] text-secondary-foreground">
        <input
          type="checkbox"
          checked={enabled}
          onChange={(e) => {
            const next = e.target.checked
            setEnabled(next)
            const nextItems = next && items.length === 0 ? [emptySubProject()] : items
            setItems(nextItems)
            emit(nextItems, seriesCase, next)
          }}
        />
        本项目包含多个子项目
      </label>
      <p className="text-meta leading-[1.6] text-tertiary-foreground">
        一个委托下的多个独立事项或系列案。一审 → 二审 → 执行这类后续程序不要在这里预建，去项目页「＋
        新建」，否则程序链会把还没发生的程序当成已存在。
      </p>

      {enabled ? (
        <div className="flex flex-col gap-2">
          {items.map((item, index) => (
            <div key={index} className="flex items-start gap-2">
              <div className="grid flex-1 grid-cols-2 gap-2">
                <Input
                  aria-label={`子项目 ${index + 1} 名称`}
                  placeholder={`例：${index === 0 ? '劳动合规咨询' : '采购合同审查'}`}
                  value={item.name}
                  onChange={(e) => patch(index, 'name', e.target.value)}
                />
                <Input
                  aria-label={`子项目 ${index + 1} 案由`}
                  placeholder="案由（可空，默认跟随项目）"
                  value={item.cause}
                  onChange={(e) => patch(index, 'cause', e.target.value)}
                />
                {stageOptions.length > 0 ? (
                  <select
                    aria-label={`子项目 ${index + 1} 阶段`}
                    className="h-9 rounded-ctl border border-border-default bg-surface px-2 text-small"
                    value={item.stage}
                    onChange={(e) => patch(index, 'stage', e.target.value)}
                  >
                    <option value="">阶段（跟随项目）</option>
                    {stageOptions.map((o) => (
                      <option key={o.code} value={o.code}>
                        {o.label}
                      </option>
                    ))}
                  </select>
                ) : null}
                <Input
                  aria-label={`子项目 ${index + 1} 法院`}
                  placeholder="法院 / 仲裁委（可空）"
                  value={item.court}
                  onChange={(e) => patch(index, 'court', e.target.value)}
                />
              </div>
              <button
                type="button"
                aria-label={`删除子项目 ${index + 1}`}
                className="mt-1.5 text-tertiary-foreground hover:text-foreground disabled:opacity-40"
                disabled={items.length <= 1}
                onClick={() => apply(items.filter((_, i) => i !== index))}
              >
                <X className="size-3.5" />
              </button>
            </div>
          ))}

          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              className="flex items-center gap-1 text-meta text-brand-fg hover:underline disabled:opacity-40"
              disabled={items.length >= 10}
              onClick={() => apply([...items, emptySubProject()])}
            >
              <Plus className="size-3" />
              添加子项目
            </button>
            {items.length >= 2 ? (
              <label className="flex cursor-pointer items-center gap-2 text-meta text-secondary-foreground">
                <input
                  type="checkbox"
                  checked={seriesCase}
                  onChange={(e) => {
                    setSeriesCase(e.target.checked)
                    emit(items, e.target.checked, enabled)
                  }}
                />
                归为同一系列案（详情页画成一条泳道）
              </label>
            ) : null}
          </div>
        </div>
      ) : null}
    </div>
  )
}
