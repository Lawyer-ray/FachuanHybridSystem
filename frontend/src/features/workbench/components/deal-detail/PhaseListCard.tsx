import { useEffect, useState } from 'react'
import { toast } from 'sonner'

import { StatCell, StatStrip } from './nonlit/nonlit-stat'
import { phaseTally } from './special-phase-tally'
import { stagesToDraft } from './phase-draft-from-stages'
import { PHASE_DESIGN_APPLY_EVENT, type PhaseDesignApplyDetail } from './phase-design-events'
import { addDeliverable } from './special-phase-crud'
import { PhaseAddDeliverableDialog, PhaseDraftDialog } from './PhaseCreateDialogs'
import { PhaseDesignDialog } from './PhaseDesignDialog'
import { PhaseTable } from './PhaseTable'
import { flattenTree, renamePhase, toggleOpen, type PhaseDeliverable, type PhaseNode } from './special-phase-tree'
import { Card } from './ui'

/**
 * 「阶段与交付物」卡：卡片头（读数条 + 三个创建动作）+ 真表格 + 脚注。
 *
 * **读数条为什么在这里**：原先屏上另有一张只读的「阶段进度」卡
 * （`SpecialProgressCard`），它在上半截画 5 个数字、下半截又画了一遍逐阶段清单——
 * 那截清单与下面的 `PhaseTable` 是同一棵树（同名字 / 同状态 / 同一批交付物），
 * 且不可点不可改，等于同一屏两份阶段清单；更糟的是它的「交付物 0/0」与表脚注的
 * 「已完成 0/2」（数的是**阶段**）并排出现，同一个位置两种分母。
 * 2026-12 整体并入这里：数字挂在表头上，一屏只剩一份清单，「表在哪、读数就在哪」。
 *
 * 三个动作都是**创建**，没有导航型按钮（项目红线：按钮只剩创建）：
 * - 设计阶段 → 960 宽的两栏编辑器（手工 / AI 对话两页签）；
 * - 从 0 起草 → 落到选中阶段 + 直接进编辑器（律师此刻要的是「马上改」）；
 * - 新增交付物 → 只加一行「待起草」的计划项，不改阶段结构。
 *
 * **卡头那个下拉不是导航**：阶段目录的根只认「办案」（自动识别），认不出或律师
 * 想换个目录时在这里指定。没有它，合同里没有「办案」夹的专项项目就只剩一句
 * 「没有阶段」——而阶段是律师自己排的，不该被目录命名卡住。
 */
export function PhaseListCard({
  tree,
  saving,
  isLoading,
  endpointNote,
  fileCountOf,
  onTreeChange,
  onSave,
  onOpenDeliverable,
  onDraftInto,
  note,
  stageRoot = null,
  stageRootCandidates = [],
  onChangeStageRoot,
  dirErrors = [],
  contractId = null,
  dealTitle = '',
}: {
  tree: PhaseNode[]
  saving: boolean
  isLoading: boolean
  /** 阶段接口不可用时的提示（端点未上线也能继续设计，只是不落库） */
  endpointNote: string | null
  fileCountOf: (node: PhaseNode) => number
  /** 表格内的即时改动（折叠 / 改名 / 新增计划项）：本地生效并落库 */
  onTreeChange: (next: PhaseNode[]) => void
  /** 设计器保存（整树提交，与即时改动同一落库入口） */
  onSave: (next: PhaseNode[]) => void
  onOpenDeliverable: (d: PhaseDeliverable) => void
  /** 「＋ 起草」/「从 0 起草」：落到某阶段的计划项，并打开编辑器 */
  onDraftInto: (phaseKey: string, name: string) => void
  note?: string
  /** 阶段所在的目录（自动认「办案」或律师指定）；null = 还没找到 */
  stageRoot?: string | null
  /** 根层目录候选（「换个目录」下拉） */
  stageRootCandidates?: Array<{ name: string; subpath: string }>
  /** 手动指定阶段根目录（null 回到自动） */
  onChangeStageRoot?: (subpath: string | null) => void
  /** 读不到的阶段目录（读失败不能画成「还没交东西」） */
  dirErrors?: string[]
  /** 透传给设计阶段弹窗：交给 Bot 时要带项目和合同 id */
  contractId?: number | null
  dealTitle?: string
}) {
  const [designOpen, setDesignOpen] = useState(false)
  const [draftOpen, setDraftOpen] = useState(false)
  const [addOpen, setAddOpen] = useState(false)
  /** 起草 / 新增交付物的默认目标阶段（「＋ 起草」在自己行上时选自己） */
  const [targetKey, setTargetKey] = useState<string | null>(null)
  /** Bot 通过 `ui_phase_design_apply` 写回来的草稿（null = 没有） */
  const [appliedSeed, setAppliedSeed] = useState<PhaseNode[] | null>(null)

  /**
   * Bot 改草稿的落点：执行器只广播一个 window 事件（它在 copilot 那一侧跑），
   * 这里把它变成「草稿 + 打开弹窗」。不落库——保存仍由律师点「保存阶段」。
   */
  useEffect(() => {
    const onApply = (e: Event) => {
      const stages = (e as CustomEvent<PhaseDesignApplyDetail>).detail?.stages
      if (!stages || stages.length === 0) return
      setAppliedSeed(stagesToDraft(stages))
      setDesignOpen(true)
    }
    window.addEventListener(PHASE_DESIGN_APPLY_EVENT, onApply)
    return () => window.removeEventListener(PHASE_DESIGN_APPLY_EVENT, onApply)
  }, [])
  const flat = flattenTree(tree)
  /** 读数与表格同源于 `tree`（同一个 `phaseTally`），所以永远不会「上面 5 个、下面 7 行」 */
  const t = phaseTally(tree)
  /** 阶段根目录名（空态文案里要用它说「在这个夹子下面建」） */
  const rootName = stageRoot ? (stageRoot.split('/').pop() ?? stageRoot) : ''

  const openCreate = (key: string | null, which: 'draft' | 'add') => {
    const leaves = flat.filter((x) => x.node.folders.length === 0)
    setTargetKey(key ?? leaves[0]?.node.key ?? flat[0]?.node.key ?? null)
    if (which === 'draft') setDraftOpen(true)
    else setAddOpen(true)
  }

  return (
    <Card>
      <div className="px-5 pt-3.5 pb-0 max-[680px]:px-3.5">
        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-2">
          <b className="text-body font-[680]">阶段与交付物</b>
          <span className="text-meta text-muted-foreground/70 max-[680px]:hidden">双击改名 · 目录名即文件夹名</span>
          {/* 阶段根选择器：默认自动认「办案」，认不出时它是律师唯一的出口 */}
          {onChangeStageRoot && stageRootCandidates.length > 0 && (
            <select
              value={stageRoot ?? ''}
              onChange={(e) => onChangeStageRoot(e.target.value || null)}
              title="阶段从哪个目录读取：该目录下的子文件夹就是阶段（序号-阶段名）"
              aria-label="阶段所在目录"
              className="h-[24px] max-w-[150px] cursor-pointer truncate rounded-ctl border border-border bg-card px-1.5 text-meta text-secondary-foreground"
            >
              <option value="">自动（找「办案」目录）</option>
              {stageRootCandidates.map((c) => (
                <option key={c.subpath} value={c.subpath}>
                  {c.name}
                </option>
              ))}
            </select>
          )}
          <span className="ml-auto flex flex-wrap gap-1.5 max-[680px]:ml-0 max-[680px]:w-full">
            <CardBtn onClick={() => setDesignOpen(true)}>✎ 设计阶段</CardBtn>
            <CardBtn onClick={() => openCreate(null, 'draft')}>✦ 从 0 起草</CardBtn>
            <CardBtn onClick={() => openCreate(null, 'add')}>＋ 新增交付物</CardBtn>
          </span>
        </div>

        {/* 空树 / 读取中都不画读数条：`0%` 会被读成「有阶段、一个都没做完」，
            而真相是「还没设计阶段」——那是下面空态文案要说的事。 */}
        {!isLoading && t.phases > 0 && (
          <StatStrip className="mt-2.5 grid-cols-2 sm:grid-cols-5">
            <StatCell label="阶段" value={String(t.phases)} />
            <StatCell label="已完成" value={String(t.done)} tone={t.done > 0 ? 'green' : undefined} />
            <StatCell label="进行中" value={String(t.doing)} tone={t.doing > 0 ? 'blue' : undefined} />
            <StatCell
              label="交付物"
              value={`${t.delivered}/${t.deliverables}`}
              tone={t.deliverables > 0 && t.delivered === t.deliverables ? 'green' : undefined}
            />
            <StatCell label="阶段完成度" value={`${t.pct}%`} tone={t.pct === 100 ? 'green' : t.pct > 0 ? 'blue' : undefined} />
          </StatStrip>
        )}
      </div>

      {dirErrors.length > 0 && !isLoading && (
        <div className="mx-5 mt-2 rounded-ctl border border-destructive/30 bg-destructive/5 px-2.5 py-1.5 text-meta leading-[1.6] text-destructive">
          {dirErrors.length} 个阶段目录读不到：{dirErrors.slice(0, 3).join('、')}
          {dirErrors.length > 3 ? ' 等' : ''}——目录可能被改名/移走，或绑定根已失效。
          核对后在「设计阶段」里再保存一次，会按阶段名自动对齐目录。
        </div>
      )}

      {endpointNote && (
        <div className="mx-5 mt-2.5 rounded-ctl border border-border-light bg-secondary/40 px-2.5 py-1.5 text-meta leading-[1.6] text-muted-foreground">
          合同阶段接口暂不可用（{endpointNote}）：阶段改动只保存在本页，接口上线后即可落库。
        </div>
      )}

      {flat.length === 0 ? (
        <div className="px-5 py-6 text-small leading-relaxed text-muted-foreground">
          {isLoading ? (
            '正在读取阶段…'
          ) : stageRoot ? (
            `这份专项还没有阶段。点「设计阶段」定下分成几步、每步交什么——保存时会自动在「${rootName}」下按「序号-阶段名」建好各自的目录（如 1-尽职调查）。`
          ) : (
            /* 认不出「办案」目录就**不猜**：把 1-律师资料 / 2-客户资料 升成阶段，
               只会让这张表变成右栏文件夹的平铺镜像（用户实测反馈的原症状）。 */
            '没找到「办案」目录。在上方下拉里指定阶段所在的目录，或在合同文件夹里新建「3-办案」——阶段目录（如 1-尽职调查）都建在它下面。'
          )}
        </div>
      ) : (
        <div className="mt-2">
          <PhaseTable
            tree={tree}
            fileCountOf={fileCountOf}
            /* 展开/折叠 = 纯 UI 位置，只改本地（每次点行都发 PUT 既慢又会
               被服务端返回的树洗掉 open，表现为「点不开」）；
               改名 = 业务数据，必须落库。 */
            onToggle={(key) => onTreeChange(toggleOpen(tree, key))}
            onRename={(key, name) => onSave(renamePhase(tree, key, name))}
            onOpenDeliverable={onOpenDeliverable}
            onDraft={(key) => openCreate(key, 'draft')}
          />
        </div>
      )}

      {note && (
        <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 border-t border-border-light px-5 py-2.5 text-meta text-muted-foreground max-[680px]:px-3.5">
          <span>{note}</span>
          {/* 明确写「阶段已完成」：这一格数的是**阶段**，与上方读数条的「交付物 x/y」
              不是一个分母，标签不写清就会被读成同一个指标的两个值。 */}
          <span className="ml-auto text-meta whitespace-nowrap text-muted-foreground/70 tabular-nums">
            阶段已完成 {t.done} / {t.phases}
          </span>
        </div>
      )}

      <PhaseDesignDialog
        open={designOpen}
        tree={tree}
        saving={saving}
        contractId={contractId}
        dealTitle={dealTitle}
        seed={appliedSeed}
        onOpenChange={(o) => {
          setDesignOpen(o)
          if (!o) setAppliedSeed(null)
        }}
        onSave={onSave}
      />

      <PhaseDraftDialog
        open={draftOpen}
        tree={tree}
        targetKey={targetKey}
        onTarget={setTargetKey}
        onOpenChange={setDraftOpen}
        onSubmit={(key, name) => {
          setDraftOpen(false)
          onDraftInto(key, name)
        }}
      />

      <PhaseAddDeliverableDialog
        open={addOpen}
        tree={tree}
        targetKey={targetKey}
        onTarget={setTargetKey}
        onOpenChange={setAddOpen}
        onSubmit={(key, name) => {
          onTreeChange(addDeliverable(tree, key, name))
          setAddOpen(false)
          const phase = flat.find((x) => x.node.key === key)?.node.name ?? ''
          toast.success('已新增交付物 · 待起草', { description: `落在「${phase}」` })
        }}
      />
    </Card>
  )
}

function CardBtn({ onClick, children }: { onClick: () => void; children: React.ReactNode }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="inline-flex h-[27px] cursor-pointer items-center rounded-ctl border border-border bg-card px-2.5 text-meta font-[550] whitespace-nowrap text-secondary-foreground transition-colors hover:border-input hover:bg-secondary"
    >
      {children}
    </button>
  )
}
