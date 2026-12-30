import { useEffect, useRef, useState } from 'react'
import { Loader2, Search } from 'lucide-react'

import { useTypeaheadSearch } from '@/hooks/use-typeahead-search'
import { cn } from '@/lib/utils'
import { searchCases, searchContracts } from '../../api'
import type { CaseRow } from '../../types'
import { useConfirmReturnedFiling } from '../hooks/use-inbox'
import type { ReturnedFiling, ReturnedFilingCandidate } from '../types'

/** 存入目标：案件或项目（合同）。候选清单与检索结果共用这一个选中态 */
interface PickedTarget {
  kind: 'case' | 'contract'
  id: number
  name: string
}

/** 一次检索的案件与项目结果（同一关键词并发取回，分组展示） */
interface SearchResults {
  cases: CaseRow[]
  contracts: { id: number; name: string; filing_number?: string | null }[]
}

/**
 * 一条台账候选 → 可点的存入目标；点不动时返回 null。
 *
 * `target_kind` 缺省按 `case` 走（老台账的候选只有 `case_id`）；写成 `contract`
 * 却没带 `contract_id` 的候选不给点——点下去只会提交一个空 id。
 */
function targetOf(candidate: ReturnedFilingCandidate): PickedTarget | null {
  if (candidate.target_kind !== 'contract') {
    return { kind: 'case', id: candidate.case_id, name: candidate.name }
  }
  if (candidate.contract_id == null) return null
  return { kind: 'contract', id: candidate.contract_id, name: candidate.name }
}

/** 案件 / 项目结果行按钮（选中态与长文本截断共用一个写法） */
function ResultButton({
  target,
  active,
  subtitle,
  onPick,
}: {
  target: PickedTarget
  active: boolean
  subtitle: string
  onPick: (target: PickedTarget) => void
}) {
  return (
    <button
      type="button"
      onClick={() => onPick(target)}
      className={cn(
        'w-full min-w-0 rounded-ctl border px-2.5 py-1.5 text-left transition-colors',
        active ? 'border-status-blue bg-status-blue-bg' : 'border-border hover:bg-secondary/60',
      )}
    >
      <span className="block truncate text-small text-foreground" title={target.name}>
        {target.name}
      </span>
      {subtitle && <span className="block truncate text-micro text-muted-foreground">{subtitle}</span>}
    </button>
  )
}

/**
 * 「选择案件或项目并存入卷宗」内联面板（收件箱右侧详情栏内展开，不再是居中弹窗）。
 *
 * 文件名沿用历史 `ConfirmCaseDialog`（原实现是 Radix Dialog），现在是嵌在
 * MessageActions 里的普通 `<section role="region">`：没有遮罩、不 portal、不抢
 * 全局焦点陷阱；键盘 Tab 在面板内自然流转，Esc 收起，Enter 可点选当前聚焦的结果。
 *
 * **先给候选、再给检索**：台账的 `candidates` 就是后台已经猜到的那几项（每项带 `reason`），
 * 律师第一眼该看见「系统猜的是什么」，而不是面对一个空检索框从头搜一遍。
 * 检索框保留为手动兜底：同一关键词并发查案件与项目（`searchCases` + `searchContracts`），
 * 结果按「案件」「项目」分组展示。
 *
 * **为什么就地检索而不是跳去办案页选案**：认不出案件时，这封回传件还只是收件箱里的一行；
 * 跳走会把「我是在给哪封邮件选案子」的上下文丢掉，回来还要再找一遍那条消息。
 *
 * 状态不在这里重置：调用方按条件挂载（见 MessageActions 的 confirmTarget），
 * 每次展开都是新实例。
 */
export function ConfirmCasePanel({
  id,
  filing,
  onClose,
}: {
  id?: string
  filing: ReturnedFiling
  onClose: () => void
}) {
  const [picked, setPicked] = useState<PickedTarget | null>(null)
  const inputRef = useRef<HTMLInputElement>(null)
  const restoreFocusRef = useRef<HTMLElement | null>(null)
  const confirm = useConfirmReturnedFiling()
  const search = useTypeaheadSearch<SearchResults>({
    queryKey: (keyword) => ['inbox-confirm-case-search', keyword],
    queryFn: async ({ keyword, signal }) => {
      const [cases, contracts] = await Promise.all([
        searchCases(keyword, signal),
        searchContracts(keyword, signal),
      ])
      return { cases, contracts }
    },
  })

  // 展开即把焦点放进检索框：键盘用户直接输入，Tab 顺序也从这里开始；
  // 收起时把焦点还给触发按钮，键盘用户不会「回到 body 从头 Tab」。
  useEffect(() => {
    restoreFocusRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null
    inputRef.current?.focus()
    return () => restoreFocusRef.current?.focus()
  }, [])

  // 清空输入后 keepPreviousData 还会留一屏旧候选：与 AssignModal 同口径，空词即当没搜
  const hasKeyword = search.keyword.trim() !== ''
  const cases = hasKeyword ? (search.data?.cases ?? []) : []
  const contracts = hasKeyword ? (search.data?.contracts ?? []) : []
  const searching = search.isSearching

  // 只有一个结果时允许在检索框直接按 Enter 选中，不必 Tab 到结果按钮
  const soleTarget: PickedTarget | null =
    cases.length + contracts.length !== 1
      ? null
      : cases.length === 1
        ? { kind: 'case', id: cases[0]!.id, name: cases[0]!.name }
        : { kind: 'contract', id: contracts[0]!.id, name: contracts[0]!.name }

  const submit = () => {
    if (!picked) return
    // 成功 toast 与台账失效都在 hook 里；这里只负责收起面板。
    // 案件与项目走同一个确认端点，只是入参不同（后端 `case_id` / `contract_id` 二选一）
    confirm.mutate(
      picked.kind === 'case'
        ? { filingId: filing.id, caseId: picked.id }
        : { filingId: filing.id, contractId: picked.id },
      { onSuccess: onClose },
    )
  }

  const onKeyDown = (event: React.KeyboardEvent<HTMLElement>) => {
    if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      onClose()
      return
    }
    if (event.key === 'Enter' && event.target === inputRef.current && soleTarget) {
      event.preventDefault()
      setPicked(soleTarget)
    }
  }

  return (
    <section
      id={id}
      role="region"
      aria-label="选择案件或项目并存入卷宗"
      tabIndex={-1}
      onKeyDown={onKeyDown}
      className="flex min-w-0 flex-col gap-3 rounded-panel border border-border bg-card p-3"
    >
      <div className="space-y-1">
        <h3 className="text-lead font-semibold">选择案件或项目并存入卷宗</h3>
        <p className="text-small leading-relaxed text-muted-foreground">
          选中后，系统按已拆好的分段把这份回传件写进对应的案件或项目卷宗。
        </p>
      </div>

      {/* 系统已经猜过的目标：律师先看这几项，命中就直接点，不必自己搜 */}
      {filing.candidates.length > 0 && (
        <section className="space-y-1">
          <h4 className="text-meta font-semibold text-muted-foreground">系统认为可能的案件 / 项目</h4>
          <ul
            className="max-h-[min(calc(var(--app-vh)*24),160px)] min-w-0 space-y-1 overflow-x-hidden overflow-y-auto pr-1"
            aria-label="系统候选"
          >
            {filing.candidates.map((candidate, index) => {
              const target = targetOf(candidate)
              const active = target != null && picked?.kind === target.kind && picked.id === target.id
              const body = (
                <>
                  <span className="block truncate text-small text-foreground" title={candidate.name}>
                    {candidate.name}
                  </span>
                  {candidate.reason && (
                    <span className="block truncate text-micro text-muted-foreground" title={candidate.reason}>
                      {candidate.reason}
                    </span>
                  )}
                </>
              )
              return (
                <li key={`${candidate.target_kind ?? 'case'}-${candidate.case_id}-${index}`} className="min-w-0">
                  {target ? (
                    <button
                      type="button"
                      onClick={() => setPicked(target)}
                      className={cn(
                        'w-full min-w-0 rounded-ctl border px-2.5 py-1.5 text-left transition-colors',
                        active ? 'border-status-blue bg-status-blue-bg' : 'border-border hover:bg-secondary/60',
                      )}
                    >
                      {body}
                    </button>
                  ) : (
                    // 候选自己没带目标 id：仍然列出来（律师要知道系统猜的是这个），但不能点
                    <div className="w-full min-w-0 rounded-ctl border border-border px-2.5 py-1.5 text-left opacity-60">
                      {body}
                    </div>
                  )}
                </li>
              )
            })}
          </ul>
        </section>
      )}

      <label className="flex min-w-0 items-center gap-2 rounded-ctl border border-input bg-background px-2.5">
        <Search className="h-3.5 w-3.5 flex-none text-muted-foreground" aria-hidden />
        <input
          ref={inputRef}
          value={search.keyword}
          onChange={(event) => {
            search.setKeyword(event.target.value)
            // 关键词变了，之前选中的目标可能已经不在结果里，必须作废
            setPicked(null)
          }}
          placeholder="输入案号 / 案件名 / 项目名 / 当事人"
          aria-label="检索案件或项目"
          className="h-9 min-w-0 flex-1 bg-transparent text-small outline-none"
        />
        {searching && <Loader2 className="h-3.5 w-3.5 flex-none animate-spin text-muted-foreground" aria-hidden />}
      </label>

      {hasKeyword && cases.length > 0 && (
        <section className="space-y-1">
          <h4 className="text-meta font-semibold text-muted-foreground">案件</h4>
          <ul
            className="max-h-[min(calc(var(--app-vh)*36),260px)] min-w-0 space-y-1 overflow-x-hidden overflow-y-auto pr-1"
            aria-label="案件检索结果"
          >
            {cases.map((item) => {
              const caseNo = item.filing_number || item.case_numbers[0]?.number || ''
              const target: PickedTarget = { kind: 'case', id: item.id, name: item.name }
              return (
                <li key={`case-${item.id}`} className="min-w-0">
                  <ResultButton
                    target={target}
                    active={picked?.kind === 'case' && picked.id === item.id}
                    subtitle={caseNo}
                    onPick={setPicked}
                  />
                </li>
              )
            })}
          </ul>
        </section>
      )}

      {hasKeyword && contracts.length > 0 && (
        <section className="space-y-1">
          <h4 className="text-meta font-semibold text-muted-foreground">项目</h4>
          <ul
            className="max-h-[min(calc(var(--app-vh)*36),260px)] min-w-0 space-y-1 overflow-x-hidden overflow-y-auto pr-1"
            aria-label="项目检索结果"
          >
            {contracts.map((item) => {
              const target: PickedTarget = { kind: 'contract', id: item.id, name: item.name }
              return (
                <li key={`contract-${item.id}`} className="min-w-0">
                  <ResultButton
                    target={target}
                    active={picked?.kind === 'contract' && picked.id === item.id}
                    subtitle={item.filing_number ?? ''}
                    onPick={setPicked}
                  />
                </li>
              )
            })}
          </ul>
        </section>
      )}

      {!hasKeyword && (
        <p className="text-meta text-muted-foreground">输入案号、案件名、项目名或当事人开始检索。</p>
      )}
      {search.error && <p className="text-meta text-status-red-fg">检索失败，请稍后重试</p>}
      {!searching && !search.error && hasKeyword && cases.length === 0 && contracts.length === 0 && (
        <p className="text-meta text-muted-foreground">没有匹配的案件或项目，换个关键词或当事人试试。</p>
      )}

      <div className="mt-auto flex flex-none justify-end gap-2 border-t border-border pt-3">
        <button
          type="button"
          onClick={onClose}
          className="h-[28px] rounded-ctl border border-border px-2.5 text-small font-medium text-foreground transition-colors hover:bg-secondary"
        >
          取消
        </button>
        <button
          type="button"
          onClick={submit}
          disabled={!picked || confirm.isPending}
          className="flex h-[28px] items-center gap-1.5 rounded-ctl bg-foreground px-2.5 text-small font-semibold text-background transition-opacity hover:opacity-85 disabled:cursor-not-allowed disabled:opacity-45"
        >
          {confirm.isPending && <Loader2 className="h-3 w-3 animate-spin" aria-hidden />}
          确认存入卷宗
        </button>
      </div>
    </section>
  )
}
