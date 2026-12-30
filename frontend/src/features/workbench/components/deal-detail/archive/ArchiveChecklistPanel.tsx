import { useRef, useState } from 'react'
import { ChevronDown, ChevronUp, ListFilter } from 'lucide-react'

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
import { cn } from '@/lib/utils'

import {
  archiveFinalPdfUrl,
  archiveItemUrl,
  archiveMaterialUrl,
  type ArchiveMaterial,
} from '../../../api'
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
import { ArchiveTakeoverMount } from './ArchiveTakeoverMount'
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
  /** 进度数字只认服务端口径（`completed_count` 不含模板项） */
  const doneCount = data?.completed_count ?? 0
  const totalCount = data?.total_count ?? 0
  const donePercent = totalCount > 0 ? Math.min(100, (doneCount / totalCount) * 100) : 0
  const requiredDoneCount = data?.required_completed_count ?? 0

  /** 可见项：精简视图只留模板项与已完成项 */
  const visibleItems = data ? items.filter((i) => !data.compact_archive || i.template != null || i.completed) : []
  const missingRequired = items.filter((i) => i.required && !i.completed && i.template == null)
  const canArchive = data != null && missingRequired.length === 0

  const openSigned = async (url: string) => {
    // 下载/预览都要 JWT，不能直接 window.open：先换 60 秒一次性票据（见 lib/download-ticket）
    window.open(await withDownloadTicket(url), '_blank', 'noopener')
  }

  /**
   * 同项内重排（拖拽与触屏上/下移共用一条落库路径）：
   * 乐观写 orders → 调 a.reorder → 失败清空 orders 回滚。
   */
  const reorderWithin = (code: string, next: number[]) => {
    setOrders((prev) => ({ ...prev, [code]: next }))
    void a.reorder(code, next).then((ok) => {
      setOrders((prev) => {
        if (!ok) return {}
        const rest = { ...prev }
        delete rest[code]
        return rest
      })
    })
  }

  /** 触屏排序入口：把材料在所属项内上/下移一位 */
  const handleMoveMaterial = (itemCode: string, material: ArchiveMaterial, direction: -1 | 1) => {
    const ids = items.find((i) => i.code === itemCode)?.materials.map((m) => m.id) ?? []
    const from = ids.indexOf(material.id)
    const to = from + direction
    if (from < 0 || to < 0 || to >= ids.length) return
    const next = [...ids]
    ;[next[from], next[to]] = [next[to]!, next[from]!]
    reorderWithin(itemCode, next)
  }

  /** 触屏跨项移动入口：把材料移到另一个清单项（与拖到另一项同一条 a.move 路径） */
  const handleMoveToItem = (itemCode: string, material: ArchiveMaterial, targetCode: string) => {
    if (targetCode === itemCode) return
    void a.move(material.id, targetCode)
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
      reorderWithin(d.fromCode, next)
      return
    }
    void a.move(d.materialId, t.code)
  }

  return (
    <>
      <div className="overflow-hidden rounded-panel border border-border bg-card">
        {/*
          抬头：**一行标题 + 一行进度**（口径照 admin，2026-12-03 用户实指「admin 更干净」）。
          去掉了三样东西：装饰性图标方块、「精简」文字勾选框、以及单占一行的「必填项已齐备」——
          它们把抬头撑成四行，而信息只有「标题 / 分类 / 进度 / 缺几项」四件。缺项名单进 title。
        */}
        <div className="px-3.5 pt-2.5">
          <div className="flex items-center gap-2">
            <span className="text-body leading-[1.5] font-[640]">归档检查清单</span>
            {data && (
              <span className="rounded-tag border border-border-light bg-secondary px-1 text-micro leading-[1.6] whitespace-nowrap text-muted-foreground">
                {data.archive_category_label}
              </span>
            )}
            <span className="ml-auto flex flex-none items-center gap-1">
              {data && (
                <button
                  type="button"
                  disabled={a.busy === 'compact'}
                  aria-pressed={data.compact_archive}
                  title={data.compact_archive ? '当前只显示模板项与已完成项（点一下显示全部）' : '精简视图：只显示模板项与已完成项'}
                  onClick={() => void a.toggleCompact()}
                  className={cn(
                    'grid size-[24px] place-items-center rounded-ctl border transition-colors',
                    data.compact_archive
                      ? 'border-foreground/20 bg-secondary text-foreground'
                      : 'border-transparent text-muted-foreground hover:bg-secondary hover:text-foreground',
                  )}
                >
                  <ListFilter className="size-[13px]" aria-hidden />
                </button>
              )}
              {data && !wide && (
                <button
                  type="button"
                  onClick={() => setExpanded((v) => !v)}
                  title="展开完整的归档检查清单"
                  className="inline-flex h-[24px] items-center gap-0.5 rounded-ctl border border-border bg-card px-1.5 text-micro text-secondary-foreground transition-colors hover:bg-secondary"
                >
                  {expanded ? '收起' : `清单 ${visibleItems.length}`}
                  {expanded ? <ChevronUp className="size-3" aria-hidden /> : <ChevronDown className="size-3" aria-hidden />}
                </button>
              )}
            </span>
          </div>

          {q.isPending && <p className="mt-[3px] text-meta text-muted-foreground">读取中…</p>}
          {q.isError && (
            <p className="mt-[3px] text-meta text-status-yellow-fg">
              归档清单读取失败
              <button type="button" className="ml-1.5 underline underline-offset-2" onClick={() => void q.refetch()}>
                重试
              </button>
            </p>
          )}

          {data && (
            <div className="mt-1.5 flex items-center gap-2">
              <div className="h-[4px] min-w-0 flex-1 overflow-hidden rounded-full bg-secondary">
                <div
                  className="h-full rounded-full bg-foreground transition-[width] duration-300 motion-reduce:transition-none"
                  style={{ width: `${donePercent}%` }}
                />
              </div>
              {/* 数字 + 必需项提示同一行（admin 的 `5/15（必需项: 3/5）`）；缺项名单进 title */}
              <span
                className="flex-none text-micro text-muted-foreground tabular-nums"
                title={missingRequired.length > 0 ? `还缺：${missingRequired.map((i) => i.name).join('、')}` : '必填项已齐备'}
              >
                {doneCount}/{totalCount}
                <span className={missingRequired.length > 0 ? 'text-status-yellow-fg' : 'text-muted-foreground'}>
                  （必需项: {requiredDoneCount}/{data.required_total_count}）
                </span>
              </span>
            </div>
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

            {/* 产物与 OA 提交进度：生成完不再是「一条 toast 就没了」，见 ArchiveOASubmit 头注。
                「查看完整卷宗」走 /archive/final-pdf：和列表里的材料一样要先换 60s 一次性票据，
                不能把磁盘路径直接 window.open（后端按票据 + 权限判，路径本身不是 URL）。 */}
            <ArchiveOASubmit
              artifacts={a.artifacts}
              oa={a.oa}
              loading={a.productsPending}
              a4={a.a4Report}
              a4Busy={a.busy === 'a4'}
              onScaleA4={() => void a.scaleToA4()}
              onPreviewFinalPdf={() => void openSigned(archiveFinalPdfUrl(contractId, true))}
              onDownloadFinalPdf={() => void openSigned(archiveFinalPdfUrl(contractId))}
            />

            <ArchiveDndProvider onDrop={handleDrop}>
              <ul className="flex flex-col gap-1 px-2.5 pb-2.5">
                {visibleItems.map((item, i) => (
                  <ArchiveItemRow
                    key={item.code}
                    index={i + 1}
                    item={item}
                    busy={a.busy}
                    a4ByMaterialId={a.a4ByMaterialId}
                    onDetectCard={() => void a.detectSupervisionCard()}
                    onGenerateDoc={() => void a.generateItem(item.code, item.name)}
                    onGenerateWorkLog={() => void a.generateWorkLog()}
                    onPickUpload={(code) => {
                      pendingCode.current = code
                      fileRef.current?.click()
                    }}
                    onPreviewMaterial={(m) => void openSigned(archiveMaterialUrl(contractId, m.id))}
                    onRequestDeleteMaterial={setPendingDelete}
                    onMoveMaterial={(m, dir) => handleMoveMaterial(item.code, m, dir)}
                    onMoveMaterialToItem={(m, targetCode) => handleMoveToItem(item.code, m, targetCode)}
                    /* 候选取**全部** items（不是 visibleItems）：精简视图只显示模板项与已完成项，
                       但「搬到证据目录」这类空项恰恰是常见落点——搬完那项因有了材料自动变成
                       completed 就会出现在列表里，不会「搬完消失」。菜单是落点选择器不是当前列表
                       的镜像，两种视图行为一致也更简单。 */
                    moveTargets={items.filter((it) => it.code !== item.code).map((it) => ({ code: it.code, name: it.name }))}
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

        {/*
          底栏只在**抽屉收起**这一种形态出现：那时工具栏是折叠的，不给底栏就没法归档。
          宽屏工作台与已展开的抽屉里，工具栏右端已经有了同一颗「确认归档」——两处各摆一颗
          只会让人犹豫点哪个（admin 也只有一个）。
        */}
        {!(wide || expanded) && (
        <div className="flex items-center gap-2 border-t border-border bg-secondary/20 px-3.5 py-2.5">
          <span className="min-w-0 flex-1 text-meta leading-[1.5] text-muted-foreground">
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
        )}
      </div>

      <ArchiveTakeoverMount takeover={a.archiveTakeover} onClose={a.dismissArchiveTakeover} />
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
