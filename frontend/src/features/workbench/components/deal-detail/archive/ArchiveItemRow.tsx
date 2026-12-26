import {
  AlertTriangle,
  Check,
  ClipboardList,
  Download,
  Eye,
  FileSignature,
  Loader2,
  RefreshCw,
  ScanSearch,
  Upload,
  Zap,
} from 'lucide-react'

import { cn } from '@/lib/utils'

import type { ArchiveA4Miss, ArchiveChecklistItem, ArchiveMaterial } from '../../../api'
import { ArchiveMaterialRow } from './ArchiveMaterialRow'
import { dropzonePropsFor, useArchiveDnd } from './archive-dnd'

/**
 * 归档清单里的一行（对标 admin `finalized_materials.html` 的 `.ac-item`）。
 *
 * ═══ 视觉口径照着 admin 来（2026-12-03 用户实指「admin 明显更干净舒服」）═══
 * admin 的一行是**一张卡片**：抬头发色（模板项浅蓝 / 已完成浅绿 / 普通浅灰）、
 * 材料区白底、两者之间一条发丝线。而不是「一张大表 + 行间分隔线」——
 * 后者在一屏 20 项时会糊成一片灰线。所以这里同样：`rounded-ctl border` 的卡片，
 * 抬头带底色，材料区 `bg-card`。
 *
 * ═══ 状态标记的优先级是抄来的，不是自己编的 ═══
 * admin 的顺序：模板项（⚡ 可自动生成）→ 已完成（✓）→ 监督卡可检测（🔍）→
 * 可从案件材料同步（📋）→ 案件来源（📋 灰）→ 必需未完成（!）→ 可选未完成（-）。
 * 顺序有意义：一个「已完成」的模板项要显示成 ✓ 而不是 ⚡，否则满屏闪电看起来
 * 全都没做；反过来模板项永远算完成（后端 `completed = has_materials or is_template`），
 * 也不能显示成「缺」。
 *
 * ═══ 整行是一个拖放区 ═══
 * 把别的项里的材料拖到这一行上 = **移动到这里**（后端 `move`）；如果拖的是自己项里的，
 * 就退化成「追加到自己末尾」。落点判定全在 `ArchiveDnd` 的 reducer 里。
 *
 * ═══ 右侧动作列：固定槽位，不按需增减（2026-12-03 用户实指「按钮都没对齐」）═══
 * 原来「有几个动作就渲染几个」（一行 1~4 颗不等），右对齐后每行的图标各落各的列：
 * 第 7 项多一颗「生成工作日记」，它右边的刷新 / 眼睛 / 下载就整体左移一格。
 * 现在固定 5 个 26px 槽位（生成类 / 重新生成 / 预览 / 上传 / 下载），缺哪个就留空位——
 * 于是「下载永远最右、上传永远同一列」，跳着看整张清单时图标是一条竖线。
 * 加新动作时**挑一个语义最接近的槽**，不要在第 6 位再挂一颗（那会重新把列错开）。
 */
export function ArchiveItemRow({
  index,
  item,
  busy,
  a4ByMaterialId,
  onDetectCard,
  onGenerateDoc,
  onGenerateWorkLog,
  onPickUpload,
  onPreviewMaterial,
  onRequestDeleteMaterial,
  onMoveMaterial,
  onMoveMaterialToItem,
  moveTargets,
  onOpenItem,
  onPreviewTemplate,
}: {
  index: number
  item: ArchiveChecklistItem
  /** 当前正在跑的按钮 key（`upload:<code>` / `delete:<id>`），用来转圈与禁用 */
  busy: string | null
  /** 材料 id → 「这份不是 A4」（A4 体检结果，只读；缺省 = 不挂小签） */
  a4ByMaterialId?: ReadonlyMap<number, ArchiveA4Miss>
  /** 监督卡项：从合同 PDF 里认出那一页（admin 的「检测监督卡」） */
  onDetectCard?: () => void
  /** 模板项：单独重出这一份（admin 行内的「生成」） */
  onGenerateDoc?: () => void
  /** 律师办案工作日记：生成正文并落成替换词覆盖（仅常法顾问合同） */
  onGenerateWorkLog?: () => void
  onPickUpload: (itemCode: string) => void
  onPreviewMaterial: (m: ArchiveMaterial) => void
  onRequestDeleteMaterial: (m: ArchiveMaterial) => void
  /** 触屏排序替代入口：把材料在所属清单项内上/下移一位（拖拽在触屏不可用） */
  onMoveMaterial?: (m: ArchiveMaterial, direction: -1 | 1) => void
  /** 触屏跨项移动：把材料移到另一个清单项（拖拽在触屏不可用） */
  onMoveMaterialToItem?: (m: ArchiveMaterial, targetCode: string) => void
  /** 可移动到的其他清单项（当前项已排除） */
  moveTargets?: ReadonlyArray<{ code: string; name: string }>
  /** 打开合并后的清单项文件（preview=true → 浏览器内预览，否则下载） */
  onOpenItem: (itemCode: string, preview: boolean) => void
  /** 模板项的**替换词预览**（第三种预览，走 `/documents/…/archive-preview`） */
  onPreviewTemplate: (item: ArchiveChecklistItem) => void
}) {
  const dnd = useArchiveDnd()
  const uploading = busy === `upload:${item.code}`
  const isTemplate = item.template != null
  /** 这一项已经有东西了：勾、可预览、清单进度都跟着它走 */
  const completed = item.completed
  const materialCount = item.materials.length
  /** 有东西正悬在本项上（移动目标高亮） */
  const isDropzone =
    dnd.state.dragging != null &&
    dnd.state.target?.code === item.code &&
    dnd.state.target.index === -1 &&
    dnd.state.dragging.fromCode !== item.code

  return (
    <li
      {...dropzonePropsFor(dnd, item.code)}
      className={cn(
        'overflow-hidden rounded-ctl border transition-colors',
        isTemplate
          ? 'border-status-blue/20 bg-status-blue-bg/40'
          : completed
            ? 'border-status-green/20 bg-status-green-bg/40'
            : 'border-border-light bg-secondary/30',
        isDropzone && 'ring-1 ring-foreground/15 ring-inset',
      )}
    >
      <div className="flex items-start gap-2 px-2.5 py-[7px]">
        <StatusBadge item={item} completed={completed} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-baseline gap-x-1.5 gap-y-1">
            {/* 名称可点：有材料时点它预览合并件（原先是右侧第三个图标，行里太挤） */}
            <button
              type="button"
              disabled={!completed || isTemplate}
              title={completed && !isTemplate ? '预览合并件（多个文件合并成一份 PDF）' : item.name}
              onClick={() => !isTemplate && completed && onOpenItem(item.code, true)}
              className={cn(
                'text-left text-small leading-[1.5] font-[600]',
                completed && !isTemplate ? 'transition-colors hover:text-foreground hover:underline hover:underline-offset-2' : 'cursor-default',
              )}
            >
              <span className="mr-1 text-meta font-normal text-muted-foreground/70 tabular-nums">{index}.</span>
              {item.name}
            </button>
            <Tag tone={item.required ? 'warn' : 'mute'}>{item.required ? '必填' : '可选'}</Tag>
            <Tag tone="mute">{SOURCE_LABEL[item.source] ?? item.source}</Tag>
            {/* 材料份数：admin 抬头右侧的 `(n)`，一眼看出这项归了几份（0 就不显示） */}
            {materialCount > 0 && (
              <span className="text-micro text-muted-foreground/80 tabular-nums">({materialCount})</span>
            )}
            {!completed && item.has_case_material && <Tag tone="info">可从案件材料同步</Tag>}
          </div>
        </div>

        {/* 固定 5 槽：生成类 / 重新生成 / 预览 / 上传 / 下载（见文件头「右侧动作列」） */}
        <span className="flex flex-none items-center">
          <ActionSlot>
            {/* 工作日记的正文不是模板套出来的（要从日志/服务期生成），给它单独一个入口 */}
            {isTemplate && item.template === 'lawyer_work_log' && onGenerateWorkLog && (
              <IconButton title="生成律师办案工作日记正文（落成替换词，仅常法顾问合同）" onClick={onGenerateWorkLog}>
                <FileSignature className="size-[12px]" />
              </IconButton>
            )}
            {!isTemplate && item.auto_detect === 'supervision_card' && onDetectCard && (
              <IconButton title="从合同文件里检测办案质量监督卡（自动认页并归入本项）" onClick={onDetectCard}>
                <ScanSearch className="size-[12px]" />
              </IconButton>
            )}
          </ActionSlot>
          <ActionSlot>
            {isTemplate && onGenerateDoc && (
              <IconButton title="单独重新生成这一份归档文书" onClick={onGenerateDoc}>
                <RefreshCw className="size-[12px]" />
              </IconButton>
            )}
          </ActionSlot>
          <ActionSlot>
            {/* 模板项还没生成文件，能「预览」的是模板的**替换词**（占位符 → 值） */}
            {isTemplate && (
              <IconButton title="预览替换词（看模板里的占位符会填成什么）" onClick={() => onPreviewTemplate(item)}>
                <Eye className="size-[12px]" />
              </IconButton>
            )}
          </ActionSlot>
          <ActionSlot>
            {!isTemplate && (
              <IconButton title={uploading ? '上传中…' : '上传文件到这一项'} onClick={() => onPickUpload(item.code)}>
                {uploading ? <Loader2 className="size-[12px] animate-spin" /> : <Upload className="size-[12px]" />}
              </IconButton>
            )}
          </ActionSlot>
          <ActionSlot>
            {(isTemplate || completed) && (
              <IconButton title="下载合并后的材料" onClick={() => onOpenItem(item.code, false)}>
                <Download className="size-[12px]" />
              </IconButton>
            )}
          </ActionSlot>
        </span>
      </div>

      {materialCount > 0 && (
        <ul className="flex flex-col border-t border-border-light bg-card px-2.5 py-1">
          {item.materials.map((m, i) => (
            <ArchiveMaterialRow
              key={m.id}
              material={m}
              code={item.code}
              index={i}
              busy={busy}
              onPreview={() => onPreviewMaterial(m)}
              onRequestDelete={() => onRequestDeleteMaterial(m)}
              onMoveUp={onMoveMaterial ? () => onMoveMaterial(m, -1) : undefined}
              onMoveDown={onMoveMaterial ? () => onMoveMaterial(m, 1) : undefined}
              canMoveUp={i > 0}
              canMoveDown={i < materialCount - 1}
              onMoveToItem={onMoveMaterialToItem ? (target) => onMoveMaterialToItem(m, target) : undefined}
              moveTargets={moveTargets}
              a4={a4ByMaterialId?.get(m.id)}
            />
          ))}
        </ul>
      )}
    </li>
  )
}

const SOURCE_LABEL: Record<string, string> = {
  template: '系统生成',
  contract: '合同正本',
  case: '案件材料',
  manual: '手动上传',
}

/** 状态标记：优先级见文件头注释。`completed` 由调用方传入 */
function StatusBadge({ item, completed }: { item: ArchiveChecklistItem; completed: boolean }) {
  const base = 'mt-[3px] grid size-[15px] flex-none place-items-center rounded-full border text-micro'
  if (item.template != null) {
    return (
      <span className={cn(base, 'border-status-blue/30 bg-status-blue-bg text-status-blue')} title="系统可自动生成">
        <Zap className="size-[9px]" aria-hidden />
      </span>
    )
  }
  if (completed) {
    return (
      <span className={cn(base, 'border-status-green/30 bg-status-green-bg text-status-green-fg')} title="已完成">
        <Check className="size-[10px]" aria-hidden />
      </span>
    )
  }
  if (item.auto_detect === 'supervision_card') {
    return (
      <span className={cn(base, 'border-border bg-secondary text-muted-foreground')} title="可从监督卡自动识别（点右侧扫描图标）">
        <ScanSearch className="size-[9px]" aria-hidden />
      </span>
    )
  }
  if (item.has_case_material || item.source === 'case') {
    return (
      <span className={cn(base, 'border-border bg-secondary text-muted-foreground')} title="案件材料来源">
        <ClipboardList className="size-[9px]" aria-hidden />
      </span>
    )
  }
  if (item.required) {
    return (
      <span className={cn(base, 'border-status-yellow/40 bg-status-yellow-bg text-status-yellow-fg')} title="必需项未完成">
        <AlertTriangle className="size-[9px]" aria-hidden />
      </span>
    )
  }
  return (
    <span className={cn(base, 'border-border bg-secondary text-muted-foreground/60')} title="可选项未完成">
      <span className="h-px w-[6px] bg-current" />
    </span>
  )
}

function Tag({ tone, children }: { tone: 'warn' | 'info' | 'mute'; children: React.ReactNode }) {
  const cls =
    tone === 'warn'
      ? 'border-status-yellow/30 bg-status-yellow-bg text-status-yellow-fg'
      : tone === 'info'
        ? 'border-status-blue/30 bg-status-blue-bg text-status-blue'
        : 'border-border-light bg-secondary text-muted-foreground'
  return (
    <span className={cn('rounded-tag border px-1 text-micro leading-[1.6] whitespace-nowrap', cls)}>{children}</span>
  )
}

/** 一个固定宽度的动作位：没有动作时也占位，保证各行图标落在同一列 */
function ActionSlot({ children }: { children?: React.ReactNode }) {
  return <span className="grid size-[26px] flex-none place-items-center">{children}</span>
}

function IconButton({
  title,
  onClick,
  children,
}: {
  title: string
  onClick: () => void
  children: React.ReactNode
}) {
  return (
    <button
      type="button"
      title={title}
      aria-label={title}
      className="grid size-[26px] place-items-center rounded-ctl text-muted-foreground/80 transition-colors hover:bg-secondary hover:text-foreground"
      onClick={onClick}
    >
      {children}
    </button>
  )
}
