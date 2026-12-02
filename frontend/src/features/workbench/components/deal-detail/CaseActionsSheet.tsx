import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ChevronDown, Info, Wrench } from 'lucide-react'

import { Sheet, SheetBody, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { cn } from '@/lib/utils'

import { getOaFilingSession, listOaFilingConfigs, startOaFiling } from '../../api'
import { workbenchKeys } from '../../hooks/use-workbench-data'
import { ArchiveSummaryCard } from './archive/ArchiveSummaryCard'
import { useArchiveChecklist } from './archive/use-archive-checklist'
import { CaseDocumentsGroup } from './CaseDocumentsGroup'
import { OaLinkDialog } from './OaLinkDialog'
import { ProjectOaGroup } from './ProjectOaGroup'
import { CourtActionsGroup } from './CourtActionsGroup'
import { useDemoSection } from './use-demo-section'
import { MilestoneList, NextActionCard } from './MilestoneUI'
import { deriveMilestones, deriveNextAction, type Milestone } from './next-action'
import { statusLabel, useActionSession, type ActionRun } from './use-action-session'

/**
 * 「办理」抽屉 —— 一个入口，**两个互斥的作用域**（靠 `caseId` 分，不靠两套代码）。
 *
 * | 从哪进 | 作用域 | 抽屉里有什么 |
 * | --- | --- | --- |
 * | 案件卡「办理」（`caseId` 有值） | **本案级** | 一张网立案 / 申请担保（含询价）/ 同步一张网案号 / 所函与用印 |
 * | 页头「项目办理」（`caseId=null`） | **项目级** | 建议下一步 + 建卷/归档里程碑 + OA 建卷·同步 OA 案号·开票·归档页 + 归档摘要 |
 *
 * ═══ 为什么本案级只有两排动作行，没有里程碑也没有「建议下一步」═══
 * 立案与同步案号的入口**已经在案件卡上**（卡片右上两个按钮 + 案号 chips + 在办/已结），
 * 抽屉里再摆一条「到法院立案 · 未立案」的里程碑，就是把卡上那句话换个位置抄第二遍。
 * 所以本案级只摆卡片上没有的那几件（担保 / 所函 / 用印），并保留立案一行作为
 * 「为什么点不了」的诊断位（法院账号、管辖法院、插件，见 `CourtActionsGroup`）。
 *
 * ═══ 为什么项目级的东西一件都不许出现在本案级 ═══
 * 建卷 / 开票 / 结案归档都是**合同级**的一次性动作：一个委托只建一个 OA 卷、整案只归档一次。
 * 摆在某个审级的抽屉里，读起来就是「二审还要再建一次卷、再开一次票」——那正是这套界面
 * 一开始要消灭的误读。所以这里**不是把项目级动作置灰**，而是根本不渲染。
 */
export function CaseActionsSheet({
  open,
  onClose,
  contractId,
  contractName,
  caseId,
  caseLabel,
  litigation,
  invoicedAmount,
  oaCaseNumber,
  oaUrl,
  oaGuid,
  archived,
  onChanged,
}: {
  open: boolean
  onClose: () => void
  /** 委托合同 id —— 项目级动作的入参，也是归档清单的主键 */
  contractId: number
  /** 项目短名（页头同一个来源），只用于抬头 */
  contractName?: string
  /** 当前案件；`null` = 从页头打开，**这个抽屉就只办项目级的事** */
  caseId?: number | null
  /** 审级名（一审 / 二审 / 执行…） */
  caseLabel?: string
  /**
   * 是否诉讼类项目（`deal.lit`：civil/criminal/administrative/labor/intl）。
   * 非诉 / 顾问项目没有法院侧动作：不出立案、不出担保——硬给按钮只会让人以为「忘了立案」。
   */
  litigation: boolean
  /** 已开票金额（`deal.totalInvoiced`） */
  invoicedAmount?: string | null
  /** 律所 OA 卷号（`deal.no`）；空 = 未建卷 */
  oaCaseNumber?: string | null
  /** 合同上的 OA 链接（`deal.oaUrl`）：带 keyid，开票/归档页本机直开靠它 */
  oaUrl?: string | null
  /** 律所ID（`deal.oaGuid`）：比从 oaUrl 抠 keyid 更可靠，老数据没落 url 时也直开 */
  oaGuid?: string | null
  /** 项目是否已归档，来自 `deal.status === 'archived'` */
  archived?: boolean
  /** 归档成功后刷新合同与案件（状态变了，左栏与列表都要重取） */
  onChanged: () => void
}) {
  /** 作用域的唯一判据：带着案件进来 = 只办这个审级 */
  const hasCase = litigation && caseId != null

  /** OA 配置只有项目级（建卷）用；本案级不读，就少发一个请求 */
  const oaQ = useQuery({
    queryKey: workbenchKeys.oaFilingConfigs,
    queryFn: listOaFilingConfigs,
    enabled: open && !hasCase,
    staleTime: 10 * 60_000,
  })
  /** 归档进度：与摘要卡共用 queryKey（同一份缓存），这里只用来推里程碑。本案级不读 */
  const archiveQ = useArchiveChecklist(contractId, open && !hasCase)
  const oaConfig = oaQ.data?.[0]

  const missingRequired =
    archiveQ.data?.items.filter((i) => i.required && !i.completed && i.template == null).length ?? 0
  const milestones = deriveMilestones({
    oaCaseNumber,
    oaCredentialReady: oaQ.data ? (oaConfig?.has_credential ?? false) : null,
    archive: archiveQ.data
      ? {
          ready: missingRequired === 0,
          done: archiveQ.data.completed_count,
          total: archiveQ.data.total_count,
          missingRequired,
        }
      : null,
    archived: archived === true,
  })
  const next = deriveNextAction(milestones)

  const { run, statusOf } = useActionSession()
  /** 演示定位参数（见 use-demo-section）；产品路径上是 null */
  const demoSection = useDemoSection()
  /** 项目级的「按需办理」默认折叠（低频动作不占常驻空间）；演示第 ⑦ 站靠 `focus` 滚过去，不靠预展开 */
  const [toolsOpen, setToolsOpen] = useState(false)
  const [workbenchOpen, setWorkbenchOpen] = useState(() => demoSection === 'archive')
  const [oaLinkOpen, setOaLinkOpen] = useState(false)

  const startOA = () =>
    void run(
      'oa',
      async () => {
        if (!oaConfig) return { done: true, text: '没有可用的 OA' }
        const res = await startOaFiling({ siteName: oaConfig.id, contractId, caseId: caseId ?? null })
        return { sessionId: res.id, text: [statusLabel(res.status), res.error_message].filter(Boolean).join(' · ') }
      },
      (id) => getOaFilingSession(id),
    )

  const nextRun: ActionRun | null = !next ? null : next.key === 'oa' ? statusOf('oa') : null

  /** 项目级下一步按钮该说什么、点了做什么、为什么点不了 */
  const nextMeta = (m: Milestone | null): { text: string; reason?: string; onAction: () => void } => {
    if (!m) return { text: '开始', onAction: () => undefined }
    if (m.key === 'oa') {
      return {
        text: '提交 OA',
        reason: oaQ.isPending
          ? '正在读取 OA 配置…'
          : oaConfig && !oaConfig.has_credential
            ? '缺 OA 登录凭证：先去后台「账号凭证」配一条'
            : undefined,
        onAction: startOA,
      }
    }
    // archive：下一步是「去把清单补齐并归档」，进工作台而不是直接确认（清单可能还没齐）
    return { text: '打开工作台', onAction: () => setWorkbenchOpen(true) }
  }
  const meta = nextMeta(next)

  return (
    <Sheet open={open} onOpenChange={(v) => !v && onClose()}>
      <SheetContent className="w-[520px] max-w-[94vw]">
        <SheetHeader>
          <SheetTitle>办理</SheetTitle>
          <SheetDescription className="mt-1 text-[12.5px] leading-[1.6] break-all">
            <span className="font-[560] text-secondary-foreground">{contractName || `合同 #${contractId}`}</span>
            <span className="mx-[6px] text-border">|</span>
            {hasCase ? `本案 · ${caseLabel || '当前案件'}` : '项目级'}
          </SheetDescription>
        </SheetHeader>

        <SheetBody className="px-6 pt-3">
          {hasCase ? (
            <>
              {/* 本案级：卡片上没有的那几件（担保 / 所函 / 用印）+ 立案的诊断位 */}
              <CourtActionsGroup
                caseId={caseId}
                caseLabel={caseLabel}
                run={run}
                statusOf={statusOf}
                onDone={onChanged}
                focus={demoSection === 'court'}
              />
              <CaseDocumentsGroup caseId={caseId} caseLabel={caseLabel} />
            </>
          ) : (
            <>
              {/* 项目级 ① 下一步：整屏唯一的主行动位 */}
              <NextActionCard
                milestone={next}
                actionText={meta.text}
                disabledReason={meta.reason}
                run={nextRun}
                onAction={meta.onAction}
              />

              {/* 项目级 ② 里程碑：做完的安静下来，结果摆在明面上；每一行都能自己动手 */}
              <div className="mt-3.5">
                <MilestoneList
                  milestones={milestones}
                  actions={{
                    oa: {
                      text: milestones.find((m) => m.key === 'oa')?.state === 'done' ? '重跑' : '提交 OA',
                      onAction: startOA,
                      running: statusOf('oa')?.running,
                      disabled: !oaConfig?.has_credential,
                      title: oaConfig?.has_credential ? '在律所 OA 建卷' : '缺 OA 凭证',
                    },
                    archive: {
                      text: archived === true ? '查看' : '打开工作台',
                      onAction: () => setWorkbenchOpen(true),
                      title: '打开归档工作台（清单 / 材料 / 确认归档）',
                    },
                  }}
                />
              </div>

              {/* 项目级 ③ 按需办理：低频 / 可重复，默认折叠 */}
              <button
                type="button"
                className="mt-3 flex w-full items-center gap-2 rounded-[12px] border border-border bg-card px-3.5 py-2.5 text-left transition-colors hover:bg-secondary/40"
                onClick={() => setToolsOpen((v) => !v)}
                aria-expanded={toolsOpen}
              >
                <span className="grid size-[26px] flex-none place-items-center rounded-[8px] border border-border-light bg-secondary/60 text-secondary-foreground">
                  <Wrench className="size-[13px]" aria-hidden />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block text-[12.5px] leading-[1.5] font-[620]">按需办理</span>
                  <span className="mt-[1px] block text-[11px] leading-[1.5] text-muted-foreground">
                    重跑建卷 · 同步 OA 案号 · 申请开票 · OA 归档页
                  </span>
                </span>
                <ChevronDown className={cn('size-4 flex-none text-muted-foreground transition-transform', toolsOpen && 'rotate-180')} aria-hidden />
              </button>

              {toolsOpen && (
                <ProjectOaGroup
                  contractId={contractId}
                  oaConfig={oaConfig}
                  oaPending={oaQ.isPending}
                  oaError={oaQ.isError}
                  invoicedAmount={invoicedAmount}
                  oaCaseNumber={oaCaseNumber}
                  oaUrl={oaUrl}
                  oaGuid={oaGuid}
                  oaRun={statusOf('oa')}
                  onSubmitOA={startOA}
                  onImportCaseNo={() => setOaLinkOpen(true)}
                />
              )}

              {/* 项目级 ④ 归档：整个委托一起结案；抽屉里只留摘要，清单本体在工作台 */}
              <div className="mt-3">
                <ArchiveSummaryCard
                  contractId={contractId}
                  workbenchOpen={workbenchOpen}
                  onWorkbenchOpenChange={setWorkbenchOpen}
                  onArchived={() => {
                    onChanged()
                    onClose()
                  }}
                />
              </div>

              <OaLinkDialog
                open={oaLinkOpen}
                onOpenChange={setOaLinkOpen}
                contractId={contractId}
                defaultCaseNo={oaCaseNumber}
                onLinked={onChanged}
              />
            </>
          )}

          <p className="mt-4 flex items-start gap-1.5 border-t border-border-light pt-3 text-[11px] leading-[1.6] text-muted-foreground/85">
            <Info className="mt-[2px] size-[11px] flex-none" aria-hidden />
            <span>点下去都是真的提交（法院 / OA / 保险公司），不是演练；后台跑几十秒到几分钟，可以关掉抽屉等结果。</span>
          </p>
        </SheetBody>
      </SheetContent>
    </Sheet>
  )
}
