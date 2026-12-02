import { searchCasesForBinding, type CaseSearchItem } from '@/features/document-recognition'
import { useTypeaheadSearch } from '@/hooks/use-typeahead-search'

/**
 * 关联案件选择器（可选）。
 *
 * 为什么需要：续封书的法院联系人（书记员 / 法官 / 执行员）是后端凭 `case_id` 从案件档案
 * `CaseContact` 拉的，识别时不传 `case_id` 就只能留空由律师手工核对。首页卡片本身没有
 * 「当前案件」上下文，所以要给一个**不选也能继续**的下拉。
 *
 * 检索复用文书识别域的 `search-cases` 端点（空词返回在办案件当初始候选，跨域经 index.ts
 * 出口复用），不另开头；展开时才挂载 → 不展开不会白发一次请求。
 */

/** 已关联案件的展示形态：只留「传什么 id」与「界面显示什么」，不回存整条搜索结果。 */
export interface LinkedCase {
  id: number
  label: string
}

function caseOptionLabel(item: CaseSearchItem): string {
  return `${item.case_numbers?.[0] ?? `案件 ${item.id}`} · ${item.name}`
}

export function RenewalCasePicker({
  onPick,
  onCancel,
}: {
  onPick: (item: LinkedCase) => void
  onCancel: () => void
}) {
  const {
    keyword,
    setKeyword,
    data: options = [],
    isSearching,
  } = useTypeaheadSearch<CaseSearchItem[]>({
    queryKey: (kw) => ['preservation-renewal', 'case-search', kw],
    queryFn: ({ keyword, signal }) => searchCasesForBinding(keyword, { limit: 10, signal }),
    // minLength 0：空关键词也发请求，挂载即拿到一屏在办案件，不必先猜一个关键词
    minLength: 0,
  })

  return (
    <div className="mt-2 flex flex-col gap-1.5 rounded-[8px] border border-border p-2" data-testid="renewal-case-picker">
      <div className="flex items-center gap-1.5">
        <input
          className="h-7 min-w-0 flex-1 rounded-[6px] border border-input bg-transparent px-2 text-[12px] outline-none placeholder:text-muted-foreground"
          placeholder="搜案号 / 案件名 / 当事人"
          value={keyword}
          onChange={(e) => setKeyword(e.target.value)}
        />
        <button
          type="button"
          className="flex-none text-[11px] text-muted-foreground underline underline-offset-2 hover:text-foreground"
          onClick={onCancel}
        >
          取消
        </button>
      </div>
      <div className="flex max-h-[150px] flex-col overflow-y-auto">
        {options.map((item) => (
          <button
            key={item.id}
            type="button"
            className="truncate rounded-[6px] px-2 py-1 text-left text-[12px] hover:bg-secondary"
            onClick={() => onPick({ id: item.id, label: caseOptionLabel(item) })}
          >
            {caseOptionLabel(item)}
          </button>
        ))}
        {isSearching && <p className="px-2 py-1 text-[11px] text-muted-foreground">搜索中…</p>}
        {!isSearching && options.length === 0 && (
          <p className="px-2 py-1 text-[11px] text-muted-foreground">没有匹配的案件，可不关联直接识别</p>
        )}
      </div>
    </div>
  )
}
