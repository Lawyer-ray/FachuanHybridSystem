import { useState } from 'react'
import { Loader2, Search } from 'lucide-react'

import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { useTypeaheadSearch } from '@/hooks/use-typeahead-search'
import { cn } from '@/lib/utils'
import { searchCases } from '../../api'
import type { CaseRow } from '../../types'
import { useConfirmReturnedFiling } from '../hooks/use-inbox'
import type { ReturnedFiling, ReturnedFilingCandidate } from '../types'

/** 存入目标：案件或项目（合同）。候选清单与检索结果共用这一个选中态 */
interface PickedTarget {
  kind: 'case' | 'contract'
  id: number
  name: string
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

/**
 * 「选择案件或项目并存入卷宗」弹窗：认不出目标的回传件，由律师点一个案件或项目，
 * 按台账里的分段写进卷宗。
 *
 * **先给候选、再给检索**：台账的 `candidates` 就是后台已经猜到的那几项（每项带 `reason`），
 * 律师第一眼该看见「系统猜的是什么」，而不是面对一个空检索框从头搜一遍。
 * 检索框保留为手动兜底：候选都不对时自己找（行为与旧版一致）。
 *
 * **为什么就地检索而不是跳去办案页选案**：认不出案件时，这封回传件还只是收件箱里的一行；
 * 跳走会把「我是在给哪封邮件选案子」的上下文丢掉，回来还要再找一遍那条消息。
 *
 * **为什么复用材料预处理的 `searchCases`**：它和阅读器归案打的是同一个
 * `/api/v1/cases/cases/search`（空词短路、limit=10 的口径也一致）。这里再写一份，
 * 两个入口迟早会对「同一个案子搜不搜得到」各自负责。
 *
 * 状态不在这里重置：调用方按条件挂载（见 MessageContent 的 confirmTarget），
 * 每次打开都是新实例（与 AssignModal 的 `if (!open) return null` 同效，但少一个 open 参数）。
 */
export function ConfirmCaseDialog({ filing, onClose }: { filing: ReturnedFiling; onClose: () => void }) {
  const [picked, setPicked] = useState<PickedTarget | null>(null)
  const confirm = useConfirmReturnedFiling()
  const search = useTypeaheadSearch<CaseRow[]>({
    queryKey: (keyword) => ['inbox-confirm-case-search', keyword],
    queryFn: ({ keyword, signal }) => searchCases(keyword, signal),
  })
  // 清空输入后 keepPreviousData 还会留一屏旧候选：与 AssignModal 同口径，空词即当没搜
  const cases = search.keyword.trim() ? (search.data ?? []) : []
  const searching = search.isSearching

  const submit = () => {
    if (!picked) return
    // 成功 toast 与台账失效都在 hook 里；这里只负责关弹窗。
    // 案件与项目走同一个确认端点，只是入参不同（后端 `case_id` / `contract_id` 二选一）
    confirm.mutate(
      picked.kind === 'case'
        ? { filingId: filing.id, caseId: picked.id }
        : { filingId: filing.id, contractId: picked.id },
      { onSuccess: onClose },
    )
  }

  return (
    <Dialog open onOpenChange={(next) => !next && onClose()}>
      <DialogContent className="flex w-[min(560px,92vw)] max-w-none flex-col gap-3 overflow-hidden overflow-x-hidden p-5 sm:max-w-none">
        <DialogTitle className="text-lead">选择案件或项目并存入卷宗</DialogTitle>
        <DialogDescription className="text-small leading-relaxed text-muted-foreground">
          选中后，系统按已拆好的分段把这份回传件写进对应的案件卷宗。
        </DialogDescription>

        {/* 系统已经猜过的目标：律师先看这几项，命中就直接点，不必自己搜 */}
        {filing.candidates.length > 0 && (
          <section className="space-y-1">
            <h3 className="text-meta font-semibold text-muted-foreground">系统认为可能的案件 / 项目</h3>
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
            value={search.keyword}
            onChange={(event) => {
              search.setKeyword(event.target.value)
              // 关键词变了，之前选中的目标可能已经不在结果里，必须作废
              setPicked(null)
            }}
            placeholder="输入案号 / 案件名 / 当事人"
            aria-label="检索案件"
            className="h-9 min-w-0 flex-1 bg-transparent text-small outline-none"
          />
          {searching && <Loader2 className="h-3.5 w-3.5 flex-none animate-spin text-muted-foreground" aria-hidden />}
        </label>

        <ul
          className="max-h-[min(calc(var(--app-vh)*48),360px)] min-w-0 space-y-1 overflow-x-hidden overflow-y-auto pr-1"
          aria-label="案件检索结果"
        >
          {cases.map((item) => {
            const caseNo = item.filing_number || item.case_numbers[0]?.number || ''
            const active = picked?.kind === 'case' && picked.id === item.id
            return (
              <li key={item.id} className="min-w-0">
                <button
                  type="button"
                  onClick={() => setPicked({ kind: 'case', id: item.id, name: item.name })}
                  className={cn(
                    'w-full min-w-0 rounded-ctl border px-2.5 py-1.5 text-left transition-colors',
                    active ? 'border-status-blue bg-status-blue-bg' : 'border-border hover:bg-secondary/60',
                  )}
                >
                  <span className="block truncate text-small text-foreground" title={item.name}>
                    {item.name}
                  </span>
                  {caseNo && <span className="block truncate text-micro text-muted-foreground">{caseNo}</span>}
                </button>
              </li>
            )
          })}
        </ul>
        {search.error && <p className="text-meta text-status-red-fg">案件检索失败，请稍后重试</p>}
        {!searching && !search.error && search.keyword.trim() !== '' && cases.length === 0 && (
          <p className="text-meta text-muted-foreground">没有匹配的案件，换个案号或当事人试试。</p>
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
      </DialogContent>
    </Dialog>
  )
}
