import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ChevronDown, Info, Wrench } from 'lucide-react'

import { Sheet, SheetBody, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { cn } from '@/lib/utils'

import { getFilingInfo, getFilingSession, getOaFilingSession, listOaFilingConfigs, startFiling, startOaFiling, syncYizhangwangCase } from '../../api'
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
import { ActionButton } from './ui'

/**
 * 「办理」抽屉 —— **一条里程碑线 + 一个下一步**，而不是七个平权按钮。
 *
 * ═══ 为什么改成这样 ═══
 * 抽屉里绝大多数动作一辈子只做一次（建卷 / 立案 / 归档），少数可以重复但低频
 * （担保 / 所函 / 用印 / 开票）。旧版把它们摆成 7 个同权按钮 + 4 段说明，
 * 每次打开都要重读一遍已经做完的事，一屏还装不下。
 * 现在：
 *   ① **下一步**（唯一主行动位，由状态推导，见 next-action.ts）
 *   ② **里程碑线**（做过的安静下来并显示结果：卷号 / 案号 / 已归档）
 *   ③ **按需办理**（默认折叠：担保 / 所函 / 用印 / 开票 / 重跑）
 *   ④ **归档摘要**（清单本体搬进全屏工作台，这里只留进度 + 能不能归档）
 *
 * ═══ 层级没变，只是不再重复说 ═══
 * 项目级 = 建卷 / 开票 / 归档；本案级 = 立案 / 担保 / 所函与用印。
 * 每条里程碑和每个按需动作上都标着 scope，抬头那段解释每组只留一句。
 */
export function CaseActionsSheet({
  open,
  onClose,
  contractId,
  contractName,
  caseId,
  caseLabel,
  caseNumbers,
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
  /** 当前案件；`null` = 从页头打开，只做项目级动作 */
  caseId?: number | null
  /** 审级名（一审 / 二审 / 执行…） */
  caseLabel?: string
  /** 本案已有案号（非空 = 已立案），来自案件行 */
  caseNumbers?: string[]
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
  const hasCase = litigation && caseId != null

  const oaQ = useQuery({
    queryKey: ['workbench', 'oa-filing-configs'],
    queryFn: listOaFilingConfigs,
    enabled: open,
    staleTime: 10 * 60_000,
  })
  /** 立案里程碑要知道「有没有这个法院的账号」；与 CourtActionsGroup 共用 queryKey，只发一次请求 */
  const filingQ = useQuery({
    queryKey: ['workbench', 'filing-info', caseId],
    queryFn: () => getFilingInfo(caseId as number),
    enabled: open && hasCase,
    staleTime: 60_000,
  })
  /** 归档进度：与摘要卡共用 queryKey（同一份缓存），这里只用来推里程碑 */
  const archiveQ = useArchiveChecklist(contractId, open)
  const oaConfig = oaQ.data?.[0]

  const missingRequired =
    archiveQ.data?.items.filter((i) => i.required && !i.completed && i.template == null).length ?? 0
  const milestones = deriveMilestones({
    litigation,
    hasCase,
    oaCaseNumber,
    caseNumbers,
    oaCredentialReady: oaQ.data ? (oaConfig?.has_credential ?? false) : null,
    courtCredentialReady: filingQ.data ? filingQ.data.has_court_credential : null,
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
  /** 演示定位参数（见 use-demo-section）；产品路径上是 null，下面三处初始化因此都不变 */
  const demoSection = useDemoSection()
  /**
   * 「按需办理」默认折叠（低频动作不占常驻空间）。演示第 ⑦ 站要停在一张网立案上，
   * 而那一组就在折叠区里——不展开的话它根本不会挂载，也就无从定位。
   */
  const [toolsOpen, setToolsOpen] = useState(() => demoSection === 'court')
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

  /** 同步案号：一张网回填案号 + 审判组织成员（幂等）。成功要 `onChanged()`：案号与成员都不在本地算 */
  const startSync = () =>
    void run('sync', async () => {
      const r = await syncYizhangwangCase(caseId as number)
      onChanged()
      return { done: true, text: r.message }
    }, () => Promise.resolve({}))

  const startFilingAction = () =>
    run(
      'filing',
      () =>
        startFiling({ caseId: caseId as number }).then((r) => ({
          sessionId: r.session_id,
          text: [statusLabel(r.status), r.message].filter(Boolean).join(' · '),
        })),
      (id) => getFilingSession(id),
    )

  const nextRun: ActionRun | null = !next
    ? null
    : next.key === 'oa'
      ? statusOf('oa')
      : next.key === 'filing'
        ? statusOf('filing')
        : null

  /** 下一步按钮该说什么、点了做什么、为什么点不了 */
  const nextMeta = (m: Milestone | null): { text: string; reason?: string; onAction: () => void } => {
    if (!m) return { text: '开始', onAction: () => undefined }
    if (m.key === 'oa') {
      return {
        text: '提交 OA',
        reason: oaQ.isPending ? '正在读取 OA 配置…' : oaConfig && !oaConfig.has_credential ? '缺 OA 登录凭证：先去后台「账号凭证」配一条' : undefined,
        onAction: startOA,
      }
    }
    if (m.key === 'filing') {
      const info = filingQ.data
      return {
        text: '开始立案',
        reason: filingQ.isPending
          ? '正在读取立案信息…'
          : !info
            ? '立案信息读不到：法院自动化插件可能没装（后端未加载 plugins/court_automation）'
            : !info.has_court_credential
              ? '缺这个法院的一张网账号：先去后台「账号凭证」配一条'
              : !info.court_name
                ? '未设管辖法院：先在案件的「主管机关」里填受理法院'
                : undefined,
        onAction: () => void startFilingAction(),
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
            {hasCase
              ? `本案 ${caseLabel || '当前案件'}`
              : litigation
                ? '项目级 · 法院立案在对应案件卡里做'
                : '非诉项目 · 没有法院立案'}
          </SheetDescription>
        </SheetHeader>

        <SheetBody className="px-6 pt-3">
          {/* ① 下一步：整屏唯一的主行动位 */}
          <NextActionCard
            milestone={next}
            actionText={meta.text}
            disabledReason={meta.reason}
            run={nextRun}
            onAction={meta.onAction}
          />

          {/* ② 里程碑：做完的安静下来，结果摆在明面上；**每一行都能自己动手** */}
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
                filing: hasCase
                  ? {
                      text: milestones.find((m) => m.key === 'filing')?.state === 'done' ? '重跑' : '开始立案',
                      onAction: () => void startFilingAction(),
                      running: statusOf('filing')?.running,
                      disabled: filingQ.data ? !filingQ.data.has_court_credential : false,
                      title: '通过一张网把本案提交到法院',
                    }
                  : undefined,
                archive: {
                  text: archived === true ? '查看' : '打开工作台',
                  onAction: () => setWorkbenchOpen(true),
                  title: '打开归档工作台（清单 / 材料 / 确认归档）',
                },
              }}
            />
            {hasCase && (
              <div className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 px-1">
                <span className="min-w-0 flex-1 text-[11px] leading-[1.5] text-muted-foreground/80">{statusOf('sync')?.text ?? '立案提交到法院后才有案号：点「同步案号」从一张网把案号与审判组织成员拉回来（幂等，可重复点）'}</span>
                <ActionButton sm onClick={startSync} disabled={statusOf('sync')?.running} title="按案件上的一张网ID 同步；缺一张网ID / 缺一张网账号会在这里直接说清">同步案号</ActionButton>
              </div>
            )}
            <p className="mt-1.5 px-1 text-[11px] leading-[1.55] text-muted-foreground/80">
              顺序只是建议：任何一项都能先做。已经在 OA 建好卷了？用下面 OA 那行的「导入案号」同步过来。
            </p>
          </div>

          {/* ③ 按需办理：低频 / 可重复，默认折叠 */}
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
                申请担保 · 所函与用印 · 开票 · 重跑建卷 / 立案
              </span>
            </span>
            <ChevronDown className={cn('size-4 flex-none text-muted-foreground transition-transform', toolsOpen && 'rotate-180')} aria-hidden />
          </button>

          {toolsOpen && (
            <>
              <ProjectOaGroup
                contractId={contractId}
                oaConfig={oaConfig}
                oaPending={oaQ.isPending}
                oaError={oaQ.isError}
                invoicedAmount={invoicedAmount}
                oaUrl={oaUrl}
                oaGuid={oaGuid}
                oaRun={statusOf('oa')}
                onSubmitOA={startOA}
                onImportCaseNo={() => setOaLinkOpen(true)}
              />

              {!litigation ? null : hasCase ? (
                <CourtActionsGroup
                  caseId={caseId}
                  caseLabel={caseLabel}
                  run={run}
                  statusOf={statusOf}
                  focus={demoSection === 'court'}
                />
              ) : null}

              {hasCase ? <CaseDocumentsGroup caseId={caseId} caseLabel={caseLabel} /> : null}
            </>
          )}

          {/* ④ 归档：抽屉里只留摘要，清单本体在工作台 */}
          <div className="mt-3">
            <OaLinkDialog
        open={oaLinkOpen}
        onOpenChange={setOaLinkOpen}
        contractId={contractId}
        defaultCaseNo={oaCaseNumber}
        onLinked={onChanged}
      />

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

          <p className="mt-4 flex items-start gap-1.5 border-t border-border-light pt-3 text-[11px] leading-[1.6] text-muted-foreground/85">
            <Info className="mt-[2px] size-[11px] flex-none" aria-hidden />
            <span>
              每一项点下去都是真的提交到法院 / OA / 保险公司，不是演练。执行在后台开浏览器跑，几十秒到几分钟；
              可以关掉抽屉，回来看结果。
            </span>
          </p>
        </SheetBody>
      </SheetContent>
    </Sheet>
  )
}
