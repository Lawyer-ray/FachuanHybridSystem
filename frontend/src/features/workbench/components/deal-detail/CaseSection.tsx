import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router'
import { ArrowUpRight } from 'lucide-react'

import { toast } from 'sonner'

import { LoadingBlock } from '@/components/shared/AsyncState'
import { EvidenceCasePanel } from '@/features/evidence'
import { QuickCapture } from '@/features/quick-capture'
import { withDownloadTicket } from '@/lib/download-ticket'
import { caseDetail } from '@/app/paths'
import { getCaseFolderBinding } from '../../api'
import { workbenchKeys } from '../../hooks/use-workbench-data'
import type { DealCase } from '../../types'
import { caseLogCapture } from './case-log-capture'
import { CaseLogTimeline } from './CaseLogTimeline'
import { caseMetaParts, legalStatusGroups, timelineEntries } from './detail-domain'
import type { FolderEntryMutation } from './folder-tree-types'
import { CaseFolderPane } from './CaseFolderPane'
import { ActionButton, Card, CaseNo, MetaLine, SegBtn } from './ui'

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

/**
 * 程序节（一桩案件）：状态点 + 阶段名 + 已结/在办 + 案号 chips ＋ meta 行（机构/收案/案由/标的/保全）
 * ＋ 诉讼地位行 ＋ 该案内容（日志时间轴或绑定文件夹浏览，可切换；绑定可达时默认文件夹——
 * 手工整理的目录比 AI 写入的日志更一目了然）。同阶段多案时补案名消歧。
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
   * 不渲染案组名。
   *
   * 案组名是**整条程序线**的名字（「某某诉某某金融借款合同纠纷」），页面已经把它摆在
   * 线标题上；再写进这条线上每一张卡，就是同一句话连说 N 遍。
   * 单案的线没有标题，才靠卡里这一行接力。
   */
  hideGroupName?: boolean
  /** stepper 跳转后的短暂高亮环 */
  highlighted: boolean
  /**
   * 日志写入后刷新页面数据（时间轴要从后端重新取）。
   *
   * 不传 `onAddLog` 那种「通知页面开弹窗」的回调：记日志不再是弹窗，就是这张卡内
   * 展开的一行输入（与首页「记一笔」同一个 QuickCapture），归属本来就由卡决定。
   */
  onLogSaved?: () => void
  /**
   * 「办理」：一张网立案 / 申请担保 / 同步一张网案号 / 所函与用印。
   *
   * 这几件都不是每天做的事（立案与担保还会真的提交到法院），各摆一个按钮会把案件卡
   * 变成工具栏——**只给这一个入口**，卡片上不放它们。
   * 抽屉**只摆本案级**的动作：建卷 / 开票 / 归档 / 同步 OA 案号都是合同级的，不进这一层
   * （否则读起来就是「二审还要再建一次卷」）。
   */
  onOpenActions?: (c: { id: number; label: string; numbers: string[] }) => void
  /**
   * 点文件行 = 打开 OnlyOffice 预览（而不是 window.open 下载）。
   *
   * 案件文件是诉讼项目的文件主体（起诉状/证据/判决书），以前只能下载——
   * 浏览器没有 docx 渲染器，`window.open` 必然落到本地磁盘。预览画布由
   * 详情页统一持有（右栏，与合同文件同一套 FilePreviewCard）。
   */
  onOpenFile?: (f: { subpath: string; name: string; size?: number; modified_at?: string }) => void
  /**
   * 「生成文书」——按案件开起草弹窗。
   *
   * 入口放在案件节而不是页头：文书（起诉状/答辩状/管辖权异议）属于**具体案件**，
   * 一个委托下可能挂着多个阶段案，页头放一个按钮就得让律师再猜「生成到哪个案」；
   * 合同侧文书当前不接（文件夹模板没有对应节点，后端会返回 created=false）。
   */
  onDraft?: (caseId: number) => void
  /** 补录前序案件（血缘）。只在多条程序线时出现——单条线时「接谁」是显然的，不用问 */
  onLinkPrevious?: (c: DealCase) => void
  /**
   * 是否显示「未关联前序案件」这一行。
   *
   * 由页面按形态决定（`multi` 才显示）：单案/单链上没有这个缺口，
   * 每个案子都挂一行「关联前序」只会变成噪音。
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
  const [viewOverride, setViewOverride] = useState<'logs' | 'folder' | 'evidence' | null>(null)
  /**
   * 默认落在哪个视图。
   *
   * 判「可达」而不只是「有绑定」：硬盘路径被拔掉/无权限时 binding 仍然存在，
   * 但点进文件夹只会看到一片空——先给律师看日志，他要看文件夹可以自己切。
   * 绑定查询在途时不抢先判成「没有绑定」（否则会先闪一下「还没有项目日志」，
   * 再整块跳成文件夹视图）。
   */
  const canBrowse = binding != null && binding.is_accessible
  const view: 'logs' | 'folder' | 'evidence' = viewOverride ?? (canBrowse ? 'folder' : 'logs')

  /** 记日志的内联输入是否展开（点「＋ 记日志」展开，Esc 或写完后收起） */
  const [logOpen, setLogOpen] = useState(false)
  const metaParts = caseMetaParts(c)
  /** 落库策略是无状态的（重试与否由 QuickCapture 告诉它），每次渲染新建一个即可 */
  const capture = caseLogCapture(c.id)

  return (
    <div
      id={'case-' + c.id}
      className={
        'scroll-mt-[76px] transition-colors duration-700 ' + (highlighted ? 'bg-secondary/50 ' : '')
      }
    >
      {/* 段头不铺底色。

          原来这里是 `bg-secondary/45`（已结段 `bg-secondary`），本意是「一段 = 一个审级，
          靠底色数清卡里有几个程序」。但那条底只盖内容列：左边齐着时间轴列切一刀、右边
          直抵卡边，看着就像一条凭空浮在标题背后的横条（律师第一眼就问「怎么有根线当
          背景」）；单段卡片（绝大多数）更是没有要区分的对象，纯噪点。

          段的区分交给两件已经存在的东西：卡内段间的 border-t 分割线，以及已结段
          **整行**压灰（`DealDetailPage` 的 `c.done && 'bg-secondary/70'`——那一条通栏、
          连时间轴列一起压，读起来是「这一段翻篇了」，而不是一条底纹）。 */}
      {/* 段头的上内边距要比下大：卡片顶边到标题只有 8px 时，圆角旁的 27px 按钮跟卡边黏在
          一起，看着像标题被顶到框外（律师的原话：「顶部空间太挤」）。上 14 / 下 8 与右栏
          各节（pt-3.5）同一套节奏；多段卡片里每一段统一，不会第二段比第一段紧。 */}
      <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-2 pt-[18px] pb-2 pr-5 pl-2.5 max-[680px]:pr-3 max-[680px]:pl-1">
        <b
          className={
            'tracking-[-0.015em] ' +
            (c.done ? 'text-body font-[620] text-muted-foreground' : 'text-lead font-[730]')
          }
          title={c.name}
        >
          {c.proc}
        </b>
        {/* 状态不再是一个描边+底色的 pill：它本来就是「一个点的意思」，
            框起来只多两层灰。点用蓝（`--status-blue` = 进行中），与左侧时间轴同一套语汇 */}
        <span className="flex flex-none items-center gap-1 text-meta font-[550] whitespace-nowrap text-muted-foreground">
          <span
            className={
              'size-[5px] rounded-full ' + (c.done ? 'bg-muted-foreground/50' : 'bg-status-blue')
            }
          />
          {c.done ? '已结' : '在办'}
        </span>
        {c.numbers.map((n) => (
          <CaseNo key={n}>{n}</CaseNo>
        ))}
        {/* 窄屏允许换行并独占整行：五个控件总宽 ~415px，不折行会被外层 overflow-hidden 裁掉「证据 / ＋ 记日志」 */}
        <span className="relative top-[-2px] ml-auto flex flex-wrap items-center gap-2 max-[680px]:top-0 max-[680px]:ml-0 max-[680px]:w-full max-[680px]:basis-full max-[680px]:gap-1.5">
          {onDraft && (
            <ActionButton sm onClick={() => onDraft(c.id)} title="按文书类型起草一份新文书，落进本案文件夹">
              ＋ 生成文书
            </ActionButton>
          )}
          {/* 立案与同步一张网案号**不摆在卡上**：两件都是低频、且会真的提交到法院的动作，
              入口只在「办理」抽屉里（见 CourtActionsGroup）。卡片这一排留给每天要用的
              生成文书 / 看文件夹 / 记日志，少两个按钮也少两次误点真提交的机会。 */}
          {/* 打开案件独立页：只给一个小箭头图标链接，不占文字按钮的位置
              （这一排是「生成文书 / 办理 / 视图切换 / 记日志」，独立页只是导航，
              摆成一个 27px 描边按钮会和真动作抢同级的视觉重量） */}
          <Link
            to={caseDetail(c.id, projectId)}
            title="打开本案独立页（日志 / 卷宗 / 证据 / 回传核对占整列）"
            aria-label={`打开案件「${c.name}」的独立页`}
            className="tap-expand grid size-[27px] flex-none place-items-center rounded-card text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
          >
            <ArrowUpRight className="size-3.5" aria-hidden />
          </Link>
          {onOpenActions && (
            <ActionButton
              sm
              onClick={() => onOpenActions({ id: c.id, label: c.proc, numbers: c.numbers })}
              /* 抽屉只摆本案级：立案 / 担保 / 同步一张网案号 / 所函与用印，按审级各做一次。
                 合同级的建卷 / 开票 / 归档 / 同步 OA 案号走页头的「项目办理」，不混进案件这一层 */
              title={`本案办理（${c.proc}）：一张网立案 / 申请担保 / 同步一张网案号 / 所函与用印`}
            >
              办理
            </ActionButton>
          )}
          {/* 切换**不依赖绑定存在**：没绑定时点「文件夹」进去就是绑定入口
              （以前这一整组只在已绑定时渲染，等于没绑过的案子根本没有地方可以绑） */}
          <span className="flex rounded-ctl border border-border-light p-[2px]">
            <SegBtn active={view === 'logs'} onClick={() => setViewOverride('logs')}>
              日志
            </SegBtn>
            <SegBtn active={view === 'folder'} onClick={() => setViewOverride('folder')}>
              文件夹
            </SegBtn>
            <SegBtn active={view === 'evidence'} onClick={() => setViewOverride('evidence')}>
              证据
            </SegBtn>
          </span>
          {/* 记日志**不跟着视图显隐**：它是「对这张卡所代表的案件」的创建动作，
              而与时间轴同一级的 生成文书 一直都在。此前只在「日志」视图出现，
              而默认视图是「文件夹」——等于默认看不到记日志的入口。
              点开的是卡内的一行输入（QuickCapture），不是弹窗：写日志就是「打一句话」，
              弹窗那套标题/说明/提示文案全是重复的。 */}
          {/* 记日志降为文字动作：它是「对这张卡」的写操作，频次高但不需要一个描边按钮
              与「生成文书 / 办理」抢同一级视觉重量。少一个白面，一排按钮就不再压过标题 */}
          <button
            type="button"
            onClick={() => setLogOpen((v) => !v)}
            title="记一条项目日志（写清日期会一并生成期限）"
            className="cursor-pointer rounded-tag px-2 py-[3px] text-meta whitespace-nowrap text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground pointer-coarse:min-h-11 pointer-coarse:px-3"
          >
            ＋ 记日志
          </button>
        </span>
      </div>
      {logOpen && (
        <div className="pr-5 pt-2.5 max-[680px]:pr-3.5">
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
      {(ambiguous || (c.groupName && !hideGroupName)) && (
        <div className="truncate pr-5 pt-1 text-meta text-muted-foreground/85 max-[680px]:pr-3.5" title={c.name}>
          {/* 案组子案名（系列案才有）优先：系列案里十几个案子的 name 都很长且互相盖脸，
              group_name 是人自己起的短名。没有案组时退回「同阶段多案」的消歧用案名 */}
          {c.groupName && !hideGroupName ? c.groupName : c.name}
          {ambiguous && c.groupName && !hideGroupName && <span className="ml-1 text-muted-foreground/60">· {c.name}</span>}
        </div>
      )}

      {/* 血缘缺口就摆在这一案自己的卡上（不藏进菜单）：顶部把它算成一条独立程序线，
          这里就是补它的地方。已接上的不显示——那不是待办。 */}
      {showLineageHint && onLinkPrevious && !c.prev && (
        // 待办提示，退到背景：它不是这一案的信息，而是「这里还缺一条血缘」。
        // 字号降到 10.5、色彩降到 /60，需要的人找得到，不需要的人不会被它打断阅读
        <div className="pr-5 pt-1.5 text-micro text-muted-foreground/60 max-[680px]:pr-3.5">
          未关联前序案件
          <span className="mx-1 text-muted-foreground/45">·</span>
          <button
            type="button"
            onClick={() => onLinkPrevious(c)}
            className="cursor-pointer underline underline-offset-2 transition-colors hover:text-foreground"
          >
            关联前序案件
          </button>
        </div>
      )}

      <MetaLine
        parts={metaParts}
        className="pr-5 pt-[7px] text-small leading-[1.9] text-muted-foreground tabular-nums max-[680px]:pr-3.5"
      />

      {legGroups.length > 0 && (
        /* 当事人原来是「圆角 9 + 描边 + #fafafa 底」的一个盒子，是卡里最大的一片灰：
           卡(白) → 已结段(灰) → 这个盒子(近白)，三层近白面叠在一起。现在只留一条上发丝线，
           面全部去掉，靠「地位小字 + 名字 + 实心/空心点」把信息说清。
           两列自适应：两个当事人的案子（最常见）从两行变一行，三段卡少 60~80px。 */
        <div className="mr-5 mt-2 grid grid-cols-[repeat(auto-fit,minmax(min(232px,100%),1fr))] gap-x-6 gap-y-1 border-t border-border-light pt-2 text-small max-[680px]:mr-3">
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
                      (p.ours
                        ? 'rounded-full bg-foreground'
                        : 'rounded-tag border border-muted-foreground/55')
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
        <div className="pr-5 pt-1 text-meta text-muted-foreground max-[680px]:pr-3.5">
          案件文件夹状态读取失败
          <button
            type="button"
            className="ml-2 cursor-pointer underline underline-offset-2 hover:text-foreground"
            onClick={() => void bindingQ.refetch()}
          >
            重试
          </button>
        </div>
      )}

      {view === 'evidence' ? (
        <div className="pr-5 pt-2 pb-4 max-[680px]:pr-3.5">
          <EvidenceCasePanel caseId={c.id} />
        </div>
      ) : bindingQ.isPending && (view === 'folder' || entries.length === 0) ? (
        /* 绑定查询只挡它管得着的两处：文件夹视图本身，以及「还没有项目日志」这句空态回退
           （在途时不能先闪空态再跳成文件夹视图）。日志正文来自 props 的 c.logs，与绑定
           无关（同 evidence 分支），在途时照常渲染，不让整块正文被无关查询遮空 */
        <LoadingBlock size="sm" text="正在读取案件材料…" className="justify-start py-2 pr-5 max-[680px]:pr-3.5" />
      ) : view === 'folder' ? (
        <div className="pr-5 pt-2 pb-4 max-[680px]:pr-3.5">
          <CaseFolderPane
            caseId={c.id}
            binding={binding}
            onOpenFile={onOpenFile}
            selectedSubpath={selectedSubpath}
            onFolderMutated={onFolderMutated}
            onBound={() => setViewOverride('folder')}
          />
        </div>
      ) : (
        <div className="pr-5 pt-3.5 pb-1.5 max-[680px]:pr-3.5">
          <CaseLogTimeline entries={entries} onOpenAttachment={openAttachment} />
        </div>
      )}
    </div>
  )
}

/** 「下一步」行：合同勾选、紧接最后一个已启动阶段之后、还没立案的那个程序 */
export function NextStageRow({ stage, onCreate }: { stage: string; onCreate: () => void }) {
  return (
    <Card className="flex flex-wrap items-center gap-3 px-5 py-3.5 max-[680px]:px-3.5">
      <span className="size-[11px] flex-none rounded-full border-[1.5px] border-dashed border-border" />
      <span className="text-body font-[620] text-muted-foreground">{stage}</span>
      <span className="text-small text-muted-foreground/70">未启动 · 合同已勾选的下一程序</span>
      <span className="ml-auto max-[680px]:ml-0">
        <ActionButton onClick={onCreate} title={'在当前委托下新建一个' + stage + '案件'}>
          ＋ 新建{stage}案件
        </ActionButton>
      </span>
    </Card>
  )
}
