/**
 * 当事人 360：左档案卡（读 / 改）+ 右关联面（项目 / 子项目 / 证件 / 线索 / 历史）。
 *
 * ═══ 与「速览抽屉」的分工（2026-12 调整）═══
 * 页面仍是唯一的「全景」：URL `/clients/:id` 可以从 ⌘K、业务页的 PartyLink、聊天里
 * 直接外链，改档 / 利冲 / 删除 / 五类关联都在这里。
 * 列表页另有一个**右侧速览抽屉**（`PartyPreviewSheet`）：它复用本页的档案卡与关联四栏，
 * 但**上下堆叠**而不是并排、且只做「看一眼 + 就地改档」，不放利冲与删除（那两项要
 * 二次确认与阻塞项清单，不该出现在随手点开的一层浮层里）。
 * 所以「页面里再开一层页面」的担心不成立：抽屉是列表的**原地预览**，不是第二份 360。
 *
 * 数据在 `hooks/use-party-detail`，利冲预查在 `use-party-conflict`；本文件只负责
 * 布局、动作编排与两种破坏性操作（删除 / 归档）的二次确认。
 */

import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { Link, Navigate, useLocation, useNavigate, useParams } from 'react-router'
import { Loader2 } from 'lucide-react'
import { toast } from 'sonner'

import { clientDetail, clientList, ROUTES } from '@/app/paths'
import { useUiPageState, useUiPendingAction } from '@/features/copilot/ui-tools/contract'
import { EmptyBlock, ErrorBlock, LoadingBlock } from '@/components/shared/AsyncState'
import { ConfirmDialog } from '@/components/shared/ConfirmDialog'
import { DetailDrawer } from '@/components/shared/DetailDrawer'
import { StatusBadge } from '@/components/shared/StatusBadge'
import { SMALL_OUTLINE_BTN } from '@/components/shared/button-styles'
import { errMessage } from '@/lib/errors'
import { cn } from '@/lib/utils'

import { BLOCKER_LABEL, SIDE_LABEL } from '../domain'
import { usePartyDetail } from '../hooks/use-party-detail'
import type { PartyRelations, PartyWriteInput } from '../types'
import { PartyArchiveCard } from './PartyArchiveCard'
import { PartyOaLoginPanel } from './PartyOaLoginPanel'
import { PartyUploadLinkDialog } from './party-share/PartyUploadLinkDialog'
import { PARTY_UI_ACTION_EVENT, partyActionFromRequest, type PartyUiActionDetail } from '../ui-actions'
import { PartyRelationsTabs } from './PartyRelationsTabs'
import { CONFLICT_VERDICT, usePartyConflict, type PartyConflictResult } from './use-party-conflict'

export function PartyDetailPage() {
  // `/clients/:id` 换人时路由不重挂：以 URL id 为 key 重挂内部视图，
  // 把编辑态 / 抽屉开关 / 利冲结果（含 usePartyConflict 的本地 state）一并归零，
  // 否则上一当事人的 conflictResult 会挂在新当事人标题下。
  const { id } = useParams<{ id: string }>()
  return <PartyDetailView key={id} />
}

function PartyDetailView() {
  const { valid, party, relations, isLoading, error, refetch, update, remove } = usePartyDetail()
  const [editing, setEditing] = useState(false)
  const [conflictOpen, setConflictOpen] = useState(false)
  /** 给这位当事人发「补料上传链接」（后端 upload-link 只认 client_name，见 api.ts 注释） */
  const [shareOpen, setShareOpen] = useState(false)
  const [deleteOpen, setDeleteOpen] = useState(false)
  const { loading: conflictLoading, result: conflictResult, check: checkConflict } = usePartyConflict()
  const navigate = useNavigate()
  const location = useLocation()

  const saveParty = useCallback(async (patch: Partial<PartyWriteInput>) => {
    try {
      await update.mutateAsync(patch)
      setEditing(false)
      toast.success('档案已保存')
    } catch (e) {
      toast.error(errMessage(e, '保存失败'))
      throw e
    }
  }, [update])

  const runConflict = useCallback(() => {
    if (!party) return
    setConflictOpen(true)
    void checkConflict({ name: party.name, side: party.is_our_client ? 'PRINCIPAL' : 'OPPOSING' })
  }, [party, checkConflict])

  const handleDelete = useCallback(async () => {
    try {
      await remove.mutateAsync()
      toast.success('当事人已删除')
      void navigate(clientList(), { replace: true })
    } catch (e) {
      toast.error(errMessage(e, '删除失败'))
    }
  }, [remove, navigate])

  /**
   * BOT 页面动作：本页只认「打开发链接」。动作共用 `/clients` 前缀，列表页那两条也会
   * 落到这里——忽略即可。id 指的不是当前这位时先跳过去，再让新页面自己处理。
   */
  const handlePartyAction = useCallback(
    (detail: PartyUiActionDetail | undefined) => {
      if (!detail || detail.action !== 'open-share-link') return
      const target = typeof detail.id === 'number' ? detail.id : null
      if (target != null && party && target !== party.id) {
        void navigate(clientDetail(target))
        return
      }
      setShareOpen(true)
    },
    [navigate, party],
  )

  useEffect(() => {
    const onEvent = (e: Event) =>
      handlePartyAction((e as CustomEvent<PartyUiActionDetail | undefined>).detail)
    window.addEventListener(PARTY_UI_ACTION_EVENT, onEvent)
    return () => window.removeEventListener(PARTY_UI_ACTION_EVENT, onEvent)
  }, [handlePartyAction])

  useUiPendingAction(ROUTES.clients, (request) => {
    const detail = partyActionFromRequest(request)
    if (detail) handlePartyAction(detail)
  })

  // 让 copilot 读到「在谁的全景上」：只放判断下一步要用的字段
  useUiPageState('party-detail', {
    page: 'party-detail',
    route: location.pathname + location.search,
    partyId: party?.id ?? null,
    name: party?.name ?? null,
    side: party ? (party.is_our_client ? 'ours' : 'theirs') : null,
    clientType: party?.client_type ?? null,
    docsCount: party?.identity_docs.length ?? 0,
    contractCount: relations?.contracts.length ?? 0,
    caseCount: relations?.cases.length ?? 0,
    clueCount: relations?.property_clues.length ?? 0,
    deletable: relations?.deletable ?? null,
    editing,
    shareOpen,
  })

  if (!valid) return <Navigate to={clientList()} replace />
  if (isLoading) return <LoadingBlock text="正在加载当事人…" className="min-h-[calc(var(--app-vh)*100-100px)]" />
  if (error || !party || !relations) {
    return (
      <div className="mx-auto max-w-[720px] px-6 py-10">
        <ErrorBlock error={error ?? '当事人不存在'} onRetry={() => void refetch()} retryText="重试" className="text-body" />
      </div>
    )
  }

  return (
    <main className="app-page-enter @container mx-auto max-w-[1280px] px-[30px] pt-[26px] pb-20 min-[1400px]:max-w-[1400px] min-[1900px]:max-w-[1760px] max-[680px]:px-3 max-[680px]:pt-4">
      <nav className="mb-3.5 text-small text-muted-foreground">
        <Link to={clientList()} className="inline-flex items-center transition-colors hover:text-foreground pointer-coarse:min-h-11 pointer-coarse:px-2">← 当事人库</Link>
      </nav>

      <header className="mb-4">
        <div className="flex flex-wrap items-start gap-[18px]">
          <div className="min-w-0 flex-1 max-[680px]:basis-full">
            <h1 className="text-display leading-[1.4] font-[760] tracking-[-0.022em] break-all max-[680px]:text-title">
              {party.name}
            </h1>
            <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-body text-muted-foreground">
              <StatusBadge tone="neutral">{SIDE_LABEL[party.is_our_client ? 'ours' : 'theirs']}</StatusBadge>
              <StatusBadge tone="neutral">{party.client_type_label}</StatusBadge>
              <span className="tabular-nums">#{party.id}</span>
            </div>
          </div>

          <div className="ml-auto flex flex-wrap items-center gap-2 pt-1.5 max-[680px]:ml-0 max-[680px]:w-full max-[680px]:basis-full max-[680px]:pt-0">
            {update.isPending ? (
              <span role="status" className="inline-flex items-center gap-1.5 text-small text-muted-foreground">
                <Loader2 className="size-3.5 animate-spin" aria-hidden /> 保存中…
              </span>
            ) : null}
            <HeaderAction onClick={() => setEditing(true)} disabled={editing || update.isPending}
              title={editing ? '正在编辑档案' : '改名称 / 主体类型 / 证件 / 联系方式 / 阵营'}>
              编辑
            </HeaderAction>
            <HeaderAction
              onClick={() => setShareOpen(true)}
              title="给这位当事人发一条上传链接：他打开就能补交材料，不用登录"
            >
              发上传链接
            </HeaderAction>
            <HeaderAction onClick={runConflict} disabled={conflictLoading}
              title="到 OA 查历史项目里的利冲记录（只作参考，不阻断改档）">
              {conflictLoading ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : null}
              利冲检查
            </HeaderAction>
            <HeaderAction onClick={() => setDeleteOpen(true)} disabled={!relations.deletable || remove.isPending}
              title={blockersTitle(relations)}>
              删除
            </HeaderAction>
          </div>
        </div>
      </header>

      <div className="grid grid-cols-1 items-start gap-[18px] min-[1000px]:grid-cols-[minmax(320px,360px)_minmax(0,1fr)]">
        <PartyArchiveCard party={party} editing={editing} saving={update.isPending}
          onEditingChange={setEditing} onSave={saveParty} />
        <PartyRelationsTabs
          partyId={party.id}
          party={party}
          relations={relations}
          identityDocs={party.identity_docs}
          onRefresh={() => void refetch()}
        />
      </div>

      <PartyUploadLinkDialog
        open={shareOpen}
        onOpenChange={setShareOpen}
        party={{ id: party.id, name: party.name }}
        contracts={relations.contracts.map((c) => ({ id: c.id, name: c.name }))}
      />

      <DetailDrawer open={conflictOpen} onClose={() => setConflictOpen(false)}
        title={`利冲检查 · ${party.name}`}
        subtitle="预查仅供参考，正式结论以 OA 利冲审批为准"
        width={560}
        footer={
          <HeaderAction onClick={runConflict} disabled={conflictLoading}>
            {conflictLoading ? '查询中…' : '重新检查'}
          </HeaderAction>
        }>
        {conflictLoading ? <LoadingBlock text="正在查 OA 历史项目…" />
          : conflictResult ? <ConflictResultView result={conflictResult} onLoggedIn={runConflict} />
            : <EmptyBlock>还没有利冲检查结果</EmptyBlock>}
      </DetailDrawer>

      <ConfirmDialog open={deleteOpen} onOpenChange={setDeleteOpen} title="删除当事人"
        description={`删除「${party.name}」后不可恢复，证件档案也会一并清理。`}
        confirmText="删除" tone="destructive" pending={remove.isPending}
        onConfirm={() => void handleDelete()} />
    </main>
  )
}

function HeaderAction({ onClick, disabled, title, children }: {
  onClick?: () => void
  disabled?: boolean
  title?: string
  children: ReactNode
}) {
  return (
    <button type="button" onClick={onClick} disabled={disabled} title={title}
      className={cn(SMALL_OUTLINE_BTN, 'disabled:cursor-not-allowed disabled:opacity-45')}>
      {children}
    </button>
  )
}

/** 删除按钮的 title：不可删时把 blockers 逐条列出来，而不是只说「有业务关联」 */
function blockersTitle(relations: PartyRelations): string {
  if (relations.deletable) return '删除当事人（不可撤销，需二次确认）'
  // 用统一词表（项目/子项目），不直出后端的「合同/案件」——两套词会让人以为是两件事
  const detail = relations.blockers.map((b) => `${BLOCKER_LABEL[b.kind] ?? b.label} ${b.count}`).join('、')
  return detail ? `不可删除：仍有 ${detail}，请先解除关联` : '不可删除：仍有业务关联未清理'
}

function ConflictResultView({
  result,
  onLoggedIn,
}: {
  result: PartyConflictResult
  onLoggedIn: () => void
}) {
  const view = CONFLICT_VERDICT[result.verdict]
  const countText =
    result.total > 0
      ? `命中 ${result.total} 条`
      : result.verdict === 'unknown'
        ? '本次没有结论'
        : '没有命中记录'

  return (
    <div className="flex flex-col gap-3.5">
      {/* 结论：徽标 + 一句话处置建议。整块浅底，与下面的「登录 / 命中」分开 */}
      <section className="rounded-card border border-border bg-secondary/30 px-3.5 py-3">
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge tone={view.tone}>{view.label}</StatusBadge>
          <span className="text-small text-muted-foreground">{countText}</span>
        </div>
        <p className="mt-2 text-body leading-[1.8] text-secondary-foreground">
          {result.advice || view.advice}
        </p>
      </section>

      {/* 登录态失效：二维码就地渲染在这个抽屉里，不另开一层弹窗 */}
      {result.needs_oa_login ? <PartyOaLoginPanel onSuccess={onLoggedIn} /> : null}

      {result.degraded_reason && !result.needs_oa_login ? (
        <p className="rounded-card border border-status-yellow/40 bg-status-yellow-bg px-3 py-2 text-small leading-relaxed text-secondary-foreground">
          {result.degraded_reason}
        </p>
      ) : null}

      {result.hits.length > 0 ? (
        <section>
          <div className="mb-1.5 flex items-baseline gap-2 text-meta text-muted-foreground">
            <span>OA 命中记录</span>
            <span aria-hidden>·</span>
            <span className="tabular-nums">{result.hits.length} 条</span>
          </div>
          <ul className="divide-y divide-border-light overflow-hidden rounded-card border border-border">
            {result.hits.map((hit, index) => (
              <li key={`${hit.project_no}-${index}`} className="px-3.5 py-2.5">
                <div className="flex flex-wrap items-baseline gap-x-2">
                  <span className="text-small font-[550] text-foreground">
                    {hit.project_name || '（项目名为空）'}
                  </span>
                  {hit.project_no ? (
                    <span className="text-micro text-muted-foreground tabular-nums">
                      {hit.project_no}
                    </span>
                  ) : null}
                  {hit.status ? (
                    <StatusBadge tone={hit.status_open ? 'red' : 'neutral'}>
                      {hit.status}
                    </StatusBadge>
                  ) : null}
                </div>
                <div className="mt-1 flex flex-wrap gap-x-2.5 text-meta text-muted-foreground">
                  {hit.role ? <span>{hit.role}</span> : null}
                  {hit.manager_name ? (
                    <span>
                      负责人 {hit.manager_name}
                      {hit.manager_is_me ? '（你负责）' : hit.manager_is_teammate ? '（同团队）' : ''}
                    </span>
                  ) : null}
                  {hit.relation ? <span>法律地位 {hit.relation}</span> : null}
                  {hit.customer_name ? <span>客户 {hit.customer_name}</span> : null}
                </div>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  )
}
