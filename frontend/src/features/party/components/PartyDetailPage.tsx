/**
 * 当事人 360：左档案卡（读 / 改）+ 右关联面（项目 / 子项目 / 证件 / 线索 / 历史）。
 *
 * 页面本身不做抽屉：URL `/parties/:id` 就是「这个人的全景」，可以从 ⌘K、业务页
 * 的 PartyLink、聊天里直接外链。把同一份内容再塞进右侧抽屉，会出现「页面里再开
 * 一层页面」的迷路感，且左卡与右栏在抽屉的 520px 里根本并排不下。
 *
 * 数据在 `hooks/use-party-detail`，利冲预查在 `use-party-conflict`；本文件只负责
 * 布局、动作编排与两种破坏性操作（删除 / 归档）的二次确认。
 */

import { useCallback, useState, type ReactNode } from 'react'
import { useMutation } from '@tanstack/react-query'
import { Link, Navigate, useNavigate } from 'react-router'
import { Loader2, ScanLine } from 'lucide-react'
import { toast } from 'sonner'

import { partyList } from '@/app/paths'
import { EmptyBlock, ErrorBlock, LoadingBlock } from '@/components/shared/AsyncState'
import { ConfirmDialog } from '@/components/shared/ConfirmDialog'
import { OaLoginDialog } from '@/components/shared/OaLoginDialog'
import { DetailDrawer } from '@/components/shared/DetailDrawer'
import { StatusBadge } from '@/components/shared/StatusBadge'
import { SMALL_OUTLINE_BTN } from '@/components/shared/button-styles'
import { errMessage } from '@/lib/errors'
import { cn } from '@/lib/utils'

import { archiveParty, unarchiveParty } from '../api'
import { BLOCKER_LABEL, SIDE_LABEL } from '../domain'
import { usePartyDetail } from '../hooks/use-party-detail'
import type { PartyRelations, PartyWriteInput } from '../types'
import { PartyArchiveCard } from './PartyArchiveCard'
import { PartyRelationsTabs } from './PartyRelationsTabs'
import { CONFLICT_VERDICT, usePartyConflict, type PartyConflictResult } from './use-party-conflict'

export function PartyDetailPage() {
  const { id, valid, party, relations, isLoading, error, refetch, update, remove } = usePartyDetail()
  const [editing, setEditing] = useState(false)
  const [conflictOpen, setConflictOpen] = useState(false)
  const [oaLoginOpen, setOaLoginOpen] = useState(false)
  const [deleteOpen, setDeleteOpen] = useState(false)
  const { loading: conflictLoading, result: conflictResult, check: checkConflict } = usePartyConflict()
  const navigate = useNavigate()

  const archive = useMutation({
    mutationFn: () => (party?.archived_at ? unarchiveParty(id) : archiveParty(id)),
    onSuccess: async () => {
      toast.success(party?.archived_at ? '已恢复' : '已停用')
      await refetch()
    },
    onError: (e) => toast.error(errMessage(e, '停用操作失败')),
  })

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
      void navigate(partyList(), { replace: true })
    } catch (e) {
      toast.error(errMessage(e, '删除失败'))
    }
  }, [remove, navigate])

  if (!valid) return <Navigate to={partyList()} replace />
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
        <Link to={partyList()} className="transition-colors hover:text-foreground">← 当事人库</Link>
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
              {party.archived_at ? <StatusBadge tone="neutral">已停用</StatusBadge> : null}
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
            <HeaderAction onClick={() => archive.mutate()} disabled={archive.isPending}
              title={
                party.archived_at
                  ? '恢复：重新出现在当事人库的默认列表与检索里'
                  : '停用：不再出现在默认列表与检索里，已挂的项目、子项目不受影响（删不掉又不再往来时用它）'
              }>
              {archive.isPending ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : null}
              {party.archived_at ? '恢复' : '停用'}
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
          : conflictResult ? (
            <ConflictResultView result={conflictResult} onLoginOa={() => setOaLoginOpen(true)} />
          )
            : <EmptyBlock>还没有利冲检查结果</EmptyBlock>}
      </DetailDrawer>

      {/* 登录成功就自动重查刚失败的那次：不让律师「登完还得自己找回来再点一次」 */}
      <OaLoginDialog
        open={oaLoginOpen}
        onClose={() => setOaLoginOpen(false)}
        onSuccess={() => {
          setOaLoginOpen(false)
          runConflict()
        }}
      />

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

function ConflictResultView({ result, onLoginOa }: { result: PartyConflictResult; onLoginOa: () => void }) {
  const view = CONFLICT_VERDICT[result.verdict]
  const countText = result.total > 0 ? `命中 ${result.total} 条`
    : result.verdict === 'unknown' ? '本次没有结论' : '没有命中记录'
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <StatusBadge tone={view.tone}>{view.label}</StatusBadge>
        <span className="text-[12px] text-muted-foreground">{countText}</span>
      </div>

      <p className="text-[13px] leading-[1.8] text-secondary-foreground">{result.advice || view.advice}</p>

      {result.verdict === 'unknown' ? (
        <p className="rounded-[8px] border border-dashed border-border bg-secondary/50 px-3 py-2 text-[12.5px] leading-relaxed font-[550] text-foreground">
          无法判定 ≠ 无冲突：没查成时不能把这次结果当成「没有冲突」。
        </p>
      ) : null}

      {result.degraded_reason ? (
        <div className="rounded-[8px] border border-status-yellow/40 bg-status-yellow-bg px-3 py-2 text-[12px] leading-relaxed text-secondary-foreground">
          <p>{result.degraded_reason}</p>
          {result.needs_oa_login ? (
            <button
              type="button"
              onClick={onLoginOa}
              className="mt-2 inline-flex h-7 items-center gap-1.5 rounded-[7px] bg-foreground px-3 text-[12px] font-semibold text-background transition-opacity hover:opacity-85"
            >
              <ScanLine className="size-3.5" aria-hidden />
              扫码登录 OA
            </button>
          ) : null}
        </div>
      ) : null}

      {result.hits.length > 0 ? (
        <ul className="max-h-[320px] divide-y divide-border-light overflow-y-auto rounded-[8px] border border-border">
          {result.hits.map((hit, index) => (
            <li key={`${hit.project_no}-${index}`} className="px-3 py-2">
              <div className="flex flex-wrap items-baseline gap-x-2">
                <span className="text-[12.5px] font-[550] text-foreground">{hit.project_name || '（项目名为空）'}</span>
                {hit.project_no ? <span className="text-[10.5px] text-muted-foreground tabular-nums">{hit.project_no}</span> : null}
              </div>
              <div className="mt-0.5 flex flex-wrap gap-x-2 text-[11px] text-muted-foreground">
                <span>{hit.role || '归属未知'}</span>
                <span>{hit.status || '状态未知'}{hit.status_open ? ' · 在办' : ''}</span>
                {hit.manager_name ? <span>负责人 {hit.manager_name}</span> : null}
                {hit.relation ? <span>法律地位 {hit.relation}</span> : null}
              </div>
            </li>
          ))}
        </ul>
      ) : null}

      <p className="text-[11px] leading-relaxed text-muted-foreground">
        预查结果只作参考；正式结论以 OA 立项申请里的利冲审批为准。
      </p>
    </div>
  )
}
