import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router'
import { Check, Copy, MoreHorizontal } from 'lucide-react'

import { toast } from 'sonner'

import { LoadingBlock } from '@/components/shared/AsyncState'
import { StatusBadge } from '@/components/shared/StatusBadge'
import { EvidenceCasePanel } from '@/features/evidence'
import { QuickCapture } from '@/features/quick-capture'
import { withDownloadTicket } from '@/lib/download-ticket'
import { useCopyFeedback } from '@/hooks/use-copy-feedback'
import { caseDetail } from '@/app/paths'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { getCaseFolderBinding } from '../../api'
import { workbenchKeys } from '../../hooks/use-workbench-data'
import type { DealCase } from '../../types'
import { caseLogCapture } from './case-log-capture'
import { CaseLogTimeline } from './CaseLogTimeline'
import type { CaseSectionView } from './detail-domain'
import {
  caseMetaParts,
  legalStatusGroups,
  readCaseSectionView,
  timelineEntries,
  writeCaseSectionView,
} from './detail-domain'
import type { FolderEntryMutation } from './folder-tree-types'
import { CaseFolderPane } from './CaseFolderPane'
import { ActionButton, Card, CaseNo, MetaLine, SegBtn, StateDot } from './ui'

/**
 * 案件卡正文的统一内边距：左 0（左缘就是时间轴列右侧的内容列起点）、右 16px，
 * 窄屏右 12px。所有子块（定位层 / 操作层 / meta / 当事人 / tab 行 / 正文）共用这一份，
 * 避免此前段头自加左缩进与正文无左内边距错位 10px、宽窄屏右内边距两档并存的四套 padding。
 */
const CASE_BODY_PAD = 'pr-4 max-[680px]:pr-3'

/**
 * 附件新标签预览：media 走一次性 ticket（60s 单次），失败时后端 403 兜底。
 *
 * 空地址不能点：`mediaUrl` 来自 `media_url || ''`，历史日志里可能没有原件，
 * 点下去只会开一个空白标签页（看着像系统坏了）。
 */
async function openAttachment(mediaUrl: string) {
  try {
    window.open(await withDownloadTicket(mediaUrl), '_blank', 'noopener')
  } catch {
    toast.error('附件打不开，请重试')
  }
}

/** 可复制案号：点一下复制完整案号，短暂显示对勾（不走浏览器原生选中，触屏也能复制） */
function CaseNumberCopy({ value }: { value: string }) {
  const { copied, copy } = useCopyFeedback({ resetMs: 1500 })
  return (
    <button
      type="button"
      onClick={() => void copy(value)}
      title={copied ? '已复制案号' : '复制案号'}
      aria-label={`复制案号 ${value}`}
      className="group inline-flex cursor-pointer items-center gap-1 rounded-tag px-1 py-0.5 transition-colors outline-none hover:bg-secondary focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:min-h-11 pointer-coarse:px-2"
    >
      <CaseNo>{value}</CaseNo>
      {copied ? (
        <Check className="size-3 flex-none text-status-green-fg" aria-hidden />
      ) : (
        <Copy
          className="size-3 flex-none text-muted-foreground transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100 max-[680px]:opacity-100"
          aria-hidden
        />
      )}
    </button>
  )
}

/**
 * 程序节（一桩案件）：
 * - 定位层：阶段名 + 状态徽标 + 案号（可复制）
 * - 操作层：[＋ 生成文书]（深色主按钮）+ [办理]（描边次按钮）+ ⋯（打开独立页 / 关联前序）
 * - meta 行（机构/收案/案由/标的/保全）+ 诉讼地位行
 * - 正文首行：日志 / 文件夹 / 证据（tab 语义）+ 右侧「＋ 记日志」
 * - 该案内容（日志时间轴或绑定文件夹浏览，可切换；绑定可达时默认文件夹——
 *   手工整理的目录比 AI 写入的日志更一目了然）。同阶段多案时补案名消歧。
 */
export function CaseSection({
  c,
  ambiguous,
  hideGroupName = false,
  highlighted,
  onLogSaved,
  onOpenActions,
  onOpenFile,
  onDraft,
  onLinkPrevious,
  showLineageHint,
  selectedSubpath,
  onFolderMutated,
  projectId,
}: {
  c: DealCase
  /** 所属项目 id：案件详情页链接拼 `/projects/:projectId/cases/:caseId`；不传则回落 `/cases/:id` */
  projectId?: number | null
  /** 同阶段多案（如按被告分立）时节标题带案名才分得清 */
  ambiguous: boolean
  /**
   * 不渲染案组名。案组名是**整条程序线**的名字，页面已经把它摆在线上；
   * 再写进这条线上每一张卡，就是同一句话连说 N 遍。单案的线没有标题，才靠卡里这一行接力。
   */
  hideGroupName?: boolean
  /** stepper 跳转后的短暂高亮环 */
  highlighted: boolean
  /**
   * 日志写入后刷新页面数据（时间轴要从后端重新取）。记日志不是弹窗，
   * 就是这张卡内展开的一行输入（与首页「记一笔」同一个 QuickCapture），归属本来就由卡决定。
   */
  onLogSaved?: () => void
  /**
   * 「办理」：一张网立案 / 申请担保 / 同步一张网案号 / 所函与用印。
   *
   * 这几件都不是每天做的事（立案与担保还会真的提交到法院），各摆一个按钮会把案件卡
   * 变成工具栏——只给这一个描边次按钮入口，卡片上不放它们。
   * 抽屉只摆**本案级**的动作：建卷 / 开票 / 归档 / 同步 OA 案号都是合同级的，不进这一层。
   */
  onOpenActions?: (c: { id: number; label: string; numbers: string[] }) => void
  /**
   * 点文件行 = 打开 OnlyOffice 预览（而不是 window.open 下载）。
   * 案件文件是诉讼项目的文件主体（起诉状/证据/判决书），以前只能下载——
   * 浏览器没有 docx 渲染器，`window.open` 必然落到本地磁盘。预览画布由
   * 详情页统一持有（右栏，与合同文件同一套 FilePreviewCard）。
   */
  onOpenFile?: (f: { subpath: string; name: string; size?: number; modified_at?: string }) => void
  /**
   * 「生成文书」——按案件开起草弹窗，是这张卡的**主操作**（深色实底，与独立页同款）。
   *
   * 入口放在案件节而不是页头：文书（起诉状/答辩状/管辖权异议）属于**具体案件**，
   * 一个委托下可能挂着多个阶段案，页头放一个按钮就得让律师再猜「生成到哪个案」。
   */
  onDraft?: (caseId: number) => void
  /** 补录前序案件（血缘）。只在多条程序线时出现——单条线时「接谁」是显然的，不用问 */
  onLinkPrevious?: (c: DealCase) => void
  /**
   * 是否在 ⋯ 里提供「关联前序案件」。由页面按形态决定（`multi` 才显示）：
   * 单案/单链上没有这个缺口，每个案子都挂一项只会变成噪音。
   */
  showLineageHint?: boolean
  /** 当前预览中的 subpath（属于本案件时行高亮，知道「看的就是这份」） */
  selectedSubpath?: string | null
  /** 树内改名/删除 → 页面据此关掉正在预览的那份（见 FolderTree 的 onEntryMutated） */
  onFolderMutated?: (e: FolderEntryMutation) => void
}) {
  const legGroups = legalStatusGroups(c)
  const entries = timelineEntries(c)

  /* 绑定存在才显示切换；用户点过以点为准，否则可达即默认文件夹视图 */
  const bindingQ = useQuery({
    queryKey: workbenchKeys.caseFolderBinding(c.id),
    queryFn: () => getCaseFolderBinding(c.id),
    staleTime: 5 * 60_000,
    retry: false,
  })
  const binding = bindingQ.data ?? null
  /**
   * 三视图偏好按 caseId 记在 localStorage（带 schema 版本）：刷新 / 切走再回来
   * 仍然停在上次看的那一块。存到脏值当然回落默认（见 readCaseSectionView）。
   */
  const [viewOverride, setViewOverride] = useState<CaseSectionView | null>(() => readCaseSectionView(c.id))
  // 同页切到另一个案件（父级通常按 c.id 重挂，这里再兜一层）时重读该案偏好
  useEffect(() => {
    setViewOverride(readCaseSectionView(c.id))
  }, [c.id])
  const pickView = (next: CaseSectionView) => {
    setViewOverride(next)
    writeCaseSectionView(c.id, next)
  }
  /**
   * 默认落在哪个视图。
   *
   * 判「可达」而不只是「有绑定」：硬盘路径被拔掉/无权限时 binding 仍然存在，
   * 但点进文件夹只会看到一片空——先给律师看日志，他要看文件夹可以自己切。
   * 绑定查询在途时不抢先判成「没有绑定」（否则会先闪一下「还没有项目日志」，
   * 再整块跳成文件夹视图）。
   */
  const canBrowse = binding != null && binding.is_accessible
  const view: CaseSectionView = viewOverride ?? (canBrowse ? 'folder' : 'logs')
  const panelId = `case-${c.id}-panel`

  /** 记日志的内联输入是否展开（点「＋ 记日志」展开，Esc 或写完后收起） */
  const [logOpen, setLogOpen] = useState(false)
  const metaParts = caseMetaParts(c)
  /** 落库策略是无状态的（重试与否由 QuickCapture 告诉它），每次渲染新建一个即可 */
  const capture = caseLogCapture(c.id)

  return (
    <div
      id={'case-' + c.id}
      className={
        'scroll-mt-[76px] transition-colors duration-700 motion-reduce:transition-none ' +
        (highlighted ? 'bg-secondary/50 ' : '')
      }
    >
      {/* 段头拆两层——定位层与操作层各自一条基线。
          以前这里一行塞 7 个可点元素（阶段名/状态点/案号/生成文书/独立页箭头/办理/
          日志·文件夹·证据分段/记日志）5 种语法，还得靠基线对齐把按钮整体上提；
          现在：定位层只放「这是哪个案、什么状态」（阶段名 + 状态徽标 + 案号），
          操作层只放 [＋ 生成文书]（深色主）+ [办理]（描边次）+ ⋯（打开独立页 / 关联前序）；
          日志/文件夹/证据下移成正文首行的 tablist。 */}
      <div className={'flex flex-wrap items-center gap-x-2 gap-y-1 pt-3.5 ' + CASE_BODY_PAD}>
        <b
          className={
            'text-lead leading-6 font-semibold tracking-[-0.015em] ' +
            (c.done ? 'text-muted-foreground' : 'text-foreground')
          }
          title={c.name}
        >
          {c.proc}
        </b>
        <StatusBadge tone={c.done ? 'neutral' : 'blue'} size="xs">
          {c.done ? '已结' : '在办'}
        </StatusBadge>
        {c.numbers.map((n) => (
          <CaseNumberCopy key={n} value={n} />
        ))}
      </div>

      <div className={'flex flex-wrap items-center gap-1.5 pt-2 ' + CASE_BODY_PAD}>
        {onDraft && (
          <ActionButton
            dark
            onClick={() => onDraft(c.id)}
            title="按文书类型起草一份新文书，落进本案文件夹"
          >
            ＋ 生成文书
          </ActionButton>
        )}
        {/* 立案与同步一张网案号**不摆在卡上**：两件都是低频、且会真的提交到法院的动作，
            入口只在「办理」抽屉里（见 CourtActionsGroup）。卡片这一排留给每天要用的
            生成文书 / 办理 / 记日志，少两个按钮也少两次误点真提交的机会。 */}
        {onOpenActions && (
          <ActionButton
            onClick={() => onOpenActions({ id: c.id, label: c.proc, numbers: c.numbers })}
            /* 抽屉只摆本案级：立案 / 担保 / 同步一张网案号 / 所函与用印，按审级各做一次。
               合同级的建卷 / 开票 / 归档 / 同步 OA 案号走页头的「项目办理」，不混进案件这一层 */
            title={`本案办理（${c.proc}）：一张网立案 / 申请担保 / 同步一张网案号 / 所函与用印`}
          >
            办理
          </ActionButton>
        )}
        {/* 低频动作收进 ⋯：打开独立页（整列日志/卷宗/证据/回传核对）与关联前序案件。
            独立页只是导航，不再占一个和真动作同级视觉重量的箭头按钮 */}
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button
              type="button"
              aria-label="更多案件操作"
              title="更多操作"
              className="grid size-[31px] flex-none place-items-center rounded-card border border-border bg-card text-muted-foreground transition-colors outline-none hover:bg-secondary hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:size-11"
            >
              <MoreHorizontal className="size-4" aria-hidden />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="min-w-[168px]">
            <DropdownMenuItem asChild>
              <Link to={caseDetail(c.id, projectId)}>打开案件独立页</Link>
            </DropdownMenuItem>
            {showLineageHint && onLinkPrevious && (
              <DropdownMenuItem onSelect={() => onLinkPrevious(c)}>关联前序案件</DropdownMenuItem>
            )}
          </DropdownMenuContent>
        </DropdownMenu>
      </div>

      {(ambiguous || (c.groupName && !hideGroupName)) && (
        <div
          className={'truncate pt-1 text-meta text-muted-foreground ' + CASE_BODY_PAD}
          title={c.name}
        >
          {/* 案组子案名（系列案才有）优先：系列案里十几个案子的 name 都很长且互相盖脸，
              group_name 是人自己起的短名。没有案组时退回「同阶段多案」的消歧用案名 */}
          {c.groupName && !hideGroupName ? c.groupName : c.name}
          {ambiguous && c.groupName && !hideGroupName && <span className="ml-1">· {c.name}</span>}
        </div>
      )}

      {/* 血缘缺口就摆在这一案自己的卡上（不藏进菜单）：顶部把它算成一条独立程序线，
          这里就是补它的地方。已接上的不显示——那不是待办。 */}
      {showLineageHint && onLinkPrevious && !c.prev && (
        <div className={'pt-1.5 text-micro text-muted-foreground ' + CASE_BODY_PAD}>
          未关联前序案件
          <span className="mx-1">·</span>
          <button
            type="button"
            onClick={() => onLinkPrevious(c)}
            className="cursor-pointer rounded-tag underline underline-offset-2 transition-colors outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
          >
            关联前序案件
          </button>
        </div>
      )}

      <MetaLine
        parts={metaParts}
        className={CASE_BODY_PAD + ' pt-[7px] text-small leading-[1.9] text-muted-foreground tabular-nums'}
      />

      {legGroups.length > 0 && (
        /* 当事人原来是「圆角 9 + 描边 + #fafafa 底」的一个盒子，是卡里最大的一片灰：
           卡(白) → 已结段(灰) → 这个盒子(近白)，三层近白面叠在一起。现在只留一条上发丝线，
           面全部去掉，靠「地位小字 + 名字 + 实心/空心点」把信息说清。
           两列自适应：两个当事人的案子（最常见）从两行变一行，三段卡少 60~80px。 */
        <div
          className={
            'mt-2 grid grid-cols-[repeat(auto-fit,minmax(min(232px,100%),1fr))] gap-x-6 gap-y-1 border-t border-border-light pt-2 text-small ' +
            CASE_BODY_PAD
          }
        >
          {/* 一行一个地位，判决书逻辑顺序（原告 → 被告 → 第三人），排序在 legalStatusGroups */}
          {legGroups.map((g) => (
            <div key={g.status} className="flex min-w-0 flex-wrap items-baseline gap-x-1.5 gap-y-0.5">
              <span className="flex-none text-micro text-muted-foreground">{g.status}</span>
              {g.people.map((p) => (
                <span key={p.name} className="flex min-w-0 items-center gap-1" title={p.ours ? '我方当事人' : '对方当事人'}>
                  {/* 我方 = 实心墨点，对方 = 空心圈：形状差，不占色位。两者在灰阶里同重，
                      区分的活交给「名字 600 墨色 vs 400 灰色」。 */}
                  <span
                    aria-hidden
                    className={
                      'size-[6px] flex-none ' +
                      (p.ours ? 'rounded-full bg-foreground' : 'rounded-tag border border-muted-foreground')
                    }
                  />
                  <span
                    className={
                      'truncate ' +
                      (p.ours ? 'font-[620] text-foreground' : 'text-muted-foreground')
                    }
                  >
                    {p.name}
                  </span>
                </span>
              ))}
            </div>
          ))}
        </div>
      )}

      {bindingQ.isError && (
        <div className={'pt-1 text-meta text-muted-foreground ' + CASE_BODY_PAD}>
          案件文件夹状态读取失败
          <button
            type="button"
            className="ml-2 cursor-pointer rounded-tag underline underline-offset-2 outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
            onClick={() => void bindingQ.refetch()}
          >
            重试
          </button>
        </div>
      )}

      {/* 正文首行：内容视图 tab（日志 / 文件夹 / 证据）+ 右侧「＋ 记日志」。
          切换**不依赖绑定存在**：没绑定时点「文件夹」进去就是绑定入口
          （以前这一整组只在已绑定时渲染，等于没绑过的案子根本没有地方可以绑）。
          记日志**不跟着视图显隐**：它是「对这张卡所代表的案件」的创建动作，
          而与时间轴同一级的 生成文书 一直都在。此前只在「日志」视图出现，
          而默认视图是「文件夹」——等于默认看不到记日志的入口。 */}
      <div className={'flex flex-wrap items-center gap-2 pt-3 ' + CASE_BODY_PAD}>
        <div
          role="tablist"
          aria-label="案件内容视图"
          className="flex max-w-full min-w-0 flex-nowrap items-center gap-1 overflow-x-auto"
        >
          <SegBtn active={view === 'logs'} onClick={() => pickView('logs')} controls={panelId}>
            日志
          </SegBtn>
          <SegBtn active={view === 'folder'} onClick={() => pickView('folder')} controls={panelId}>
            文件夹
          </SegBtn>
          <SegBtn active={view === 'evidence'} onClick={() => pickView('evidence')} controls={panelId}>
            证据
          </SegBtn>
        </div>
        <button
          type="button"
          onClick={() => setLogOpen((v) => !v)}
          title="记一条项目日志（写清日期会一并生成期限）"
          className="ml-auto flex-none cursor-pointer rounded-tag px-2 py-1 text-meta whitespace-nowrap text-secondary-foreground transition-colors outline-none hover:bg-secondary focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:min-h-11 pointer-coarse:px-3 max-[680px]:ml-0"
        >
          ＋ 记日志
        </button>
      </div>
      {logOpen && (
        <div className={CASE_BODY_PAD + ' pt-2'}>
          <QuickCapture
            strategy={capture}
            autoFocus
            onEscape={() => setLogOpen(false)}
            className="max-w-none @min-[700px]:ml-0"
            onSaved={() => onLogSaved?.()}
            /* 只在一句话写完之后收起：传文书那条还会弹识别结果，收走整行会把弹窗一起卸载 */
            onCaptured={() => setLogOpen(false)}
          />
        </div>
      )}

      <div id={panelId} role="tabpanel" aria-label={view === 'logs' ? '日志' : view === 'folder' ? '文件夹' : '证据'} className={CASE_BODY_PAD + ' pt-2 pb-4'}>
        {view === 'evidence' ? (
          <EvidenceCasePanel caseId={c.id} />
        ) : bindingQ.isPending && (view === 'folder' || entries.length === 0) ? (
          /* 绑定查询只挡它管得着的两处：文件夹视图本身，以及「还没有项目日志」这句空态回退
             （在途时不能先闪空态再跳成文件夹视图）。日志正文来自 props 的 c.logs，与绑定
             无关（同 evidence 分支），在途时照常渲染，不让整块正文被无关查询遮空 */
          <LoadingBlock size="sm" text="正在读取案件材料…" className="justify-start py-2" />
        ) : view === 'folder' ? (
          <CaseFolderPane
            caseId={c.id}
            binding={binding}
            onOpenFile={onOpenFile}
            selectedSubpath={selectedSubpath}
            onFolderMutated={onFolderMutated}
            onBound={() => pickView('folder')}
          />
        ) : (
          <CaseLogTimeline entries={entries} onOpenAttachment={openAttachment} />
        )}
      </div>
    </div>
  )
}

/** 「下一步」行：合同勾选、紧接最后一个已启动阶段之后、还没立案的那个程序 */
export function NextStageRow({ stage, onCreate }: { stage: string; onCreate: () => void }) {
  return (
    <Card className="flex flex-wrap items-center gap-3 px-5 py-3.5 max-[680px]:px-3.5">
      <StateDot state="todo" />
      <span className="text-body font-[620] text-muted-foreground">{stage}</span>
      <span className="text-small text-muted-foreground">未启动 · 合同已勾选的下一程序</span>
      <span className="ml-auto max-[680px]:ml-0">
        <ActionButton onClick={onCreate} title={'在当前委托下新建一个' + stage + '案件'}>
          ＋ 新建{stage}案件
        </ActionButton>
      </span>
    </Card>
  )
}
