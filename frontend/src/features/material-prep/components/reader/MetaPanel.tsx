import { useState } from 'react'
import { Plus, Trash2, Link2, Sparkles, LoaderCircle } from 'lucide-react'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { FIELD_LIB } from '../../constants'
import {
  columnAnomaliesOf,
  degeneratePagesOf,
  docHintPagesOf,
  docTodosOf,
  graphicPagesOf,
} from '../../draft'
import type {
  DraftState,
  EngineDisagreement,
  Inconsistency,
  InfoField,
  PageQualityByMi,
  Segment,
} from '../../types'
import type { MetaOps } from './reader-ops'
import { cn } from '@/lib/utils'
import { PartyPicker } from './PartyPicker'
import { SegmentMarkdown } from './SegmentMarkdown'
import { useMetaWidth } from './use-meta-width'

/** 字段的 placeholder：把「多个用、分隔」这类提示并进去，不再在标签旁常驻一行小字 */
function placeholderOf(f: InfoField): string | undefined {
  if (!f.hint) return f.ph
  return f.ph ? `${f.ph}，${f.hint}` : f.hint
}

/**
 * 本段覆盖到、但没有定位框的页与逐页成因（`page_quality.no_bbox_pages` / `no_bbox_reason`）。
 *
 * 按 `seg.refs` 的位置取、按 `ref.mi` 查**那一份**的质量：一个包可以有多份 PDF，页号各自
 * 从 1 开始，只按页号对账会把「A 份 P5 没有坐标」贴到 B 份的 P5 上。这里只做「哪几页属于
 * 本段、为什么没有坐标」这一层过滤；按页挂到正文里由 `SegmentMarkdown` 负责。
 */
function noBboxOf(
  seg: Segment | undefined,
  byMi: PageQualityByMi | null,
): { pages: number[]; reason: Record<string, string> } {
  const pages: number[] = []
  const reason: Record<string, string> = {}
  if (!seg || !byMi) return { pages, reason }
  for (const ref of seg.refs) {
    const quality = byMi[String(ref.mi)]
    if (!quality?.no_bbox_pages?.includes(ref.p)) continue
    pages.push(ref.p)
    const code = quality.no_bbox_reason?.[String(ref.p)]
    if (code) reason[String(ref.p)] = code
  }
  return { pages, reason }
}

/** 右栏「材料信息」：便签式字段卡。
 *
 *  标签旁只留两个图标（标来源 / 删除），删除悬停才显形；「便签，不是表单」那句说明
 *  只在一条都没记时作为空态出现，记了第一条它就该让位。 */
export function MetaPanel({
  draft,
  pageQualityByMi = null,
  onGotoPage,
  pickInfo,
  onSetPickInfo,
  ops,
  focusedSeg,
  mdOpen,
  onToggleMdOpen,
  focusedBlockKey,
  onLocateBlock,
  editRequestKey,
  editRequestSeed = null,
  onEditRequestHandled,
  onEditBlockApplied,
  narrow = false,
  engineItems = [],
  engineKeys = [],
  engineChecked = [],
  onToggleEngineChecked,
  onJumpEngine,
  onAdoptEngine,
  onEditEngine,
  inconsistencies = [],
  onRedetectParties,
  redetectBusy = false,
}: {
  draft: DraftState
  /** 按源（mi）存的页级质量统计（旧任务没有）：用于正文面板逐页的「含图纸 / 证件缺字段」提示 */
  pageQualityByMi?: PageQualityByMi | null
  /** 从质量提示条跳原页（滚到该页 + 滚到该段） */
  onGotoPage?: (si: number, p: number) => void
  pickInfo: number
  onSetPickInfo: (i: number) => void
  ops: MetaOps
  /** 当前聚焦的段（Markdown 面板跟着它走，与左栏高亮同一口径） */
  focusedSeg: number
  mdOpen: boolean
  onToggleMdOpen: () => void
  focusedBlockKey: string | null
  onLocateBlock: (key: string | null) => void
  /** 页面框双击过来的「进入修改」请求（消费后由调用方清空） */
  editRequestKey?: string | null
  /** 进入修改态时要预填的文本（「两个引擎都不对」时用该侧全文作起点） */
  editRequestSeed?: string | null
  /** 正文某一行保存后触发（用于「采用→编辑→保存」后自动勾选该条分歧已核对） */
  onEditBlockApplied?: () => void
  onEditRequestHandled?: () => void
  /** 窄屏时右栏是抽屉，宽度由抽屉 CSS 决定，拖拽手柄不渲染 */
  narrow?: boolean
  /** 全卷引擎分歧（内联区会按当前段页范围过滤后显示在正文上方） */
  engineItems?: EngineDisagreement[]
  /** 与 `engineItems` 一一对应的唯一键 */
  engineKeys?: string[]
  engineChecked?: string[]
  onToggleEngineChecked?: (key: string, checked: boolean) => void
  onJumpEngine?: (pageNo: number, key: string) => void
  /** 采用某一侧引擎的文本写回正文 */
  onAdoptEngine?: (pageNo: number, text: string, disagreeKey?: string) => void
  /** 「修改」：两侧都不对时进编辑态，预填主引擎文本 */
  onEditEngine?: (pageNo: number, text: string, disagreeKey?: string) => void
  /** 全卷不一致统计：用于「更推荐改成什么」 */
  inconsistencies?: Inconsistency[]
  /** 重跑当事人识别：只覆盖机填值（src=自动识别），律师手填的不动 */
  onRedetectParties?: () => void
  redetectBusy?: boolean
}) {
  const [showLib, setShowLib] = useState(false)
  // 栏宽可拖拽调整，跨会话记在 localStorage（纯显示偏好，不进草稿）
  const metaWidth = useMetaWidth(narrow)
  // 段数会变（切/并/删），focus 可能落在越界下标上；锁定到有效段，避免编辑写到别的段
  const si = Math.min(Math.max(focusedSeg, 0), Math.max(draft.segs.length - 1, 0))
  // armed 记**字段名**而非下标：先 arm 一行、再删掉前面的空值行会让下标整体前移，
  // 按下标比较会让「确认删除」落到别的字段上（误删有内容字段）。f.k 在字段库去重下唯一。
  const [armDel, setArmDel] = useState<string | null>(null)
  const unavailable = new Set(draft.infos.map((f) => f.k))
  const libRest = FIELD_LIB.filter((f) => !unavailable.has(f.k))
  // 本段覆盖的证件页：缺字段按页号从 doc_missing 补齐（提示条要说「缺什么」，
  // 光说「这页是身份证」律师还得自己去核对）。全卷算一次，不按页重复遍历。
  // 键带源（`${mi}:${页}`）：多份 PDF 的页号各自从 1 开始，只按页号对账会把 A 份的缺字段贴到 B 份
  const todosByPage = new Map(docTodosOf(pageQualityByMi).map((t) => [`${t.mi}:${t.page}`, t]))
  const docPages = docHintPagesOf(draft.segs[si], pageQualityByMi).map(({ mi, page, doc }) => ({
    page,
    doc,
    missing: todosByPage.get(`${mi}:${page}`)?.missing,
  }))
  // 页级识别风险（退化页 / 列数突变页）：与上面 docPages 同口径，按 `seg.refs` 实时求交集。
  // 旧任务的草稿没有 pageAnomalyByMi（undefined），派生函数都给空 → 正文里一条提示都不多。
  // 按 `ref.mi` 查对应源的信号：一次索引构建 + 一次 refs 遍历，不按页号跨源乱配。
  const anomalyByMi = draft.pageAnomalyByMi ?? null
  const degeneratePages = degeneratePagesOf(draft.segs[si], anomalyByMi)
  const columnAnomalies = columnAnomaliesOf(draft.segs[si], anomalyByMi)
  // 无坐标页：与上面几类同口径（本段覆盖的页 + 按 ref.mi 查源），旧草稿没有这两个键 → 空
  const noBbox = noBboxOf(draft.segs[si], pageQualityByMi)

  return (
    <aside
      className="relative flex h-full flex-none flex-col gap-3 overflow-y-auto border-l border-border bg-card p-3"
      // 窄屏是抽屉：宽度由抽屉 CSS 固定，不跟随拖拽值（否则会漏出屏幕）
      style={narrow ? undefined : { width: metaWidth.width }}
    >
      {/* 拖拽手柄：贴左缘（右栏靠屏幕右边，把手放右侧不可达）。
          宽 5px 命中区 + 视觉 1px 线，hover/拖拽时显形提示"可以拖" */}
      {!narrow && (
        <div
          role="separator"
          aria-orientation="vertical"
          aria-label="拖动调整右侧栏宽度"
          onPointerDown={metaWidth.onPointerDown}
          onPointerMove={metaWidth.onPointerMove}
          onPointerUp={metaWidth.endDrag}
          onPointerCancel={metaWidth.endDrag}
          className="group absolute inset-y-0 -left-[3px] z-10 w-[7px] cursor-col-resize touch-none select-none"
        >
          <div className="absolute inset-y-0 left-[3px] w-px bg-transparent transition-colors group-hover:bg-status-blue group-active:bg-status-blue/80" />
        </div>
      )}

      {/* Markdown 正文：分歧由它内部按页挂到对应行之前（P4 的疑问就在 P4 正文上方），
          不再集中堆在栏顶——那样 6 条就把正文推到屏幕外，也看不出对应哪一页。
          放在字段卡之前：先看机器读到了什么，再决定填哪些字段。 */}
      <SegmentMarkdown
        seg={draft.segs[si] ?? null}
        open={mdOpen}
        onToggleOpen={onToggleMdOpen}
        focusedBlockKey={focusedBlockKey}
        onLocateBlock={onLocateBlock}
        editRequestKey={editRequestKey}
        editRequestSeed={editRequestSeed}
        onEditRequestHandled={onEditRequestHandled}
        engineItems={engineItems}
        engineKeys={engineKeys}
        engineChecked={engineChecked}
        onToggleEngineChecked={onToggleEngineChecked}
        onJumpEngine={onJumpEngine}
        onAdoptEngine={onAdoptEngine}
        onEditEngine={onEditEngine}
        inconsistencies={inconsistencies}
        onEditMarkdown={(md) => ops.editMarkdown(si, md)}
        onEditBlock={(key, text) => {
          ops.editBlock(si, key, text)
          onEditBlockApplied?.()
        }}
        onRemoveBlock={(key) => ops.removeBlock(si, key)}
        graphicPages={graphicPagesOf(draft.segs[si], pageQualityByMi)}
        docPages={docPages}
        degeneratePages={degeneratePages}
        columnAnomalies={columnAnomalies}
        noBboxPages={noBbox.pages}
        noBboxReason={noBbox.reason}
        onGotoPage={onGotoPage ? (p) => onGotoPage(si, p) : undefined}
      />

      <h4 className="px-1 text-body font-medium">材料信息</h4>

      {draft.infos.length === 0 && (
        <p className="px-1 text-meta leading-relaxed text-muted-foreground">
          便签，不是表单。想记就记，一条不记也能继续。
        </p>
      )}

      {draft.infos.map((f, di) => {
        const picking = pickInfo === di
        const armed = armDel === f.k
        return (
          <div key={f.k} className="group flex flex-col gap-1.5 rounded-panel border border-border bg-card p-2.5">
            <div className="flex items-center gap-1">
              <span className="text-small font-medium">{f.k}</span>
              <span className="ml-auto" />
              {/* 重新识别当事人：自动识别只在分段完成时跑一次，识别错了否则只能
                  手动清空字段再重跑整个 OCR（回填规则是「只填空字段」）。
                  只对当事人这两个字段显示 —— 其余字段没有机器识别结果可重跑。 */}
              {onRedetectParties && (f.k === '委托人' || f.k === '对方当事人') && (
                <button
                  type="button"
                  onClick={onRedetectParties}
                  disabled={redetectBusy}
                  title="重新识别当事人：按材料正文 + 客户库重算，覆盖机器填的值（手填的不动）"
                  aria-label="重新识别当事人"
                  className="tap-expand grid h-5 w-5 place-items-center rounded text-muted-foreground/70 transition-colors hover:bg-secondary hover:text-foreground disabled:opacity-60"
                >
                  {redetectBusy ? (
                    <LoaderCircle className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Sparkles className="h-3.5 w-3.5" />
                  )}
                </button>
              )}
              {/* 标来源：图标即入口；取字态下亮琥珀，顶部提示条负责解释怎么做 */}
              <button
                type="button"
                onClick={() => onSetPickInfo(picking ? -1 : di)}
                title={picking ? '取字中：在页面上点一页或拖一个框；再点取消' : '标来源：在页面上点一页 / 拖框取字'}
                aria-label={picking ? '取消标来源' : '标来源'}
                aria-pressed={picking}
                className={cn(
                  'tap-expand grid h-5 w-5 place-items-center rounded transition-colors',
                  picking ? 'bg-status-yellow-bg text-status-yellow-fg' : 'text-muted-foreground/70 hover:bg-secondary hover:text-foreground',
                )}
              >
                <Link2 className="h-3.5 w-3.5" />
              </button>
              {/* 删除：悬停 / 聚焦 / 已 arm 才显形；触屏无 hover 常显 */}
              <button
                type="button"
                title="删除这个字段"
                aria-label="删除这个字段"
                onClick={() => {
                  if (armed) {
                    ops.removeInfo(di)
                    setArmDel(null)
                  } else if (f.v) {
                    setArmDel(f.k)
                  } else {
                    ops.removeInfo(di)
                  }
                }}
                onBlur={() => setArmDel(null)}
                className={cn(
                  'tap-expand grid h-5 w-5 place-items-center rounded text-muted-foreground/50 opacity-0 transition-opacity hover:text-destructive focus-visible:opacity-100 group-hover:opacity-100 [@media(hover:none)]:opacity-100',
                  armed && 'bg-destructive/10 text-destructive opacity-100',
                )}
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </div>

            {f.opts ? (
              <select
                value={f.v}
                onChange={(e) => ops.setValue(di, e.target.value)}
                className="h-8 rounded-card border border-input bg-background px-2 text-body outline-none pointer-coarse:h-11"
              >
                <option value="">— 选择 —</option>
                {f.opts.map((o) => (
                  <option key={o} value={o}>
                    {o}
                  </option>
                ))}
              </select>
            ) : f.ta ? (
              <Textarea
                rows={2}
                placeholder={placeholderOf(f)}
                value={f.v}
                onChange={(e) => ops.setValue(di, e.target.value)}
                className="resize-none text-body"
              />
            ) : f.k === '委托人' || f.k === '对方当事人' || f.k === '受益人' ? (
              <PartyPicker
                value={f.v}
                onChange={(v) => ops.setValue(di, v)}
                placeholder={placeholderOf(f)}
                isOurClient={f.k !== '对方当事人'}
              />
            ) : (
              <Input
                placeholder={placeholderOf(f)}
                value={f.v}
                onChange={(e) => ops.setValue(di, e.target.value)}
                className="h-8 text-body"
              />
            )}

            {f.src && (
              <span className="truncate text-meta tabular-nums text-muted-foreground" title={`来源：${f.src}`}>
                来源 {f.src}
              </span>
            )}
          </div>
        )
      })}

      {/* 记一项 */}
      <div className="flex flex-col gap-1">
        <button
          type="button"
          onClick={() => setShowLib((v) => !v)}
          className="flex items-center gap-1 rounded-full border border-dashed border-border px-2.5 py-1 text-small text-secondary-foreground hover:border-input hover:bg-secondary"
        >
          <Plus className="h-3.5 w-3.5" />
          记一项
        </button>
        {showLib && (
          <div className="flex flex-wrap gap-1">
            {libRest.length === 0 && <span className="text-meta text-muted-foreground">字段库已用完</span>}
            {libRest.map((f) => (
              <button
                key={f.k}
                type="button"
                onClick={() => {
                  ops.addInfo(f)
                  setShowLib(false)
                }}
                className="rounded-full border border-border bg-card px-2.5 py-0.5 text-small text-secondary-foreground hover:bg-secondary"
              >
                {f.k}
              </button>
            ))}
          </div>
        )}
      </div>
    </aside>
  )
}
