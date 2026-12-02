import { useEffect, useRef, useState } from 'react'
import { Archive, Maximize2 } from 'lucide-react'

import { ActionButton } from '../ui'
import { ArchiveConfirmDialog } from '../ArchiveConfirmDialog'
import { useDemoSection } from '../use-demo-section'
import { ArchiveWorkbenchDialog } from './ArchiveWorkbenchDialog'
import { useArchiveChecklist } from './use-archive-checklist'

/**
 * 抽屉里的**归档摘要卡**：进度 + 缺口 + 两个入口，清单本体不在这里。
 *
 * ═══ 为什么清单搬走了 ═══
 * 归档不是「一个动作」，是一个有 15~20 项、要传材料、要预览、要拖拽排序的**工作台**。
 * 塞进 520px 的侧滑抽屉里，它会把上面所有的一次性动作挤到两屏之外，而且自己也不够用
 * （材料名、合并件、模板替换词都要横向空间）。
 * 所以抽屉只留「能不能归档」这一个判定，明细点「打开归档工作台」进全屏。
 *
 * 这个卡与工作台**共用同一个 query key**（`useArchiveChecklist`），所以两边看到的是
 * 同一份数据、同一份进度，不会出现「摘要说齐了、工作台说没齐」。
 */
export function ArchiveSummaryCard({
  contractId,
  onArchived,
  workbenchOpen,
  onWorkbenchOpenChange,
  defaultOpen = false,
}: {
  contractId: number
  /** 归档成功：父组件负责刷新项目/案件并关掉抽屉 */
  onArchived: () => void
  /**
   * 工作台开关**由调用方持有**：抽屉的「下一步 = 归档」需要能直接把它打开，
   * 而按钮又在这里。受控比给子组件塞一个命令式 ref 干净。
   */
  workbenchOpen: boolean
  onWorkbenchOpenChange: (open: boolean) => void
  /**
   * 挂载后自动打开一次工作台（深链进入时用），之后仍由 `workbenchOpen` 受控。
   * 只开一次：主持人自己关掉后不再弹回来（`autoOpenedRef` 门槛）。
   */
  defaultOpen?: boolean
}) {
  const q = useArchiveChecklist(contractId, true)
  const [askArchive, setAskArchive] = useState(false)

  /** 演示深链 `?demoSection=archive` 才演工作台右栏的「扫描导入」（钩子只在挂载时读一次）。 */
  const scanReplay = useDemoSection() === 'archive'

  const autoOpenedRef = useRef(false)
  useEffect(() => {
    if (!defaultOpen || autoOpenedRef.current) return
    autoOpenedRef.current = true
    onWorkbenchOpenChange(true)
  }, [defaultOpen, onWorkbenchOpenChange])

  const data = q.data
  const missingRequired = data?.items.filter((i) => i.required && !i.completed && i.template == null) ?? []
  const ready = data != null && missingRequired.length === 0
  const pct = Math.max(0, Math.min(100, data?.completion_percentage ?? 0))

  return (
    <>
      <div className="rounded-[12px] border border-border bg-card px-3.5 py-3">
        <div className="flex items-start gap-2.5">
          <span className="mt-[1px] grid size-[26px] flex-none place-items-center rounded-[8px] border border-border-light bg-secondary/60 text-secondary-foreground">
            <Archive className="size-[14px]" aria-hidden />
          </span>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-baseline gap-x-1.5">
              <span className="text-[13px] leading-[1.5] font-[640]">结案归档</span>
              {data && (
                <span className="rounded-[4px] border border-border-light bg-secondary px-1 text-[10px] leading-[1.6] text-muted-foreground">
                  {data.archive_category_label}
                </span>
              )}
            </div>

            {q.isPending && <p className="mt-[2px] text-[11.5px] text-muted-foreground">清单读取中…</p>}
            {q.isError && (
              <p className="mt-[2px] text-[11.5px] text-status-yellow">
                归档清单读取失败
                <button type="button" className="ml-1.5 underline underline-offset-2" onClick={() => void q.refetch()}>
                  重试
                </button>
              </p>
            )}

            {data && (
              <>
                <div className="mt-1.5 flex items-center gap-2">
                  <div className="h-[3px] min-w-0 flex-1 overflow-hidden rounded-full bg-secondary">
                    <div className="h-full rounded-full bg-foreground transition-[width] duration-300" style={{ width: `${pct}%` }} />
                  </div>
                  <span className="flex-none text-[11px] text-muted-foreground tabular-nums">
                    {data.completed_count}/{data.total_count}
                  </span>
                </div>
                <p className="mt-[3px] text-[11px] leading-[1.55]">
                  {missingRequired.length > 0 ? (
                    <span className="text-status-yellow">
                      缺 {missingRequired.length} 项必填：
                      {missingRequired.slice(0, 2).map((i) => i.name).join('、')}
                      {missingRequired.length > 2 ? '…' : ''}
                    </span>
                  ) : (
                    <span className="text-muted-foreground">必填案卷齐备，可以归档</span>
                  )}
                </p>
              </>
            )}
          </div>
        </div>

        <div className="mt-2.5 flex items-center gap-1.5">
          <ActionButton sm onClick={() => onWorkbenchOpenChange(true)} title="打开归档工作台（全屏清单：逐项材料、上传、预览、批量动作）">
            <Maximize2 className="mr-1 inline size-3" aria-hidden />
            归档工作台
          </ActionButton>
          <span className="flex-1" />
          <ActionButton
            sm
            dark
            disabled={!ready}
            title={
              ready
                ? '确认归档这个项目（不可逆）'
                : `必填案卷还缺 ${missingRequired.length} 项：${missingRequired.map((i) => i.name).join('、')}`
            }
            onClick={() => setAskArchive(true)}
          >
            确认归档
          </ActionButton>
        </div>
      </div>

      <ArchiveConfirmDialog
        open={askArchive}
        onOpenChange={setAskArchive}
        contractId={contractId}
        onArchived={() => {
          setAskArchive(false)
          onArchived()
        }}
      />

      <ArchiveWorkbenchDialog
        open={workbenchOpen}
        onOpenChange={onWorkbenchOpenChange}
        contractId={contractId}
        scanReplay={scanReplay}
        onArchived={() => {
          onWorkbenchOpenChange(false)
          onArchived()
        }}
      />
    </>
  )
}
