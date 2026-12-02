import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'

import { toast } from 'sonner'

import { EmptyBlock } from '@/components/shared/AsyncState'
import { EvidenceCasePanel } from '@/features/evidence'
import { QuickCapture } from '@/features/quick-capture'
import { withDownloadTicket } from '@/lib/download-ticket'
import { getCaseFolderBinding } from '../../api'
import { workbenchKeys } from '../../hooks/use-workbench-data'
import type { DealCase } from '../../types'
import { caseLogCapture } from './case-log-capture'
import { CaseCourtActions } from './CaseCourtActions'
import { caseMetaParts, legalStatusGroups, shortDocName, splitLinkText, timelineEntries } from './detail-domain'
import type { FolderEntryMutation } from './folder-tree-types'
import { CaseFolderPane } from './CaseFolderPane'
import { ActionButton, Card, Chip, MetaLine, SegBtn } from './ui'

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
}: {
  c: DealCase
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
   * 「办理」：一张网立案 / 同步案号 / 申请担保 / 所函与用印。
   *
   * 这几件都不是每天做的事，各摆一个按钮会把案件卡变成工具栏——只给这一个入口。
   * 抽屉**只摆本案级**的动作：建卷 / 开票 / 归档都是合同级的，不进这一层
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
  const [viewOverride, setViewOverride] = useState<'logs' | 'folder' | 'evidence' | null>(() =>
    typeof window !== 'undefined' && new URLSearchParams(window.location.search).get('demoSection') === 'evidence'
      ? 'evidence'
      : null,
  )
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
      <div className="flex flex-wrap items-baseline gap-2.5 pt-3.5 pb-2 pr-5 pl-2.5 max-[680px]:pr-3.5">
        <b
          className={
            'tracking-[-0.015em] ' +
            (c.done ? 'text-[14px] font-[620] text-muted-foreground' : 'text-[16px] font-[730]')
          }
          title={c.name}
        >
          {c.proc}
        </b>
        <span
          className={
            'rounded-[6px] border px-2 text-[11px] leading-[1.6] font-semibold whitespace-nowrap ' +
            (c.done
              ? 'border-border-light bg-secondary text-muted-foreground'
              : 'border-foreground/20 bg-foreground/[0.07] text-foreground')
          }
        >
          {c.done ? '已结' : '在办'}
        </span>
        {c.numbers.map((n) => (
          <Chip key={n}>{n}</Chip>
        ))}
        <span className="relative top-[-2px] ml-auto flex items-center gap-2">
          {onDraft && (
            <ActionButton sm onClick={() => onDraft(c.id)} title="按文书类型起草一份新文书，落进本案文件夹">
              ＋ 生成文书
            </ActionButton>
          )}
          {/* 法院侧两步摆在卡上：立案真提交、同步案号拉回法院分的案号；`onLogSaved` = 页面现成的「重取合同+案件」回调。
              在途锁在组件里（双击不能变成两次真提交），这里只传案件 id 与重取回调 */}
          <CaseCourtActions caseId={c.id} onDone={onLogSaved} />
          {onOpenActions && (
            <ActionButton
              sm
              onClick={() => onOpenActions({ id: c.id, label: c.proc, numbers: c.numbers })}
              /* 抽屉只摆本案级：立案 / 担保 / 所函与用印，按审级各做一次。
                 合同级的建卷 / 开票 / 归档走页头的「项目办理」，不混进案件这一层 */
              title={`本案办理（${c.proc}）：一张网立案 / 同步案号 / 申请担保 / 所函与用印`}
            >
              办理
            </ActionButton>
          )}
          {/* 切换**不依赖绑定存在**：没绑定时点「文件夹」进去就是绑定入口
              （以前这一整组只在已绑定时渲染，等于没绑过的案子根本没有地方可以绑） */}
          <span className="flex rounded-[7px] border border-border-light p-[2px]">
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
          <ActionButton
            sm
            onClick={() => setLogOpen((v) => !v)}
            title="记一条项目日志（写清日期会一并生成期限）"
          >
            ＋ 记日志
          </ActionButton>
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
        <div className="truncate pr-5 pt-1 text-xs text-muted-foreground max-[680px]:pr-3.5" title={c.name}>
          {/* 案组子案名（系列案才有）优先：系列案里十几个案子的 name 都很长且互相盖脸，
              group_name 是人自己起的短名。没有案组时退回「同阶段多案」的消歧用案名 */}
          {c.groupName && !hideGroupName ? c.groupName : c.name}
          {ambiguous && c.groupName && !hideGroupName && <span className="ml-1 text-muted-foreground/60">· {c.name}</span>}
        </div>
      )}

      {/* 血缘缺口就摆在这一案自己的卡上（不藏进菜单）：顶部把它算成一条独立程序线，
          这里就是补它的地方。已接上的不显示——那不是待办。 */}
      {showLineageHint && onLinkPrevious && !c.prev && (
        <div className="pr-5 pt-1 text-[11.5px] text-muted-foreground max-[680px]:pr-3.5">
          未关联前序案件
          <span className="mx-1 text-border">·</span>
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
        parts={caseMetaParts(c)}
        className="pr-5 pt-[7px] text-[12.5px] leading-[1.9] text-muted-foreground tabular-nums max-[680px]:pr-3.5"
      />

      {legGroups.length > 0 && (
        <div className="mr-5 mt-[9px] flex flex-col gap-px rounded-[9px] border border-border-light bg-background px-3 py-2 text-[12.5px] leading-[1.9] text-muted-foreground max-[680px]:mr-3.5">
          {/* 一行一个地位，判决书逻辑顺序（原告 → 被告 → 第三人），排序在 legalStatusGroups */}
          {legGroups.map((g) => (
            <div key={g.status}>
              <b className="font-[620] text-secondary-foreground">{g.status}</b> {g.names.join('、')}
            </div>
          ))}
        </div>
      )}

      {bindingQ.isError && (
        <div className="pr-5 pt-1 text-[11.5px] text-muted-foreground max-[680px]:pr-3.5">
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
      ) : bindingQ.isPending ? (
        <div className="pr-5 pt-2 pb-4 text-xs text-muted-foreground max-[680px]:pr-3.5">正在读取案件材料…</div>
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
          {entries.length === 0 ? (
            <EmptyBlock className="justify-start px-0 py-2 text-left text-xs text-muted-foreground/70">
              还没有项目日志
            </EmptyBlock>
          ) : (
            entries.map((e, i) => (
              <div
                key={e.key}
                className={
                  'relative grid grid-cols-[80px_16px_1fr] pb-[15px] max-[680px]:grid-cols-[66px_14px_1fr] ' +
                  (i === entries.length - 1 ? 'pb-2' : '')
                }
              >
                {/* 竖线贯穿到下一条（最后一条不画），点用元素而非伪元素便于对齐 */}
                {i < entries.length - 1 && (
                  <span className="absolute top-3.5 -bottom-1 left-[87px] w-px bg-border-light max-[680px]:left-[72px]" />
                )}
                <span className="pt-px text-right text-xs whitespace-nowrap text-muted-foreground tabular-nums">{e.date}</span>
                <span className="relative">
                  <span className="absolute top-[6px] left-[5px] size-[7px] rounded-full bg-border" />
                </span>
                <span className="min-w-0 pl-1.5">
                  {/* 日志正文可能含法院短信里的长 URL：切分段渲染，URL 显示为
                      「查看链接」超链接（新标签打开）；纯文本段仍 break-words
                      防止不可断行串撑破窄屏 */}
                  <span className="block text-[13.5px] leading-[1.55] break-words text-secondary-foreground">
                    {splitLinkText(e.text).map((seg, si) =>
                      seg.kind === 'url' ? (
                        <a
                          key={si}
                          href={seg.value}
                          target="_blank"
                          rel="noopener noreferrer"
                          title={seg.value}
                          className="cursor-pointer text-primary underline decoration-primary/40 underline-offset-3 hover:decoration-primary"
                        >
                          查看链接 ↗
                        </a>
                      ) : (
                        <span key={si}>{seg.value}</span>
                      ),
                    )}
                  </span>
                  {(e.who || e.n > 1) && (
                    <span className="mt-0.5 block text-[11.5px] text-muted-foreground/80 tabular-nums">
                      {e.who}
                      {e.n > 1 && <MergedTimes dates={e.dates} />}
                    </span>
                  )}
                  {e.atts.length > 0 && (
                    <span className="mt-1 flex flex-wrap gap-1.5">
                      {e.atts.map((a) => {
                        // 没有原件（media_url 为空）就别装成按钮：点开只会得到空白页
                        const clickable = Boolean(a.mediaUrl)
                        const Tag = clickable ? 'button' : 'span'
                        return (
                        <Tag
                          key={a.id}
                          {...(clickable ? { type: 'button' as const, onClick: () => void openAttachment(a.mediaUrl) } : {})}
                          title={clickable ? '预览 ' + a.name : a.name + '（原件未上传）'}
                          className={
                            'inline-flex max-w-full min-w-0 items-center rounded-[6px] border border-border-light bg-background px-2 py-[1px] text-[11px] text-muted-foreground ' +
                            (clickable ? 'cursor-pointer transition-colors hover:border-input hover:text-foreground' : 'opacity-70')
                          }
                        >
                          {/* 左列在 AI 工作区展开时压到 ~300px：宽度全部交给容器
                              （max-w-full），flex 子项 min-w-0 才能让 truncate 生效。
                              chip 用短名（去 _ 后缀与扩展名），委托人尾巴在时间轴
                              里是噪音；hover title 看全名 */}
                          <span className="min-w-0 truncate" title={a.name}>
                            📎 {shortDocName(a.name)}
                          </span>
                        </Tag>
                        )
                      })}
                    </span>
                  )}
                </span>
              </div>
            ))
          )}
        </div>
      )}
    </div>
  )
}

/**
 * 合并日志的「×N」：点开看每次发生的日期。
 *
 * 合并行显示的是最新一次，`×N` 只说明次数——律师要的往往是**第一次**是什么时候
 * （比如「对方已经催了三次」的起点），所以把日期清单挂在 ×N 上，点一下展开。
 */
function MergedTimes({ dates }: { dates: string[] }) {
  const [open, setOpen] = useState(false)
  return (
    <span className="ml-2">
      <button
        type="button"
        className="cursor-pointer underline decoration-dotted underline-offset-2 hover:text-foreground"
        title={open ? '收起每次日期' : '相同内容的日志已合并，点开看每次日期'}
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        ×{dates.length}
      </button>
      {open && (
        <span className="mt-0.5 block text-[11px] text-muted-foreground/70">
          各次：{dates.join('、')}
        </span>
      )}
    </span>
  )
}

/** 「下一步」行：合同勾选、紧接最后一个已启动阶段之后、还没立案的那个程序 */
export function NextStageRow({ stage, onCreate }: { stage: string; onCreate: () => void }) {
  return (
    <Card className="flex flex-wrap items-center gap-3 px-5 py-3.5 max-[680px]:px-3.5">
      <span className="size-[11px] flex-none rounded-full border-[1.5px] border-dashed border-border" />
      <span className="text-sm font-[620] text-muted-foreground">{stage}</span>
      <span className="text-[12.5px] text-muted-foreground/70">未启动 · 合同已勾选的下一程序</span>
      <span className="ml-auto max-[680px]:ml-0">
        <ActionButton onClick={onCreate} title={'在当前委托下新建一个' + stage + '案件'}>
          ＋ 新建{stage}案件
        </ActionButton>
      </span>
    </Card>
  )
}
