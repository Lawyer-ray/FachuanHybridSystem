import { useEffect, useState } from 'react'
import {
  AlertTriangle,
  Check,
  ClipboardList,
  Download,
  Eye,
  FileSignature,
  FileText,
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
 * 后者在一屏 20 项时会糊成一片灰线。所以这里同样：`rounded-[6px] border` 的卡片，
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
 *
 * ═══ 演示回放的「扫描归位」行 ═══
 * `scanDocs` 只在 `?demoSection=archive` 的演出里非空：扫描仪认出来的材料直接长在这一项里，
 * 让人看见「机器自己归位」这件事发生在**清单**上，而不是面板里的一串日志。
 * 它们不可拖、不可删、不写库（见 `ScanFiledRow`）。
 */
export function ArchiveItemRow({
  index,
  item,
  busy,
  scanDocs = EMPTY_DOCS,
  a4ByMaterialId,
  onDetectCard,
  onGenerateDoc,
  onGenerateWorkLog,
  onPickUpload,
  onPreviewMaterial,
  onRequestDeleteMaterial,
  onOpenItem,
  onPreviewTemplate,
}: {
  index: number
  item: ArchiveChecklistItem
  /** 当前正在跑的按钮 key（`upload:<code>` / `delete:<id>`），用来转圈与禁用 */
  busy: string | null
  /**
   * 演示回放刚归位到这一项的文件（`?demoSection=archive` 才有）。它们**只活在这一屏**：
   * 后端没写、刷新就没，所以单独一列插在真材料后面，不混进 `item.materials`。
   */
  scanDocs?: readonly string[]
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
  /** 打开合并后的清单项文件（preview=true → 浏览器内预览，否则下载） */
  onOpenItem: (itemCode: string, preview: boolean) => void
  /** 模板项的**替换词预览**（第三种预览，走 `/documents/…/archive-preview`） */
  onPreviewTemplate: (item: ArchiveChecklistItem) => void
}) {
  const dnd = useArchiveDnd()
  const uploading = busy === `upload:${item.code}`
  const isTemplate = item.template != null
  /** 扫描归位也算「这一项有东西了」：勾、可预览、清单进度都跟着它走（演出专用） */
  const completed = item.completed || scanDocs.length > 0
  const materialCount = item.materials.length + scanDocs.length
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
        'overflow-hidden rounded-[6px] border transition-colors',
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
                'text-left text-[12.5px] leading-[1.5] font-[600]',
                completed && !isTemplate ? 'transition-colors hover:text-foreground hover:underline hover:underline-offset-2' : 'cursor-default',
              )}
            >
              <span className="mr-1 text-[11px] font-normal text-muted-foreground/70 tabular-nums">{index}.</span>
              {item.name}
            </button>
            <Tag tone={item.required ? 'warn' : 'mute'}>{item.required ? '必填' : '可选'}</Tag>
            <Tag tone="mute">{SOURCE_LABEL[item.source] ?? item.source}</Tag>
            {/* 材料份数：admin 抬头右侧的 `(n)`，一眼看出这项归了几份（0 就不显示） */}
            {materialCount > 0 && (
              <span className="text-[10.5px] text-muted-foreground/80 tabular-nums">({materialCount})</span>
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
              a4={a4ByMaterialId?.get(m.id)}
            />
          ))}
          {scanDocs.map((name) => (
            <ScanFiledRow key={name} name={name} />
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

/** 扫描归位列表的默认值：常量化，避免每次渲染都是新数组引用（props 比较用） */
const EMPTY_DOCS: readonly string[] = []

/** 状态标记：优先级见文件头注释。`completed` 由调用方传入（含演示的扫描归位） */
function StatusBadge({ item, completed }: { item: ArchiveChecklistItem; completed: boolean }) {
  const base = 'mt-[3px] grid size-[15px] flex-none place-items-center rounded-full border text-[9px]'
  if (item.template != null) {
    return (
      <span className={cn(base, 'border-status-blue/30 bg-status-blue-bg text-status-blue')} title="系统可自动生成">
        <Zap className="size-[9px]" aria-hidden />
      </span>
    )
  }
  if (completed) {
    return (
      <span className={cn(base, 'border-status-green/30 bg-status-green-bg text-status-green')} title="已完成">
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
      <span className={cn(base, 'border-status-yellow/40 bg-status-yellow-bg text-status-yellow')} title="必需项未完成">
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
      ? 'border-status-yellow/30 bg-status-yellow-bg text-status-yellow'
      : tone === 'info'
        ? 'border-status-blue/30 bg-status-blue-bg text-status-blue'
        : 'border-border-light bg-secondary text-muted-foreground'
  return (
    <span className={cn('rounded-[4px] border px-1 text-[10px] leading-[1.6] whitespace-nowrap', cls)}>{children}</span>
  )
}

/** 一个固定宽度的动作位：没有动作时也占位，保证各行图标落在同一列 */
function ActionSlot({ children }: { children?: React.ReactNode }) {
  return <span className="grid size-[26px] flex-none place-items-center">{children}</span>
}

/**
 * 演示回放刚归位进来的扫描件。**不是** `ArchiveMaterialRow`：它不可拖、不可删、没有 id
 * （后端根本没有这条，挂了也删不掉）——长得像一条材料，但只读。
 * 列宽与真材料行一一对应（手柄位 / 文件图标 / 名称 / 来源药丸 / 预览位 / 删除位），
 * 同一块里左右对齐。
 */
function ScanFiledRow({ name }: { name: string }) {
  // 挂载后下一帧再淡入：这是「它刚被扫进来」的那一下，也是唯一的动效
  const [shown, setShown] = useState(false)
  useEffect(() => {
    if (typeof window.requestAnimationFrame !== 'function') {
      setShown(true)
      return
    }
    const id = window.requestAnimationFrame(() => setShown(true))
    return () => window.cancelAnimationFrame(id)
  }, [])

  return (
    <li
      className={cn(
        'flex items-center gap-1.5 rounded-[5px] px-1 py-[2px]',
        'transition-[opacity,transform] duration-300 ease-out motion-reduce:transition-none',
        shown ? 'translate-y-0 opacity-100' : 'translate-y-[2px] opacity-0',
      )}
    >
      <span className="size-[11px] flex-none" aria-hidden />
      <FileText className="size-[11px] flex-none text-status-green/70" aria-hidden />
      <span className="min-w-0 flex-1 truncate text-[11px] leading-[1.5] text-secondary-foreground" title={name}>
        {name}
      </span>
      <span className="flex w-[52px] flex-none justify-end">
        <span className="rounded-[4px] border border-status-green/25 bg-status-green-bg px-1 text-[10px] leading-[1.6] whitespace-nowrap text-status-green">
          扫描归位
        </span>
      </span>
      <span className="size-[18px] flex-none" aria-hidden />
      <span className="size-[18px] flex-none" aria-hidden />
    </li>
  )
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
      className="grid size-[26px] place-items-center rounded-[7px] text-muted-foreground/80 transition-colors hover:bg-secondary hover:text-foreground"
      onClick={onClick}
    >
      {children}
    </button>
  )
}
