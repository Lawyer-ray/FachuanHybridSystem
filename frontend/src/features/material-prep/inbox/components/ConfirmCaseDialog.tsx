import { useState } from 'react'
import { Loader2, Search } from 'lucide-react'

import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { useTypeaheadSearch } from '@/hooks/use-typeahead-search'
import { cn } from '@/lib/utils'
import { searchCases } from '../../api'
import type { CaseRow } from '../../types'
import { useConfirmReturnedFiling } from '../hooks/use-inbox'
import type { ReturnedFiling } from '../types'

/**
 * 「指定案件并归位」弹窗：认不出案件的回传件由律师点一个案件，按台账里的分段写进卷宗。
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
  const [picked, setPicked] = useState<CaseRow | null>(null)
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
    // 成功 toast 与台账失效都在 hook 里；这里只负责关弹窗
    confirm.mutate({ filingId: filing.id, caseId: picked.id }, { onSuccess: onClose })
  }

  return (
    <Dialog open onOpenChange={(next) => !next && onClose()}>
      <DialogContent className="max-w-[420px]">
        <DialogTitle className="text-[15px]">指定案件并归位</DialogTitle>
        <DialogDescription className="text-[12px] leading-relaxed text-muted-foreground">
          这批回传件认不出属于哪个案件。选中后按已有的分段切份，写进该案卷宗。
        </DialogDescription>

        <label className="flex items-center gap-2 rounded-[7px] border border-input bg-background px-2.5">
          <Search className="h-3.5 w-3.5 flex-none text-muted-foreground" aria-hidden />
          <input
            value={search.keyword}
            onChange={(event) => {
              search.setKeyword(event.target.value)
              // 关键词变了，之前选中的案件可能已经不在结果里，必须作废
              setPicked(null)
            }}
            placeholder="输入案号 / 案件名 / 当事人"
            aria-label="检索案件"
            className="h-9 min-w-0 flex-1 bg-transparent text-[12.5px] outline-none"
          />
          {searching && <Loader2 className="h-3.5 w-3.5 flex-none animate-spin text-muted-foreground" aria-hidden />}
        </label>

        <ul className="max-h-[240px] min-h-[64px] space-y-1 overflow-y-auto" aria-label="案件检索结果">
          {cases.map((item) => {
            const caseNo = item.filing_number || item.case_numbers[0]?.number || ''
            const active = picked?.id === item.id
            return (
              <li key={item.id}>
                <button
                  type="button"
                  onClick={() => setPicked(item)}
                  className={cn(
                    'w-full rounded-[7px] border px-2.5 py-1.5 text-left transition-colors',
                    active ? 'border-status-blue bg-status-blue-bg' : 'border-border hover:bg-secondary/60',
                  )}
                >
                  <span className="block truncate text-[12.5px] text-foreground" title={item.name}>
                    {item.name}
                  </span>
                  {caseNo && <span className="block text-[10.5px] text-muted-foreground">{caseNo}</span>}
                </button>
              </li>
            )
          })}
        </ul>
        {search.error && <p className="text-[11.5px] text-status-red">案件检索失败，请稍后重试</p>}
        {!searching && !search.error && search.keyword.trim() !== '' && cases.length === 0 && (
          <p className="text-[11.5px] text-muted-foreground">没有匹配的案件，换个案号或当事人试试。</p>
        )}

        <div className="flex justify-end gap-2 border-t border-border pt-3">
          <button
            type="button"
            onClick={onClose}
            className="h-[28px] rounded-[7px] border border-border px-2.5 text-[12px] font-medium text-foreground transition-colors hover:bg-secondary"
          >
            取消
          </button>
          <button
            type="button"
            onClick={submit}
            disabled={!picked || confirm.isPending}
            className="flex h-[28px] items-center gap-1.5 rounded-[7px] bg-foreground px-2.5 text-[12px] font-semibold text-background transition-opacity hover:opacity-85 disabled:cursor-not-allowed disabled:opacity-45"
          >
            {confirm.isPending && <Loader2 className="h-3 w-3 animate-spin" aria-hidden />}
            确认归位
          </button>
        </div>
      </DialogContent>
    </Dialog>
  )
}
