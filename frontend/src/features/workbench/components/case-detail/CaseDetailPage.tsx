import { useCallback, useEffect, useMemo, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Navigate, useLocation, useParams, useSearchParams } from 'react-router'
import { toast } from 'sonner'

import { caseDetail } from '@/app/paths'
import { openCopilot } from '@/features/copilot/launch'
import { DraftDialog } from '@/features/doc-generation'
import { withDownloadTicket } from '@/lib/download-ticket'

import { workbenchKeys } from '../../hooks/use-workbench-data'
import { AddDeadlineDialog } from '../deal-detail/AddDeadlineDialog'
import { buildDeadlines } from '../deal-detail/detail-domain'
import { CaseActionsSheet } from '../deal-detail/CaseActionsSheet'
import { DETAIL_PAGE_CLS, DealDocLayout, type PickedFile } from '../deal-detail/DealDocLayout'
import { DetailLoadingSkeleton } from '../deal-detail/DetailLoadingSkeleton'
import { useDelayedLoading } from '../deal-detail/useDelayedLoading'
import { LinkPreviousCaseDialog } from '../deal-detail/LinkPreviousCaseDialog'
import { refetchContractAndCases } from '../deal-detail/refetch-contract'
import { DetailError } from '../deal-detail/ui'
import { useDocPreview } from '../deal-detail/use-doc-preview'
import { useDraftDialog } from '../deal-detail/use-draft-dialog'

import { CaseDetailHeader } from './CaseDetailHeader'
import { CaseDetailRail } from './CaseDetailRail'
import { CaseDetailTabBar, CaseDetailTabs } from './CaseDetailTabs'
import { CaseOverviewRail } from './CaseOverviewRail'
import { isCaseDetailTab, type CaseDetailTab } from './tabs'
import { caseLawyers, linkedPartyGroups } from './domain'
import { useCaseCopilotContext, useCaseDetail } from './use-case-detail'

type CasePicked = PickedFile & { kind: 'case'; ownerId: number }

/**
 * 案件（子项目）独立详情页：`/cases/:id`。
 *
 * ═══ 为什么从项目页里拆出来 ═══
 * 一个委托下可能挂很多案件（库里实测有 12 案的合同），全塞进项目页案件卡时，
 * 每张卡只能在一屏高内切换日志/文件夹/证据，页面越长越难用。独立页给单个案件
 * 完整空间：左侧日志 / 卷宗 / 证据 / 回传核对四个页签各占整列，右侧只放本案事实
 * （期限 / 当事人 / 联系人 / 律师 / 事实），项目级内容留在项目页，两边不互挤。
 * URL 可刷新可分享，也可从检索、原生端直接打开（`/cases/:id`）。
 *
 * ═══ 文件预览 ═══
 * 卷宗里点文件仍走 `DealDocLayout` + `FilePreviewCard`（kind='case'），与项目页
 * 同一套 OnlyOffice 画布与未保存守卫——独立页不是另一套编辑器。
 */
/** 路由参数：嵌套 `/projects/:id/cases/:caseId` 或孤案 `/cases/:id`（`id` 即案件 id） */
export function CaseDetailPage() {
  const params = useParams<{ id?: string; caseId?: string }>()
  const caseIdParam = params.caseId ?? params.id
  const location = useLocation()
  const qc = useQueryClient()
  const d = useCaseDetail(caseIdParam)
  const {
    caseId,
    valid,
    raw,
    dealCase,
    deal,
    siblings,
    contractId,
    contractName,
    reminders,
    contractReminders,
    today,
  } = d

  const [searchParams, setSearchParams] = useSearchParams()
  const tabParam = searchParams.get('tab')
  const tab: CaseDetailTab = isCaseDetailTab(tabParam) ? tabParam : 'overview'
  /** 页签进 URL（`?tab=logs` 等）：刷新/分享/后退保留当前页签；脏值回落概览 */
  const setTab = useCallback(
    (next: CaseDetailTab) => {
      setSearchParams(
        (prev) => {
          const params = new URLSearchParams(prev)
          if (next === 'overview') params.delete('tab')
          else params.set('tab', next)
          return params
        },
        { replace: true },
      )
    },
    [setSearchParams],
  )
  const [logOpen, setLogOpen] = useState(false)
  const [deadlineOpen, setDeadlineOpen] = useState(false)
  const [caseActionsOpen, setCaseActionsOpen] = useState(false)
  const [linkOpen, setLinkOpen] = useState(false)
  useCaseCopilotContext(raw)

  const doc = useDocPreview<CasePicked>({
    isStale: (ev, cur) => {
      if (ev.kind !== 'case' || ev.ownerId !== caseId) return false
      const affected = ev.type === 'rename' ? ev.from : ev.subpath
      return cur.subpath === affected || cur.subpath.startsWith(`${affected}/`)
    },
  })
  const {
    picked,
    setPicked,
    immersive,
    setImmersive,
    openPreview,
    closePreview,
    onFolderMutated,
    docSideBySide,
  } = doc
  const guardDirty = doc.doc.guard
  const markDirty = doc.doc.markDirty

  /** 点卷宗文件 → 交给文档栏预览（同一 kind='case' 通道） */
  const openCaseFile = useCallback(
    (f: { subpath: string; name: string; size?: number; modified_at?: string }) => {
      openPreview({ ...f, kind: 'case', ownerId: caseId })
    },
    [openPreview, caseId],
  )

  /** 草案成稿：直接落回本页文档栏（走脏标记拦截） */
  const draft = useDraftDialog((f) => {
    guardDirty(() => setPicked({ kind: 'case', ownerId: f.ownerId, subpath: f.subpath, name: f.name }))
  })

  const partyGroups = useMemo(
    () => (raw && dealCase ? linkedPartyGroups(raw, dealCase) : []),
    [raw, dealCase],
  )
  const lawyers = useMemo(() => (raw ? caseLawyers(raw) : []), [raw])
  const deadlines = useMemo(
    () =>
      dealCase
        ? buildDeadlines(contractReminders, [dealCase], reminders, today)
        : [],
    [contractReminders, dealCase, reminders, today],
  )

  const onScheduleChanged = useCallback(() => {
    d.refetch()
    if (contractId != null) {
      refetchContractAndCases(qc, contractId)
      void qc.invalidateQueries({ queryKey: ['workbench', 'case-reminders', contractId] })
    }
  }, [contractId, d, qc])

  // 同路由切案件（/cases/1 → /cases/2）：旧画布状态不带到新案件上；页签由 URL 驱动，
  // 切案走 Link 不带 query 时自然回落概览
  useEffect(() => {
    setLogOpen(false)
    setImmersive(false)
    setPicked(null)
  }, [caseId, setPicked, setImmersive])

  const openAttachment = useCallback(async (mediaUrl: string) => {
    try {
      window.open(await withDownloadTicket(mediaUrl), '_blank', 'noopener')
    } catch {
      toast.error('附件打不开，请重试')
    }
  }, [])

  const showSkeleton = useDelayedLoading(d.isLoading)
  if (!valid) return <Navigate to="/projects" replace />
  if (d.isLoading) {
    return <DetailLoadingSkeleton variant="case" visual={showSkeleton} />
  }
  if (d.error || !raw || !dealCase) {
    return <DetailError error={d.error ?? '案件不存在'} onRetry={() => d.refetch()} />
  }

  // 规范地址收口：有合同的案件一律 `/projects/<contractId>/cases/<caseId>`，孤案
  // 留在 `/cases/<caseId>`。URL 层级与面包屑（项目 / 合同 / 案件）同源；从旧链接、
  // 原生端 `/cases/:id`、或写错项目 id 的嵌套地址进来时自动 replace 到正确地址。
  const canonicalCasePath =
    raw.contract_id != null
      ? `/projects/${raw.contract_id}/cases/${caseId}`
      : `/cases/${caseId}`
  if (location.pathname !== canonicalCasePath) {
    return <Navigate to={`${canonicalCasePath}${location.search}`} replace />
  }

  const siblingCases = siblings
    .filter((s) => s.id !== caseId)
    .map((s) => ({ id: s.id, name: s.name, proc: s.proc, done: s.done }))

  return (
    <main className={DETAIL_PAGE_CLS}>
      <CaseDetailHeader
        c={dealCase}
        rawName={raw.name}
        contractId={contractId}
        contractName={contractName}
        siblings={siblingCases}
        deadlines={deadlines}
        today={today}
        onDraft={() => draft.openFor(caseId)}
        onAskBot={() => openCopilot({ origin: 'case', refId: caseId, title: raw.name })}
        onOpenActions={contractId != null ? () => setCaseActionsOpen(true) : undefined}
        onLinkPrevious={() => setLinkOpen(true)}
      />

      <CaseDetailTabBar tab={tab} onTab={setTab} onToggleLog={() => setLogOpen((v) => !v)} />

      <DealDocLayout
        picked={picked}
        docSideBySide={docSideBySide}
        kind="case"
        ownerId={caseId}
        widthStorageKey="fachuan:case-detail:preview-width"
        immersive={immersive}
        onToggleImmersive={() => setImmersive((v) => !v)}
        onClose={closePreview}
        onSaved={() => {
          d.refetch()
          void qc.invalidateQueries({ queryKey: workbenchKeys.folderEntries('case', caseId) })
        }}
        onDirtyChange={markDirty}
        rail={
          <div className="space-y-[18px]">
            {tab === 'overview' ? (
              <CaseOverviewRail
                raw={raw}
                contract={d.contract ?? null}
                caseId={caseId}
                lawyers={lawyers}
                partyGroups={partyGroups}
                deadlines={deadlines}
                reminders={reminders}
                today={today}
                onAddDue={contractId != null ? () => setDeadlineOpen(true) : undefined}
                onChanged={onScheduleChanged}
              />
            ) : (
              <CaseDetailRail
                raw={raw}
                lawyers={lawyers}
                partyGroups={partyGroups}
                deadlines={deadlines}
                reminders={reminders}
                today={today}
                onAddDue={contractId != null ? () => setDeadlineOpen(true) : undefined}
              />
            )}
            {siblingCases.length > 0 && <SiblingCasesCard cases={siblingCases} projectId={contractId} />}
          </div>
        }
      >
        <CaseDetailTabs
          tab={tab}
          caseId={caseId}
          raw={raw}
          onChanged={onScheduleChanged}
          logOpen={logOpen}
          onLogClose={() => setLogOpen(false)}
          onOpenAttachment={openAttachment}
          onOpenFile={openCaseFile}
          selectedSubpath={picked?.subpath ?? null}
          onFolderMutated={onFolderMutated}
        />
      </DealDocLayout>

      {contractId != null && (
        <AddDeadlineDialog
          open={deadlineOpen}
          contractId={contractId}
          cases={[{ id: caseId, proc: dealCase.proc }]}
          defaultCaseId={caseId}
          onClose={() => setDeadlineOpen(false)}
          onSaved={onScheduleChanged}
        />
      )}

      {contractId != null && (
        <CaseActionsSheet
          open={caseActionsOpen}
          onClose={() => setCaseActionsOpen(false)}
          caseId={caseId}
          caseLabel={dealCase.proc}
          contractId={contractId ?? 0}
          contractName={contractName}
          litigation={deal?.lit ?? false}
          invoicedAmount={deal?.totalInvoiced}
          oaCaseNumber={deal?.no}
          oaUrl={deal?.oaUrl}
          oaGuid={deal?.oaGuid}
          archived={deal?.status === 'archived'}
          onChanged={onScheduleChanged}
        />
      )}

      <LinkPreviousCaseDialog
        open={linkOpen}
        current={dealCase}
        cases={[dealCase, ...siblings.filter((s) => s.id !== caseId)]}
        onClose={() => setLinkOpen(false)}
        onSaved={onScheduleChanged}
      />

      <DraftDialog
        open={draft.caseId != null}
        onOpenChange={(v) => {
          if (!v) draft.close()
        }}
        caseId={draft.caseId}
        onCreated={draft.onCreated}
      />
    </main>
  )
}

function SiblingCasesCard({
  cases,
  projectId,
}: {
  cases: Array<{ id: number; name: string; proc: string; done: boolean }>
  projectId: number | null
}) {
  return (
    <div className="rounded-panel border border-border bg-card">
      <div className="border-b border-border-light px-[18px] pt-3.5 pb-2 max-[680px]:px-3.5">
        <h4 className="text-meta font-[650] tracking-[0.07em] text-muted-foreground">
          同项目其他案件 · {cases.length}
        </h4>
      </div>
      <div className="px-[18px] pb-2.5 max-[680px]:px-3.5">
        {cases.map((s) => (
          <a
            key={s.id}
            href={caseDetail(s.id, projectId)}
            className="flex items-center gap-2 border-b border-border-light py-2 text-small last:border-b-0 hover:text-foreground"
          >
            <span
              className={
                'size-[6px] flex-none rounded-full ' + (s.done ? 'bg-muted-foreground/50' : 'bg-status-blue')
              }
            />
            <span className="flex-none font-[600] text-secondary-foreground">{s.proc}</span>
            <span className="min-w-0 flex-1 truncate text-muted-foreground">{s.name}</span>
          </a>
        ))}
      </div>
    </div>
  )
}
