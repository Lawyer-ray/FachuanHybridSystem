import { useRef, useState } from 'react'
import { Archive, ChevronDown, ChevronUp } from 'lucide-react'

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { withDownloadTicket } from '@/lib/download-ticket'

import { archiveItemUrl, archiveMaterialUrl, type ArchiveMaterial } from '../../../api'
import { ActionButton } from '../ui'
import { ArchiveConfirmDialog } from '../ArchiveConfirmDialog'
import { ArchiveDndProvider } from './ArchiveDnd'
import type { ArchiveDragging, ArchiveDropTarget } from './archive-dnd'
import { ArchiveFolderSyncDialog } from './ArchiveFolderSyncDialog'
import { ArchiveItemRow } from './ArchiveItemRow'
import { ArchiveMatchMapDialog } from './ArchiveMatchMapDialog'
import { ArchiveOASubmit } from './ArchiveOASubmit'
import { ArchiveTemplatePreviewDialog } from './ArchiveTemplatePreviewDialog'
import { ArchiveToolbar } from './ArchiveToolbar'
import { useArchiveActions, useArchiveChecklist } from './use-archive-checklist'

/**
 * 项目归档（**项目级**动作）的完整形态：检查清单 + 材料 + 批量动作 + 确认归档。
 *
 * ═══ 为什么不是一行「归档项目」按钮 ═══
 * 归档不是一次点击，是一个**准入判定**：律所口径下案卷要齐（诉讼 20 项 / 非诉 12 项 /
 * 刑事 18 项，见后端 `services/archive/constants.py`），缺材料就归档，之后补材料要
 * 撤销归档走审批。所以这里把 Django admin 那张「归档检查清单」整套搬了过来。
 *
 * ═══ 状态分工（谁持有什么）═══
 * | 状态 | 持有者 | 理由 |
 * | --- | --- | --- |
 * | 清单数据 | React Query（`useArchiveChecklist`） | 服务端是唯一真相，写动作后统一重拉 |
 * | 拖拽过程 | `ArchiveDnd` 的 reducer（Context） | 一次手势的多段状态要原子更新 |
 * | 拖完的顺序 | **本组件** `orders` | 乐观更新：松手立刻按新顺序画，失败再回滚 |
 * | 勾选/覆盖 | 同步弹窗内（派生 + 覆盖） | 见那个文件的注释 |
 *
 * ═══ 布局取舍 ═══
 * 抽屉 520px 宽，清单 12~20 项。**默认收起，摘要与主按钮常驻**：抬头永远显示进度与
 * 缺几项必填，「确认归档」在固定底栏（收起也点得到），展开才是清单与批量动作。
 */
export function ArchiveChecklistPanel({
  contractId,
  onArchived,
  wide = false,
  onPreviewTemplate,
  onRequestSync,
}: {
  contractId: number
  /** 归档成功：父组件负责刷新项目/案件并关掉抽屉 */
  onArchived: () => void
  /**
   * 工作台形态（全屏 Dialog 里）：始终展开、不显示「清单 N」折叠按钮。
   * 抽屉里那个 520px 的摘要形态不再用它——摘要走 `ArchiveSummaryCard`。
   */
  wide?: boolean
  /**
   * 由外层接管「替换词预览 / 从合同文件夹同步」。
   *
   * 工作台本身就是 Dialog，再开一层 Dialog 就是 **modal-on-modal**（两层遮罩、Esc 先关内层、
   * 焦点陷阱打架）。所以工作台把这两个面板放进右栏，用主从切换；传了这两个回调时，
   * 组件内部的弹窗不再挂载。
   */
  onPreviewTemplate?: (item: { name: string; template: string }) => void
  onRequestSync?: () => void
}) {
  const q = useArchiveChecklist(contractId, true)
  const a = useArchiveActions(contractId)
  const [expanded, setExpanded] = useState(wide)
  const [askArchive, setAskArchive] = useState(false)
  const [askClearAll, setAskClearAll] = useState(false)
  /** 「同步前看映射」弹窗 */
  const [matchOpen, setMatchOpen] = useState(false)
  const [pendingDelete, setPendingDelete] = useState<ArchiveMaterial | null>(null)
  const [syncOpen, setSyncOpen] = useState(false)
  /** 正在看替换词的模板项（null = 弹窗关闭） */
  const [previewItem, setPreviewItem] = useState<{ name: string; template: string } | null>(null)
  /** 拖拽后的乐观顺序：code → 材料 id 新顺序。服务端确认后清掉 */
  const [orders, setOrders] = useState<Record<string, number[]>>({})

  /** 上传：一个隐藏 input 服务所有行，点哪一行就把它的 code 记在 pending 上 */
  const fileRef = useRef<HTMLInputElement>(null)
  const pendingCode = useRef<string | null>(null)

  const data = q.data
  /** 先套乐观顺序，再做精简过滤（后端 items 是全量，只把统计口径收窄了） */
  const items = (data?.items ?? []).map((it) => {
    const order = orders[it.code]
    if (!order) return it
    const byId = new Map(it.materials.map((m) => [m.id, m]))
    return { ...it, materials: order.map((id) => byId.get(id)).filter((m): m is ArchiveMaterial => m != null) }
  })
  const visibleItems = data ? items.filter((i) => !data.compact_archive || i.template != null || i.completed) : []
  const missingRequired = items.filter((i) => i.required && !i.completed && i.template == null)
  const canArchive = data != null && missingRequired.length === 0

  const openSigned = async (url: string) => {
    // 下载/预览都要 JWT，不能直接 window.open：先换 60 秒一次性票据（见 lib/download-ticket）
    window.open(await withDownloadTicket(url), '_blank', 'noopener')
  }

  /** 一次拖拽的结算：同项内 → 排序；跨项 → 移动 */
  const handleDrop = (d: ArchiveDragging, t: ArchiveDropTarget) => {
    if (t.code === d.fromCode) {
      const ids = items.find((i) => i.code === t.code)?.materials.map((m) => m.id) ?? []
      const from = ids.indexOf(d.materialId)
      if (from < 0) return
      const rest = ids.filter((id) => id !== d.materialId)
      const rawAt = t.index < 0 ? ids.length : t.index
      const at = rawAt > from ? rawAt - 1 : rawAt
      if (at === from) return
      const next = [...rest.slice(0, at), d.materialId, ...rest.slice(at)]
      setOrders((prev) => ({ ...prev, [d.fromCode]: next }))
      void a.reorder(d.fromCode, next).then((ok) => {
        setOrders((prev) => {
          if (!ok) return {}
          const rest2 = { ...prev }
          delete rest2[d.fromCode]
          return rest2
        })
      })
      return
    }
    void a.move(d.materialId, t.code)
  }

  return (
    <>
      <div className="overflow-hidden rounded-[12px] border border-border bg-card">
        {/* ── 抬头：进度常驻 ── */}
        <div className="flex items-start gap-3 px-3.5 py-3">
          <span className="mt-[1px] grid size-[26px] flex-none place-items-center rounded-[8px] border border-border-light bg-secondary/60 text-secondary-foreground">
            <Archive className="size-[14px]" aria-hidden />
          </span>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-x-1.5 gap-y-1">
              <span className="text-[13px] leading-[1.5] font-[640]">归档检查清单</span>
              {data && (
                <span className="rounded-[4px] border border-border-light bg-secondary px-1 text-[10px] leading-[1.6] whitespace-nowrap text-muted-foreground">
                  {data.archive_category_label}
                </span>
              )}
              {data && (
                <label
                  className="ml-auto flex cursor-pointer items-center gap-1 text-[10.5px] text-muted-foreground"
                  title="只显示模板项与已完成的项"
                >
                  <input
                    type="checkbox"
                    className="size-3 accent-foreground"
                    checked={data.compact_archive}
                    disabled={a.busy === 'compact'}
                    onChange={() => void a.toggleCompact()}
                  />
                  精简
                </label>
              )}
            </div>

            {q.isPending && <p className="mt-[3px] text-[11.5px] text-muted-foreground">读取中…</p>}
            {q.isError && (
              <p className="mt-[3px] text-[11.5px] text-status-yellow">
                归档清单读取失败
                <button type="button" className="ml-1.5 underline underline-offset-2" onClick={() => void q.refetch()}>
                  重试
                </button>
              </p>
            )}

            {data && (
              <>
                {/* 进度条**独占一行**：与文案挤同一行时（旧版）条和数字会压在字上 */}
                <div className="mt-2 flex items-center gap-2">
                  <div className="h-[3px] min-w-0 flex-1 overflow-hidden rounded-full bg-secondary">
                    <div
                      className="h-full rounded-full bg-foreground transition-[width] duration-300"
                      style={{ width: `${Math.max(0, Math.min(100, data.completion_percentage))}%` }}
                    />
                  </div>
                  <span className="flex-none text-[10.5px] text-muted-foreground tabular-nums">
                    {data.completed_count}/{data.total_count}
                  </span>
                </div>
                {/* 缺口只说「几项 + 前两项」，完整名单进 title（悬浮可看） */}
                <p
                  className="mt-1 text-[11px] leading-[1.55] text-muted-foreground"
                  title={missingRequired.map((i) => i.name).join('、')}
                >
                  {missingRequired.length > 0 ? (
                    <span className="text-status-yellow">
                      缺 {missingRequired.length} 项必填
                      {missingRequired.length > 0 ? `：${missingRequired.slice(0, 2).map((i) => i.name).join('、')}` : ''}
                      {missingRequired.length > 2 ? ' 等' : ''}
                    </span>
                  ) : (
                    <>
                      必填项已齐备
                      {data.required_completed_count < data.required_total_count
                        ? `（${data.required_completed_count}/${data.required_total_count}）`
                        : ''}
                    </>
                  )}
                </p>
              </>
            )}
          </div>

          {data && !wide && (
            <ActionButton sm onClick={() => setExpanded((v) => !v)} title="展开完整的归档检查清单">
              {expanded ? (
                <>
                  收起 <ChevronUp className="ml-0.5 inline size-3" aria-hidden />
                </>
              ) : (
                <>
                  清单 {visibleItems.length}
                  <ChevronDown className="ml-0.5 inline size-3" aria-hidden />
                </>
              )}
            </ActionButton>
          )}
        </div>

        {/* ── 清单本体：工具栏 + 逐项（可拖拽排序 / 跨项移动） ── */}
        {(expanded || wide) && data && (
          <div className="border-t border-border">
            <ArchiveToolbar
              busy={a.busy}
              onGenerateFolder={() => void a.generateFolder()}
              onOpenSync={() => (onRequestSync ? onRequestSync() : setSyncOpen(true))}
              onSubmitOA={() => void a.submitToOA()}
              canSubmitOA={a.artifacts?.finalPdfPath != null}
              oaRunning={a.oa.phase === 'submitting' || a.oa.phase === 'running'}
              onOpenMatchMap={() => setMatchOpen(true)}
              onSyncCaseMaterials={() => void a.syncCaseMaterials()}
              onResetResync={() => void a.resetResync()}
              onScaleA4={() => void a.scaleToA4()}
              onLearnRules={() => void a.learnRules()}
              onExportRules={() => void a.exportRules()}
              onOpenOA={() => void a.openOA()}
              onRequestClearAll={() => setAskClearAll(true)}
              canArchive={canArchive}
              archiveHint={
                canArchive ? undefined : `必填案卷还缺 ${missingRequired.length} 项：${missingRequired.map((i) => i.name).join('、')}`
              }
              onConfirmArchive={() => setAskArchive(true)}
            />

            {/* 产物与 OA 提交进度：生成完不再是「一条 toast 就没了」，见 ArchiveOASubmit 头注 */}
            <ArchiveOASubmit artifacts={a.artifacts} oa={a.oa} />

            <ArchiveDndProvider onDrop={handleDrop}>
              <ul>
                {visibleItems.map((item, i) => (
                  <ArchiveItemRow
                    key={item.code}
                    index={i + 1}
                    item={item}
                    busy={a.busy}
                    onDetectCard={() => void a.detectSupervisionCard()}
                    onGenerateDoc={() => void a.generateItem(item.code, item.name)}
                    onGenerateWorkLog={() => void a.generateWorkLog()}
                    onPickUpload={(code) => {
                      pendingCode.current = code
                      fileRef.current?.click()
                    }}
                    onPreviewMaterial={(m) => void openSigned(archiveMaterialUrl(contractId, m.id))}
                    onRequestDeleteMaterial={setPendingDelete}
                    onOpenItem={(code, preview) => void openSigned(archiveItemUrl(contractId, code, preview))}
                    onPreviewTemplate={(it) => {
                      if (!it.template) return
                      if (onPreviewTemplate) onPreviewTemplate({ name: it.name, template: it.template })
                      else setPreviewItem({ name: it.name, template: it.template })
                    }}
                  />
                ))}
              </ul>
            </ArchiveDndProvider>

            <input
              ref={fileRef}
              type="file"
              multiple
              className="hidden"
              onChange={(e) => {
                const files = Array.from(e.target.files ?? [])
                const code = pendingCode.current
                e.target.value = ''
                pendingCode.current = null
                if (code && files.length) void a.upload(code, files)
              }}
            />
          </div>
        )}

        {/* ── 底栏：主按钮常驻（收起也能点） ── */}
        <div className="flex items-center gap-2 border-t border-border bg-secondary/20 px-3.5 py-2.5">
          <span className="min-w-0 flex-1 text-[11px] leading-[1.5] text-muted-foreground">
            {canArchive ? '必填案卷齐备，可以归档' : `还差 ${missingRequired.length} 项必填才能归档`}
          </span>
          <ActionButton
            dark
            disabled={!canArchive}
            title={
              canArchive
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

      {onRequestSync ? null : <ArchiveFolderSyncDialog open={syncOpen} onOpenChange={setSyncOpen} contractId={contractId} />}

      {onPreviewTemplate ? null : (
      <ArchiveTemplatePreviewDialog
        open={previewItem != null}
        onOpenChange={(v) => !v && setPreviewItem(null)}
        contractId={contractId}
        itemName={previewItem?.name ?? ''}
        templateSubtype={previewItem?.template ?? null}
      />
      )}

      {/* 删除单条材料：React 状态驱动的 AlertDialog，不用 window.confirm */}
      <AlertDialog open={pendingDelete != null} onOpenChange={(v) => !v && setPendingDelete(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>删除这份材料？</AlertDialogTitle>
            <AlertDialogDescription>
              「{pendingDelete?.original_filename}」会连同磁盘文件一起删除，不可恢复；清单项本身保留。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                const m = pendingDelete
                setPendingDelete(null)
                if (m) void a.remove(m.id)
              }}
            >
              删除
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* 清空全部材料：破坏性最大，单独一次确认 */}
      <ArchiveMatchMapDialog
        open={matchOpen}
        onOpenChange={setMatchOpen}
        contractId={contractId}
        syncing={a.busy === 'sync'}
        onSync={() => void a.syncCaseMaterials()}
      />

      <AlertDialog open={askClearAll} onOpenChange={setAskClearAll}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>清空本项目的全部归档材料？</AlertDialogTitle>
            <AlertDialogDescription>
              会删掉该项目下所有已归位的材料文件（含合同正本之外的归档副本），清单项回到「缺」。
              扫描结果与项目状态不受影响，但**文件删了不可恢复**。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                setAskClearAll(false)
                void a.clearAll()
              }}
            >
              清空全部
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}
