import { useEffect, useId, useRef, useState } from 'react'
import { LoaderCircle, Plus, Search, User } from 'lucide-react'

import { CompanyLookupPanel } from '@/components/shared/CompanyLookupPanel'
import { Button } from '@/components/ui/button'
import { useTypeaheadSearch } from '@/hooks/use-typeahead-search'

import { PARTY_ROLE_OPTIONS } from '../../contract-enums'
import { searchPartyClients, type ClientPrefill, type PartyClientHit } from '../../api'
import { NewPartyForm, type PartyClientType } from './NewPartyDialog'

/**
 * 「添加当事人」的两条入口（项目编辑页与新建项目对话框**共用**，所以放在 components 层，
 * 不让其中一个子域去 import 另一个子域的内部文件）：
 *
 * | 要加的人 | 走哪条 |
 * |---|---|
 * | **客户库里已有** | 左边搜索框，点候选即挂上 |
 * | **库里没有 / 自然人 / 非法人组织** | 右边「＋ 新增当事人」——弹窗里选类型、粘证件、填字段 |
 *
 * ═══ 为什么必须有一个常驻的「新增」按钮 ═══
 * 之前只有搜索框：下拉要**有输入**才展开，于是「手动建档 / 查企业」两个入口藏在
 * 「先随便打个字」之后——自然人根本搜不出来（库里没有），律师看到的就是「只有一个
 * 搜索功能」。现在入口常驻，新建走的是一张有类型切换的完整表单。
 *
 * 搜索下拉里保留两种快捷：点候选直接挂上；「查企业」用当前关键词去企查查/天眼查
 * 拉工商档案（法人的法定代表人、信用代码、地址一次带回来建档）。
 *
 * ═══ Enter 绝不能冒泡到表单 ═══
 * 本组件渲染在编辑页的 `<form>` 里，回车默认会触发「保存」把字段打了出去。
 * 所以输入框一律 `preventDefault`，所有按钮都是 `type="button"`。
 */
export function PartyPicker({
  excludeIds,
  disabled,
  placeholder = '搜索已有客户',
  searchClients,
  onPick,
  onAddFromCompany,
  onCreateManual,
}: {
  /** 已挂在项目上的客户 id：候选里标「已添加」并禁用，避免撞 (合同, 客户) 唯一约束 */
  excludeIds: Set<number>
  disabled?: boolean
  /** 输入框占位 */
  placeholder?: string
  /**
   * 客户库检索。默认用本域接口层（`api/party.ts`）；新建项目对话框注入自己的那份，
   * 这样弹窗的 dom 测试不必 mock 整个 `../../api` barrel。
   */
  searchClients?: (keyword: string, signal?: AbortSignal) => Promise<PartyClientHit[]>
  onPick: (hit: PartyClientHit, role: string) => void
  onAddFromCompany: (input: {
    prefill: ClientPrefill
    existingClientId: number | null
    companyName: string
    role: string
  }) => void
  onCreateManual: (input: {
    name: string
    clientType: PartyClientType
    legalRepresentative?: string
    idNumber?: string
    address?: string
    role: string
  }) => void
}) {
  const [open, setOpen] = useState(false)
  const [mode, setMode] = useState<'search' | 'company'>('search')
  /** 新增走弹窗（要能接住 Ctrl+V 的证件照片）；打开那一刻的名字取自输入框 */
  const [manual, setManual] = useState<{ name: string } | null>(null)
  /** 默认按命中客户的我方标记选身份；律师可在下拉里手动指定 */
  const [role, setRole] = useState('AUTO')
  const wrapRef = useRef<HTMLDivElement>(null)
  const listId = useId()

  const search = searchClients ?? searchPartyClients

  const {
    keyword,
    setKeyword,
    data: hits = [],
    error,
    debounced,
    isPlaceholderData,
    isSearching,
  } = useTypeaheadSearch<PartyClientHit[]>({
    queryKey: (kw) => ['wb-party-search', kw],
    queryFn: ({ keyword: kw, signal }) => search(kw, signal),
  })
  const kw = keyword.trim()
  const expanded = open && kw !== ''
  const roleForHit = (hit: PartyClientHit) =>
    role === 'AUTO' ? (hit.is_our_client ? 'PRINCIPAL' : 'OPPOSING') : role
  const newPartyRole = role === 'AUTO' ? 'PRINCIPAL' : role
  // 本地库「查完了且一条没命中」才提「查企业」：检索中就把按钮亮出来会诱导误点；
  // 检索失败要说「失败」而不是说「没有」，否则会诱导律师重复建档
  const noLocalHit = expanded && mode === 'search' && !isSearching && !error && hits.length === 0

  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', onDown)
    return () => document.removeEventListener('mousedown', onDown)
  }, [open])

  const close = () => {
    setOpen(false)
    setMode('search')
    setKeyword('')
  }

  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-start gap-2 max-[420px]:flex-wrap">
        <div ref={wrapRef} className="relative min-w-0 flex-1 max-[420px]:basis-full">
          {/* combobox 的 ARIA 与渲染条件同源：expanded 既是 aria-expanded 也是弹层条件 */}
          <input
            role="combobox"
            aria-expanded={expanded}
            aria-controls={listId}
            aria-autocomplete="list"
            aria-label="搜索当事人"
            className={inputCls}
            value={keyword}
            disabled={disabled}
            placeholder={placeholder}
            onChange={(e) => {
              setKeyword(e.target.value)
              setMode('search')
              setOpen(true)
            }}
            onFocus={() => setOpen(true)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                // 关键：本组件在 <form> 内，不拦回车就会顺手把整个项目保存了
                e.preventDefault()
                if (mode !== 'search') return
                // 防抖窗口（debounced 还是旧词）与 placeholder 窗口（hits 还是上一词的候选）
                // 里回车会挂上跟输入框对不上的人：等当前关键词真查完才放行
                if (debounced !== kw || isPlaceholderData || isSearching || error) return
                const first = hits.find((h) => !excludeIds.has(h.id))
                if (first) {
                  onPick(first, roleForHit(first))
                  close()
                }
              } else if (e.key === 'Escape') {
                setOpen(false)
              }
            }}
          />

          {expanded && (
            <div
              id={listId}
              role={mode === 'search' && !isSearching && hits.length > 0 ? 'listbox' : undefined}
              aria-label="当事人候选"
              className="absolute inset-x-0 z-20 mt-1 max-h-64 overflow-y-auto rounded-card border border-border bg-popover py-0.5 shadow-md"
            >
              {mode === 'search' && (
                <>
                  {isSearching && (
                    <span className="flex items-center gap-1.5 px-2 py-2 text-small text-muted-foreground">
                      <LoaderCircle className="size-3.5 animate-spin" />
                      查客户库…
                    </span>
                  )}

                  {!isSearching &&
                    hits.map((hit) => {
                      const added = excludeIds.has(hit.id)
                      return (
                        <button
                          key={hit.id}
                          type="button"
                          role="option"
                          aria-selected={added}
                          disabled={added || disabled}
                          onMouseDown={(e) => e.preventDefault()}
                          onClick={() => {
                            onPick(hit, roleForHit(hit))
                            close()
                          }}
                          className="flex w-full items-center gap-2 px-2 py-1.5 text-left text-body enabled:hover:bg-secondary disabled:opacity-55"
                        >
                          <span className="grid size-5 shrink-0 place-items-center rounded bg-secondary">
                            <User className="size-3 text-secondary-foreground" />
                          </span>
                          <span className="min-w-0 flex-1 truncate">{hit.name}</span>
                          <span className="shrink-0 text-meta text-muted-foreground">
                            {added ? '已添加' : hit.is_our_client ? '我方' : '对方'}
                          </span>
                        </button>
                      )
                    })}

                  {noLocalHit && (
                    <p className="px-2 pt-1.5 text-meta leading-[1.5] text-muted-foreground">
                      客户库里没有「{kw}」，可以查企业，或点右边「新增当事人」
                    </p>
                  )}

                  {!isSearching && error && (
                    <p className="px-2 pt-1.5 text-meta leading-[1.5] text-destructive">
                      客户库检索失败，请重试
                    </p>
                  )}

                  <div className="mt-0.5 flex flex-wrap items-center gap-1.5 border-t border-border-light px-2 py-1.5">
                    <select
                      aria-label="新当事人身份"
                      value={role}
                      disabled={disabled}
                      onChange={(e) => setRole(e.target.value)}
                      className="h-6 flex-none rounded border border-border-light bg-transparent px-1 text-meta text-secondary-foreground outline-none hover:border-border focus-visible:border-ring"
                    >
                      <option value="AUTO">按客户档案</option>
                      {PARTY_ROLE_OPTIONS.map((o) => (
                        <option key={o.value} value={o.value}>
                          {o.label}
                        </option>
                      ))}
                    </select>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      className="h-7 gap-1 px-2 text-small"
                      disabled={disabled}
                      onClick={() => setMode('company')}
                    >
                      <Search className="size-3" />
                      查企业
                    </Button>
                  </div>
                </>
              )}

              {mode === 'company' && (
                <div className="px-2 py-1.5">
                  <CompanyLookupPanel
                    keyword={kw}
                    disabled={disabled}
                    onBack={() => setMode('search')}
                    onPick={(input) => {
                      onAddFromCompany({ ...input, role: newPartyRole })
                      close()
                    }}
                  />
                </div>
              )}
            </div>
          )}
        </div>

        {/* 常驻入口：自然人/非法人组织在客户库里常常没有，不能让人先「打个字」才看得到它 */}
        <Button
          type="button"
          variant="outline"
          className="h-9 flex-none gap-1 px-3 text-small max-[420px]:w-full"
          disabled={disabled}
          onClick={() => setManual({ name: keyword.trim() })}
        >
          <Plus className="size-3.5" />
          新增当事人
        </Button>

      </div>

      {/* 建档就地展开在这一行下面：不再在新建项目窗上叠一个「新增当事人」弹窗 */}
      {manual != null && (
        <NewPartyForm
          key={manual.name}
          defaultName={manual.name}
          defaultRole={newPartyRole}
          onClose={() => setManual(null)}
          onSubmit={(input) => {
            onCreateManual(input)
            setManual(null)
            close()
          }}
        />
      )}
    </div>
  )
}

const inputCls =
  'h-9 w-full min-w-0 rounded-card border border-input bg-transparent px-2 text-body outline-none focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px] disabled:opacity-55 pointer-coarse:min-h-11'
