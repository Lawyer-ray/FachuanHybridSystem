/**
 * 当事人 360：左档案卡（读 / 改）+ 右关联面（项目 / 子项目 / 证件 / 线索 / 历史）。
 *
 * 页面本身不做抽屉：URL `/clients/:id` 就是「这个人的全景」，可以从 ⌘K、业务页
 * 的 PartyLink、聊天里直接外链。把同一份内容再塞进右侧抽屉，会出现「页面里再开
 * 一层页面」的迷路感，且左卡与右栏在抽屉的 520px 里根本并排不下。
 *
 * 数据在 `hooks/use-party-detail`，利冲预查在 `use-party-conflict`；本文件只负责
 * 布局、动作编排与两种破坏性操作（删除 / 归档）的二次确认。
 */

import { useCallback, useState, type ReactNode } from 'react'
import { Link, Navigate, useNavigate } from 'react-router'
import { Loader2 } from 'lucide-react'
import { toast } from 'sonner'

import { clientList } from '@/app/paths'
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
import { PartyRelationsTabs } from './PartyRelationsTabs'
import { CONFLICT_VERDICT, usePartyConflict, type PartyConflictResult } from './use-party-conflict'

export function PartyDetailPage() {
  const { valid, party, relations, isLoading, error, refetch, update, remove } = usePartyDetail()
  const [editing, setEditing] = useState(false)
  const [conflictOpen, setConflictOpen] = useState(false)
  const [deleteOpen, setDeleteOpen] = useState(false)
  const { loading: conflictLoading, result: conflictResult, check: checkConflict } = usePartyConflict()
  const navigate = useNavigate()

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

  if (!valid) return <Navigate to={clientList()} replace />
  if (isLoading) return <LoadingBlock text="正在加载当事人…" className="min-h-[calc(100vh-100px)]" />
  if (error || !party || !relations) {
    return (
      <div className="mx-auto max-w-[720px] px-6 py-10">
        <ErrorBlock error={error ?? '当事人不存在'} onRetry={() => void refetch()} retryText="重试" className="text-sm" />
      </div>
    )
  }

  return (
    <main className="app-page-enter @container mx-auto max-w-[1280px] px-[30px] pt-[26px] pb-20 min-[1400px]:max-w-[1400px] min-[1900px]:max-w-[1760px] max-[680px]:px-3 max-[680px]:pt-4">
      <nav className="mb-3.5 text-[12.5px] text-muted-foreground">
        <Link to={clientList()} className="transition-colors hover:text-foreground">← 当事人库</Link>
      </nav>

      <header className="mb-4">
        <div className="flex flex-wrap items-start gap-[18px]">
          <div className="min-w-0 flex-1 max-[680px]:basis-full">
            <h1 className="text-[23px] leading-[1.4] font-[760] tracking-[-0.022em] break-all max-[680px]:text-[19px]">
              {party.name}
            </h1>
            <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] text-muted-foreground">
              <StatusBadge tone="neutral">{SIDE_LABEL[party.is_our_client ? 'ours' : 'theirs']}</StatusBadge>
              <StatusBadge tone="neutral">{party.client_type_label}</StatusBadge>
              <span className="tabular-nums">#{party.id}</span>
            </div>
          </div>

          <div className="ml-auto flex flex-wrap items-center gap-2 pt-1.5 max-[680px]:ml-0 max-[680px]:w-full max-[680px]:basis-full max-[680px]:pt-0">
            {update.isPending ? (
              <span role="status" className="inline-flex items-center gap-1.5 text-[12px] text-muted-foreground">
                <Loader2 className="size-3.5 animate-spin" aria-hidden /> 保存中…
              </span>
            ) : null}
            <HeaderAction onClick={() => setEditing(true)} disabled={editing || update.isPending}
              title={editing ? '正在编辑档案' : '改名称 / 主体类型 / 证件 / 联系方式 / 阵营'}>
              编辑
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
        <PartyRelationsTabs partyId={party.id} relations={relations} identityDocs={party.identity_docs} />
      </div>

      <DetailDrawer open={conflictOpen} onClose={() => setConflictOpen(false)}
        title={`利冲检查 · ${party.name}`}
        subtitle="结论相对「本所站哪一边」；预查只作参考，正式结论以 OA 立项申请的利冲审批为准"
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
      <section className="rounded-[10px] border border-border bg-secondary/30 px-3.5 py-3">
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge tone={view.tone}>{view.label}</StatusBadge>
          <span className="text-[12px] text-muted-foreground">{countText}</span>
        </div>
        <p className="mt-2 text-[13px] leading-[1.8] text-secondary-foreground">
          {result.advice || view.advice}
        </p>
        {result.verdict === 'unknown' ? (
          <p className="mt-2 rounded-[8px] border border-dashed border-border bg-card px-3 py-2 text-[12px] leading-relaxed font-[550] text-foreground">
            无法判定 ≠ 无冲突：没查成时不能把这次结果当成「没有冲突」。
          </p>
        ) : null}
      </section>

      {/* 登录态失效：二维码就地渲染在这个抽屉里，不另开一层弹窗 */}
      {result.needs_oa_login ? <PartyOaLoginPanel onSuccess={onLoggedIn} /> : null}

      {result.degraded_reason && !result.needs_oa_login ? (
        <p className="rounded-[8px] border border-status-yellow/40 bg-status-yellow-bg px-3 py-2 text-[12px] leading-relaxed text-secondary-foreground">
          {result.degraded_reason}
        </p>
      ) : null}

      {result.hits.length > 0 ? (
        <section>
          <div className="mb-1.5 flex items-baseline gap-2 text-[11.5px] text-muted-foreground">
            <span>OA 命中记录</span>
            <span aria-hidden>·</span>
            <span className="tabular-nums">{result.hits.length} 条</span>
          </div>
          <ul className="divide-y divide-border-light overflow-hidden rounded-[10px] border border-border">
            {result.hits.map((hit, index) => (
              <li key={`${hit.project_no}-${index}`} className="px-3.5 py-2.5">
                <div className="flex flex-wrap items-baseline gap-x-2">
                  <span className="text-[12.5px] font-[550] text-foreground">
                    {hit.project_name || '（项目名为空）'}
                  </span>
                  {hit.project_no ? (
                    <span className="text-[10.5px] text-muted-foreground tabular-nums">
                      {hit.project_no}
                    </span>
                  ) : null}
                  {hit.status ? (
                    <StatusBadge tone={hit.status_open ? 'red' : 'neutral'}>
                      {hit.status}
                    </StatusBadge>
                  ) : null}
                </div>
                <div className="mt-1 flex flex-wrap gap-x-2.5 text-[11px] text-muted-foreground">
                  {hit.role ? <span>{hit.role}</span> : null}
                  {hit.manager_name ? <span>负责人 {hit.manager_name}</span> : null}
                  {hit.relation ? <span>法律地位 {hit.relation}</span> : null}
                  {hit.customer_name ? <span>客户 {hit.customer_name}</span> : null}
                </div>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      <p className="text-[11px] leading-relaxed text-muted-foreground">
        预查结果只作参考；正式结论以 OA 立项申请里的利冲审批为准。
      </p>
    </div>
  )
}
