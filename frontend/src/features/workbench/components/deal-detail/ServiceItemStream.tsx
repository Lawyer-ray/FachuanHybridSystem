import { ChevronRight, FileText, Plus } from 'lucide-react'
import { useState } from 'react'

import { EmptyBlock } from '@/components/shared/AsyncState'
import { FileKindBadge } from './FileKindBadge'

/**
 * 服务事项流：本服务期内「哪天、为什么、交付了什么」。
 *
 * **为什么用它替代「文件夹」当左栏主角**：文件夹只回答「文件在哪」，而常法
 * 顾问真正要回答的是「这一年我为他做了什么、哪些还没交付」。把事项按时间
 * 排成流，交付物挂在事项行上——文件从「目录树里的一个名字」变成「某项服务的
 * 产出」，这才是律师复盘的视角。
 *
 * 版式照 53 号原型：日期 → 类型 → 事项（含对象）→ 交付物 → 状态。
 * 用表格而非卡片流：一行一事项，便于竖扫；卡片会在 30+ 事项时变成一堵墙。
 */
export interface ServiceItem {
  /** 日期（yyyy-mm-dd） */
  date: string
  /** 今天（用于高亮「今天」那一行） */
  today?: boolean
  /** 类型标签：合同 / 开庭 / 咨询 / 归档… */
  kind: string
  /** 事项名 */
  title: string
  /** 对象/说明（当事人、标的、简要） */
  detail?: string
  /** 交付物（文件名 + 定位信息），点击就地预览 */
  deliverable?: { subpath: string; name: string }
  /** 事项自己的目录（来自文件夹扫描时给出），用于展开取交付物 */
  subpath?: string
  /** 该事项目录下的交付物数量；undefined = 未统计（尚未展开过） */
  fileCount?: number
  /** 状态 */
  status: 'done' | 'doing' | 'todo'
}

const STATUS_LABEL: Record<ServiceItem['status'], string> = {
  done: '已交付',
  doing: '进行中',
  todo: '待办',
}
const STATUS_CLS: Record<ServiceItem['status'], string> = {
  done: 'text-secondary-foreground/70',
  doing: 'text-foreground font-[700]',
  todo: 'text-muted-foreground/60',
}

/**
 * 状态格：**正常态（已交付）只留一个灰点，只有例外才写字**。
 *
 * 一张 13 行的表如果 13 行全是「已交付」，那一列的信息量是 0，而且是**双重编码**——
 * 左边的「N 个文件」已经说过同一件事（`serviceItemStatus` 的判据就是 fileCount > 0）。
 * 参考 new-litigation-visualization 的两条纪律：默认态用最少墨（`skin.css:110` 未确认态
 * 是一个 13px 空心环、连字都不写），只有偏离默认才出带底 pill（`:111`）；
 * 计数只在表头说一次，行里不重复（`skin.js:101`）。
 *
 * 文字没有丢：`sr-only` 保证读屏与既有断言照旧读到「已交付」。
 */
function StatusCell({ status }: { status: ServiceItem['status'] }) {
  if (status === 'done') {
    return (
      <td className="px-5 py-2.5 text-right align-baseline max-[680px]:ml-auto max-[680px]:p-0">
        <span className="sr-only">{STATUS_LABEL.done}</span>
        <span
          aria-hidden
          title={STATUS_LABEL.done}
          className="inline-block size-[5px] rounded-full bg-muted-foreground/35 align-middle"
        />
      </td>
    )
  }
  return (
    <td
      className={
        'px-5 py-2.5 text-right align-baseline text-meta font-[600] max-[680px]:ml-auto max-[680px]:p-0 ' +
        STATUS_CLS[status]
      }
    >
      {STATUS_LABEL[status]}
    </td>
  )
}

/** 单行：事项 + 可展开的交付物清单 */
function ItemRow({
  it,
  loadFiles,
  onOpenDeliverable,
}: {
  it: ServiceItem
  loadFiles?: (subpath: string) => Promise<Array<{ name: string; subpath: string; size: number }>>
  onOpenDeliverable?: (f: { subpath: string; name: string }) => void
}) {
  const [open, setOpen] = useState(false)
  const [files, setFiles] = useState<Array<{ name: string; subpath: string; size: number }> | null>(null)
  const [loading, setLoading] = useState(false)
  /** 上一次取交付物失败：失败不写 files，否则 `if (files) return` 会把失败永久缓存成空 */
  const [loadFailed, setLoadFailed] = useState(false)
  const expandable = !!loadFiles && !!it.subpath && (it.fileCount ?? 0) > 0

  const load = async () => {
    if (!loadFiles || !it.subpath) return
    setLoading(true)
    setLoadFailed(false)
    try {
      setFiles(await loadFiles(it.subpath))
    } catch {
      setLoadFailed(true)
    } finally {
      setLoading(false)
    }
  }

  const toggle = async () => {
    if (!expandable || !loadFiles || !it.subpath) return
    if (open) {
      setOpen(false)
      return
    }
    setOpen(true)
    if (files) return
    await load()
  }

  return (
    <>
      <tr
        className={
          'border-t border-border/60 max-[680px]:flex max-[680px]:flex-wrap max-[680px]:items-baseline max-[680px]:gap-x-2 max-[680px]:gap-y-1 max-[680px]:px-3.5 max-[680px]:py-2.5 ' +
          (expandable ? 'cursor-pointer hover:bg-secondary/40' : 'hover:bg-secondary/20')
        }
        onClick={() => void toggle()}
      >
        <td
          className={
            // whitespace-nowrap：日期是 `2026-10-17` 这类不可断的短串，允许换行
            // 会把它拆成两行（列宽被浏览器按内容比例压时必然发生），读起来断成两截
            'whitespace-nowrap px-5 py-2.5 align-baseline text-small tabular-nums max-[680px]:p-0 max-[680px]:text-meta ' +
            (it.today ? 'font-[650] text-status-red-fg' : 'text-muted-foreground')
          }
        >
          {/* 完整日期：截成 06-09 会丢掉年份，跨年度服务期（如 2026-03 至
              2027-03）里同一月日可能指两年，必须带年 */}
          {it.date || '—'}
          {it.today && <div className="text-micro max-[680px]:ml-1 max-[680px]:inline">今天</div>}
        </td>
        <td className="py-2.5 align-baseline max-[680px]:p-0">
          {/* 原来每行一个 `border + bg-secondary` 的小 chip：13 行就是 13 个灰盒子，
              而这一列只有「办案 / 往来」两种值时，盒子并不增加任何信息。降为纯文字，
              表格的分隔交给行线——参考 build_brief 大事记简表「表内只画横线、不画竖线」 */}
          <span className="whitespace-nowrap text-micro text-muted-foreground">{it.kind}</span>
        </td>
        <td className="py-2.5 align-baseline max-[680px]:order-4 max-[680px]:w-full max-[680px]:basis-full max-[680px]:p-0">
          <div className="flex items-center gap-1 font-[620]">
            {expandable && (
              <ChevronRight
                className={'size-3 flex-none text-muted-foreground transition-transform ' + (open ? 'rotate-90' : '')}
              />
            )}
            <span className="min-w-0 break-words">{it.title || <span className="text-muted-foreground/70">未命名事项</span>}</span>
          </div>
          {it.detail && <div className="mt-0.5 text-meta break-words text-muted-foreground">{it.detail}</div>}
        </td>
        <td className="py-2.5 align-baseline max-[680px]:order-5 max-[680px]:w-full max-[680px]:basis-full max-[680px]:p-0">
          {it.fileCount ? (
            <span className="text-small text-secondary-foreground max-[680px]:text-meta">{it.fileCount} 个文件</span>
          ) : (
            <span className="text-meta text-muted-foreground/50">—</span>
          )}
        </td>
        <StatusCell status={it.status} />
      </tr>

      {open && (
        <tr className="border-t border-border-light bg-secondary/20 max-[680px]:block max-[680px]:px-3.5 max-[680px]:py-2">
          <td className="max-[680px]:hidden" />
          <td colSpan={4} className="py-2 pr-5 max-[680px]:block max-[680px]:p-0">
            {loading ? (
              <span className="text-meta text-muted-foreground">读取交付物…</span>
            ) : files && files.length > 0 ? (
              <div className="flex flex-wrap gap-x-4 gap-y-1.5">
                {files.map((f) => (
                  <button
                    key={f.subpath}
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation()
                      onOpenDeliverable?.({ subpath: f.subpath, name: f.name })
                    }}
                    className="inline-flex max-w-full min-w-0 items-center gap-1.5 text-left text-small text-secondary-foreground transition-colors hover:text-foreground sm:max-w-[320px]"
                    title={f.name}
                  >
                    <FileKindBadge name={f.name} />
                    <span className="truncate underline decoration-border underline-offset-[3px]">{f.name}</span>
                  </button>
                ))}
              </div>
            ) : (
              <>
                <span className="text-meta text-muted-foreground">该事项下没有文件（只有子目录或为空）</span>
                {loadFailed && (
                  <button
                    type="button"
                    className="ml-2 cursor-pointer text-meta underline underline-offset-3"
                    onClick={() => void load()}
                  >
                    重试
                  </button>
                )}
              </>
            )}
          </td>
        </tr>
      )}
    </>
  )
}

export function ServiceItemStream({
  items,
  note,
  onAdd,
  sourceSubpath,
  candidates,
  onChangeSource,
  error,
  isLoading,
  loadFiles,
  onOpenDeliverable,
}: {
  items: ServiceItem[]
  /** 表尾说明（服务期范围等） */
  note?: string
  onAdd?: () => void
  /** 当前读的事项源目录（自动识别出来的「办案」或用户指定的） */
  sourceSubpath?: string | null
  /** 可选的候选源目录（根层子目录） */
  candidates?: Array<{ name: string; subpath: string }>
  /** 换一个事项源目录；传 null 表示回到自动识别 */
  onChangeSource?: (subpath: string | null) => void
  /** 目录读失败的原因（与「目录是空的」必须分开显示） */
  error?: string | null
  isLoading?: boolean
  /**
   * 展开某事项时取交付物（懒加载）。不传则事项行不可展开。
   *
   * 做成回调而不是一次性全量预取：一份顾问合同常有 30+ 事项，全取就是
   * 30 次目录扫描；真正会被展开的通常只有一两个。
   */
  loadFiles?: (subpath: string) => Promise<Array<{ name: string; subpath: string; size: number }>>
  /** 点交付物文件 → 就地预览 */
  onOpenDeliverable?: (f: { subpath: string; name: string }) => void
}) {
  /** 全部同一状态时把「已交付」收到表头说一次（见 StatusCell 的注释） */
  const allDelivered = items.length > 0 && items.every((i) => i.status === 'done')
  return (
    <div className="rounded-panel border border-border bg-card shadow-sm">
      <div className="flex flex-wrap items-center gap-x-2.5 gap-y-2 px-5 pt-3.5 max-[680px]:px-3.5">
        <b className="text-body font-[680]">服务事项</b>
        <span className="rounded-full bg-secondary px-2 text-meta font-[600] leading-[18px] text-muted-foreground tabular-nums">
          {items.length}
        </span>
        {/* 全部同一状态时在这里说一次，行里就不再重复——参考 `skin.js:101`「计数在表头出现一次、
            行里不重复」。这是把状态列清空成灰点的前提：信息没有丢，只是搬到了更该在的位置 */}
        {allDelivered && <span className="text-meta text-muted-foreground/70">全部已交付</span>}
        {/* 标题区只留选择器：目录名已在选择器里显示，再写一遍「本年度 · 3-办案」
            是同一信息说两遍；「本年度」由下方 note 的服务期范围表达更准确 */}

        {onChangeSource && candidates && candidates.length > 0 && (
          <select
            value={sourceSubpath ?? ''}
            onChange={(e) => onChangeSource(e.target.value || null)}
            title="事项从哪个目录读取（目录名即事项名，前缀日期即发生日）"
            className="h-[24px] max-w-[160px] cursor-pointer truncate rounded-ctl border border-border bg-card px-1.5 text-meta text-secondary-foreground"
          >
            <option value="">自动（找「办案」目录）</option>
            {candidates.map((c) => (
              <option key={c.subpath} value={c.subpath}>
                {c.name}
              </option>
            ))}
          </select>
        )}
        {onAdd && (
          <button
            type="button"
            onClick={onAdd}
            className="ml-auto inline-flex h-[27px] items-center gap-1 rounded-ctl border border-border bg-card px-2.5 text-meta font-[550] text-secondary-foreground transition-colors hover:bg-secondary"
          >
            <Plus className="size-3.5" />
            记事项
          </button>
        )}
      </div>

      {error && (
        <div className="mx-5 mt-2 rounded-ctl border border-destructive/30 bg-destructive/5 px-2.5 py-1.5 text-meta leading-[1.6] text-destructive">
          目录读取失败：{error}——这不等于「没有事项」，先看绑定根是否还在、目录是否被移走。
        </div>
      )}

      {items.length === 0 ? (
        <EmptyBlock className="px-5 py-6 text-small leading-relaxed">
          {isLoading ? (
            '正在读取事项目录…'
          ) : sourceSubpath ? (
            '该目录下还没有事项。按「日期-事项」建子文件夹，这里就会自动列出来。'
          ) : (
            <>
              没有找到「办案」目录。
              <br />
              在上方下拉里指定一个事项目录，或在合同文件夹里新建「3-办案」。
            </>
          )}
        </EmptyBlock>
      ) : (
        <div className="mt-1 overflow-x-auto" tabIndex={0} role="region" aria-label="服务事项表">
          <table className="w-full min-w-[540px] table-fixed border-collapse text-body max-[680px]:block max-[680px]:min-w-0">
            <thead className="max-[680px]:hidden">
              {/* 表头下线 `border-border` 比行间线 `border-border/60` 重一档：
                  参考 table.chron 的做法（表头 .16 黑、行间 .08 黑），层次靠线的两档，不靠底色 */}
              <tr className="border-b border-border text-meta text-muted-foreground/70">
                <th className="w-[116px] px-5 py-2 text-left font-[600] tracking-[0.03em]">日期</th>
                <th className="w-[68px] py-2 text-left font-[600] tracking-[0.03em]">类型</th>
                <th className="py-2 text-left font-[600] tracking-[0.03em]">事项</th>
                <th className="py-2 text-left font-[600] tracking-[0.03em]">交付物</th>
                <th className="w-[84px] px-5 py-2 text-right font-[600] tracking-[0.03em]">状态</th>
              </tr>
            </thead>
            <tbody className="max-[680px]:block">
              {items.map((it, i) => (
                <ItemRow key={`${it.date}-${i}`} it={it} loadFiles={loadFiles} onOpenDeliverable={onOpenDeliverable} />
              ))}
            </tbody>
          </table>
        </div>
      )}

      {note && (
        <div className="border-t border-border-light px-5 py-2.5 text-meta text-muted-foreground max-[680px]:px-3.5">
          <FileText className="mr-1 inline size-3 align-[-2px]" />
          {note}
        </div>
      )}
    </div>
  )
}
