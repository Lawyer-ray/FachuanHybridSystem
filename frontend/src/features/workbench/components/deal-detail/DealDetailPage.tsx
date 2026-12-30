import { useCallback, useEffect, useMemo, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Navigate, useParams } from 'react-router'

import { EmptyBlock, ErrorBlock } from '@/components/shared/AsyncState'
import { projectEdit } from '@/app/paths'

import { stageLabelsToCodes } from '../../contract-enums'
import {
  caseBranches,
  chainShape,
  chainSteps,
  chainSummary,
  nextCaseSource,
  trimPlan,
} from './detail-domain'
import { CaseTreeOverview } from './CaseTreeOverview'
import { ChainStepper } from './ChainStepper'
import { NextStageRow } from './CaseSection'
import { LinkPreviousCaseDialog } from './LinkPreviousCaseDialog'
import { DetailLoadingSkeleton } from './DetailLoadingSkeleton'
import { useDelayedLoading } from './useDelayedLoading'
import { DetailRail } from './DetailRail'
import { CaseActionsSheet } from './CaseActionsSheet'
import { DealDetailDialogs } from './DealDetailDialogs'
import { ContractFileOverlays } from './ContractFileOverlays'
import { DETAIL_PAGE_CLS, DealDocLayout } from './DealDocLayout'
import { ProjectWorkbenchHero } from './ProjectWorkbenchHero'
import { ProjectCaseList } from './ProjectCaseList'
import { ProjectDeadlinesCard, ProjectReadinessCard } from './ProjectSummaryCards'
import { ProjectLogBar } from './ProjectLogBar'
import { ProjectDraftPicker } from './ProjectDraftPicker'
import type { FolderEntryMutation } from './folder-tree-types'
import { useDocPreview } from './use-doc-preview'
import { useDraftDialog } from './use-draft-dialog'
import { useDealCopilotContext, useDealDetailPage } from './use-deal-detail-page'
import { refetchContractAndCases } from './refetch-contract'
import { ActionButton, Card, DetailError } from './ui'
import type { FolderOwnerKind } from '../../api'
import type { DealCase } from '../../types'

/** 正在预览的文件（同旧页：合同文件夹 + 案件文件夹都走 DealDocLayout 文档栏） */
type PickedFile = {
  kind: FolderOwnerKind
  ownerId: number
  subpath: string
  name: string
  size?: number
  modified_at?: string
  mtime?: number
}

/**
 * 诉讼项目详情页 = 项目工作台（总览与入口）。
 *
 * 布局：顶部 hero（项目名 / 类型状态徽标 / 当事人 / 标的额 / 收案日 / 快捷动作）
 * → 主区（诉讼程序图或进度条 + 项下案件紧凑卡清单 + 关键期限 + 就绪度/材料摘要 + 下一步建案行）
 * → 右栏 DetailRail（期限 / 当事人 / 联系人 / 律师 / 收费 / 合同文件夹）。
 *
 * 项目页不再内嵌每案的完整操作面板（日志 / 文件夹 / 证据 / 生成文书 / 办理）：
 * 一案一个 `/projects/:projectId/cases/:caseId` 详情页，项目页的卡片只负责总览与跳转。
 * 「记日志」在项目页保留一行快捷入口（选案件 + QuickCapture），写案件时间轴。
 */
export function DealDetailPage() {
  const { id } = useParams<{ id: string }>()
  const [reviewTarget, setReviewTarget] = useState<{ subpath: string; name: string } | null>(null)
  const { contractId, valid, d, deal, plan, ordered, deadlines, contacts, money, next } = useDealDetailPage(id)
  const [hl, setHl] = useState<number | null>(null)

  /** 弹窗/抽屉状态统一放前面（回调里引用） */
  const [deadlineOpen, setDeadlineOpen] = useState(false)
  const [caseOpen, setCaseOpen] = useState(false)
  const [actionsFor, setActionsFor] = useState<{ id: number | null; label: string } | null>(null)
  const [linkFor, setLinkFor] = useState<DealCase | null>(null)
  const [newCaseId, setNewCaseId] = useState<number | null>(null)
  const [logOpen, setLogOpen] = useState(false)
  const [payOpen, setPayOpen] = useState(false)
  const [draftPickerOpen, setDraftPickerOpen] = useState(false)

  const pickedStillMine = useCallback((ev: FolderEntryMutation, cur: PickedFile) => {
    if (cur.kind !== ev.kind || cur.ownerId !== ev.ownerId) return false
    const affected = ev.type === 'rename' ? ev.from : ev.subpath
    return cur.subpath === affected || cur.subpath.startsWith(`${affected}/`)
  }, [])

  const { picked, setPicked, immersive, setImmersive, closePreview, onFolderMutated, docSideBySide, doc } =
    useDocPreview<PickedFile>({ isStale: pickedStillMine })
  const guardDirty = doc.guard
  const markDirty = doc.markDirty

  const openContractFile = useCallback(
    (f: { subpath: string; name: string; size?: number; modified_at?: string; mtime?: number }) => {
      guardDirty(() => setPicked({ ...f, kind: 'contract', ownerId: deal?.id ?? 0 }))
    },
    [deal?.id, guardDirty, setPicked],
  )
  const draft = useDraftDialog((f) => guardDirty(() => setPicked(f)))

  const defaultCaseName = useMemo(() => {
    const cause = ordered.at(-1)?.cause ?? ''
    const a = deal?.parties?.client
    const b = deal?.parties?.other
    if (a && b) return `${a}诉${b}${cause}`
    return `${deal?.client ?? ''}·${next ?? ''}`
  }, [deal?.parties?.client, deal?.parties?.other, deal?.client, ordered, next])

  const branches = useMemo(() => caseBranches(ordered), [ordered])
  const shape = chainShape(branches)
  const showStepper = shape === 'chain' || (shape === 'none' && plan.length > 0)
  const showOverview = shape === 'multi'
  const nextSource = useMemo(() => nextCaseSource(plan), [plan])
  const stageChips = useMemo(() => plan.map((p) => ({ stage: p.stage, state: p.state })), [plan])
  const steps = useMemo(() => chainSteps(trimPlan(plan)), [plan])

  /**
   * 新建案件的阶段：优先合同里下一个未启动阶段；否则退到最后一个已启动阶段（同阶段多案，
   * 如两个被告各立一审）。合同一个代理阶段都没勾且无案件时没有可建阶段（按钮不露出）。
   */
  const createStage = next ?? plan.at(-1)?.stage ?? ''
  // 后端要求 current_stage 必须属于合同勾选的代理阶段：合同一个阶段都没勾时不露出建案入口
  const canCreateCase =
    createStage !== '' &&
    deal?.stages.includes(createStage) &&
    stageLabelsToCodes([createStage]).length > 0
  const onCreateCase = useCallback(() => setCaseOpen(true), [])

  const queryClient = useQueryClient()
  const onScheduleChanged = useCallback(() => {
    refetchContractAndCases(queryClient, contractId)
    void queryClient.invalidateQueries({ queryKey: ['workbench', 'case-reminders', contractId] })
  }, [queryClient, contractId])
  const onMoneyChanged = useCallback(() => {
    refetchContractAndCases(queryClient, contractId)
  }, [queryClient, contractId])
  const onAddPayment = useCallback(() => setPayOpen(true), [])

  useDealCopilotContext(deal, '委托详情')

  const jump = useCallback((caseId: number) => {
    const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    document.getElementById('case-' + caseId)?.scrollIntoView({
      behavior: reduce ? 'auto' : 'smooth',
      block: 'start',
    })
    setHl(caseId)
  }, [])

  useEffect(() => {
    if (newCaseId == null) return
    if (!ordered.some((c) => c.id === newCaseId)) return
    jump(newCaseId)
    setNewCaseId(null)
  }, [newCaseId, ordered, jump])
  useEffect(() => {
    if (hl == null) return
    const t = window.setTimeout(() => setHl(null), 1800)
    return () => window.clearTimeout(t)
  }, [hl])

  const showSkeleton = useDelayedLoading(d.isLoading)
  if (!valid) return <Navigate to="/projects" replace />
  if (d.isLoading) return <DetailLoadingSkeleton variant="deal" visual={showSkeleton} />
  if (d.error || !deal) return <DetailError error={d.error ?? '委托不存在'} onRetry={() => d.refetch()} />

  const onDraftClick = () => setDraftPickerOpen(true)

  return (
    <main className={DETAIL_PAGE_CLS}>
      <ProjectWorkbenchHero
        deal={deal}
        cases={ordered}
        stageChips={showStepper || showOverview ? undefined : stageChips}
        deadlines={deadlines}
        today={d.today}
        onCreateCase={canCreateCase ? onCreateCase : undefined}
        onLog={ordered.length > 0 ? () => setLogOpen((v) => !v) : undefined}
        onDraft={ordered.length > 0 ? onDraftClick : undefined}
        draftDisabled={ordered.length === 0}
        onOpenActions={() => setActionsFor({ id: null, label: '' })}
      />

      <DealDocLayout
        kind={picked?.kind ?? 'contract'}
        picked={picked}
        docSideBySide={docSideBySide}
        ownerId={picked?.ownerId ?? deal.id}
        widthStorageKey="fachuan:deal:preview-width"
        immersive={immersive}
        onToggleImmersive={() => setImmersive((v) => !v)}
        onClose={closePreview}
        onSaved={() => void d.refetch()}
        onReview={picked?.kind === 'contract' ? (f) => setReviewTarget(f) : undefined}
        onDirtyChange={markDirty}
        rail={
          <DetailRail
            deadlines={deadlines}
            today={d.today}
            contactGroups={contacts}
            team={deal.team}
            deal={deal}
            moneyRows={money}
            onAddDue={() => setDeadlineOpen(true)}
            onAddPayment={onAddPayment}
            onMoneyChanged={onMoneyChanged}
            onOpenFile={openContractFile}
            onReviewFile={(f) => setReviewTarget(f)}
            folderSelectedSubpath={picked?.kind === 'contract' ? picked.subpath : null}
            onFolderMutated={onFolderMutated}
          />
        }
      >
        <div className="min-w-0 space-y-[18px]">
          {logOpen && ordered.length > 0 && (
            <ProjectLogBar cases={ordered} onSaved={onScheduleChanged} onClose={() => setLogOpen(false)} />
          )}
          {showOverview ? (
            <CaseTreeOverview cases={ordered} onJump={jump} />
          ) : showStepper ? (
            <ChainStepper steps={steps} summary={chainSummary(plan)} onJump={jump} />
          ) : null}

          {d.casesError ? (
            <ErrorBlock
              error={d.casesError}
              onRetry={() => d.refetch()}
              retryText="重试"
              className="px-5 py-4 text-body"
            />
          ) : plan.length === 0 && ordered.length === 0 ? (
            <Card>
              <EmptyBlock
                className="px-5 py-8 text-body text-muted-foreground"
                action={
                  <ActionButton to={projectEdit(deal.id)} sm>
                    去编辑代理阶段
                  </ActionButton>
                }
              >
                合同没有勾选代理阶段，也还没有立案的程序
              </EmptyBlock>
            </Card>
          ) : (
            <>
              <ProjectCaseList
                cases={ordered}
                projectId={contractId}
                onCreateCase={canCreateCase ? onCreateCase : undefined}
                onLinkPrevious={shape === 'multi' ? setLinkFor : undefined}
                highlightId={hl}
              />
              <ProjectDeadlinesCard deadlines={deadlines} today={d.today} onAddDue={() => setDeadlineOpen(true)} />
              <ProjectReadinessCard cases={ordered} onCreateCase={canCreateCase ? onCreateCase : undefined} />
            </>
          )}
          {next && !d.casesError && (
            <div>
              <NextStageRow stage={next} onCreate={onCreateCase} />
            </div>
          )}
        </div>
      </DealDocLayout>

      <ContractFileOverlays
        ownerId={deal.id}
        client={deal.parties?.client}
        reviewTarget={reviewTarget}
        onReviewClose={() => setReviewTarget(null)}
      />

      <ProjectDraftPicker
        open={draftPickerOpen}
        cases={ordered}
        projectId={contractId}
        onClose={() => setDraftPickerOpen(false)}
      />

      <DealDetailDialogs
        contractId={contractId}
        deal={deal}
        ordered={ordered}
        next={createStage}
        nextCaseSource={nextSource}
        defaultCaseName={defaultCaseName}
        payOpen={payOpen}
        onPayClose={() => setPayOpen(false)}
        onPaymentSaved={onMoneyChanged}
        caseOpen={caseOpen}
        onCaseClose={() => setCaseOpen(false)}
        onCaseSaved={(caseId) => {
          refetchContractAndCases(queryClient, contractId)
          setNewCaseId(caseId)
        }}
        onScheduleSaved={onScheduleChanged}
        deadlineOpen={deadlineOpen}
        onDeadlineClose={() => setDeadlineOpen(false)}
        doc={doc}
        draft={draft}
      />

      <LinkPreviousCaseDialog
        open={linkFor !== null}
        current={linkFor}
        cases={ordered}
        onClose={() => setLinkFor(null)}
        onSaved={() => refetchContractAndCases(queryClient, contractId)}
      />

      <CaseActionsSheet
        open={actionsFor !== null}
        onClose={() => setActionsFor(null)}
        caseId={actionsFor?.id ?? null}
        caseLabel={actionsFor?.label ?? ''}
        contractId={contractId}
        contractName={deal.client}
        litigation={deal.lit}
        invoicedAmount={deal.totalInvoiced}
        oaCaseNumber={deal.no}
        oaUrl={deal.oaUrl}
        oaGuid={deal.oaGuid}
        archived={deal.status === 'archived'}
        onChanged={() => refetchContractAndCases(queryClient, contractId)}
      />
    </main>
  )
}
