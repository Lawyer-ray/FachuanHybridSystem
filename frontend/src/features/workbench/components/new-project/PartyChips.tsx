import { useState } from 'react'
import { Loader2 } from 'lucide-react'

import { errMessage } from '@/lib/errors'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'

import { ConflictBadge, type ConflictLookup } from '../ConflictPanel'

/**
 * 当事人区：把项目名解析出来的当事人渲染成「我方 / 对方」两行，每行是带利冲徽标的 chip。
 *
 * ═══ 为什么我方 = 「诉」左边 ═══
 * 律师写项目名的句式是「甲诉乙买卖合同纠纷」，左边甲是起诉方，绝大多数情况就是委托人。
 * 接被告方（左右反了）时，法律地位要在项目页改——这里不猜第二遍，只按句式给默认归属，
 * 免得同一个名字在两处被判成不同的角色。
 *
 * ═══ 未建档的 ＋ ═══
 * 名字认出来了、本地客户库里没有（`clientId == null`），就让人**当场建档**，不再跳去客户页
 * 建完再回来重打一遍名字：
 * - 自然人：名称（取项目名里的那段，不可改——改名要改项目名）+ 电话；
 * - 法人：先「查企业」按关键词搜，选中一条再建档（名称/法人取企业信息，不用手抄）。
 *
 * 建档是**注入进来的副作用**（`onCreateClient` / `onSearchCompany`）：没接后端时按钮不出，
 * 绝不假装建好了。建档成功把 id 回传给上层，chip 立刻从「未建档」变成已建档。
 */

/** 当事人法律地位（与后端 CaseParty 的 role 一致）：我方 / 对方 */
export type PartyRole = 'PRINCIPAL' | 'OPPOSING'

/** 当事人草稿：名称来自项目名解析，clientId 为 null = 本地还没档案 */
export interface ProjectPartyDraft {
  name: string
  clientId: number | null
  role: PartyRole
}

/** 企业搜索命中的一条，字段与后端 `EnterpriseCompanyCandidateOut` 同形 */
export interface CompanyHit {
  company_id: string
  company_name: string
  legal_person?: string
  status?: string
  phone?: string
}

/** 建档入参：字段名与后端 `ClientIn` 对齐（`client_type` 取 natural / legal） */
export interface CreateClientInput {
  name: string
  client_type: 'natural' | 'legal'
  phone: string
}

const ROWS: ReadonlyArray<{ role: PartyRole; label: string }> = [
  { role: 'PRINCIPAL', label: '我方' },
  { role: 'OPPOSING', label: '对方' },
]

const CHIP = 'relative inline-flex items-center gap-1 rounded-[5px] border border-border-light bg-secondary px-1.5 py-[1px] text-[10.5px]'
const ADD_BUTTON = 'flex-none rounded-[3px] px-0.5 text-muted-foreground/70 hover:bg-secondary-foreground/10 hover:text-foreground'

export function PartyChips({
  parties,
  cause,
  conflicts,
  onSearchCompany,
  onCreateClient,
  onClientCreated,
  onRetryConflict,
}: {
  parties: ProjectPartyDraft[]
  /** 解析出的案由；空串 = 词库里没匹配上（不硬切） */
  cause: string
  /** 按当事人名索引的利冲查询态；没有条目 = 没查过，不出徽标 */
  conflicts: Record<string, ConflictLookup>
  onSearchCompany?: (keyword: string) => Promise<CompanyHit[]>
  onCreateClient?: (input: CreateClientInput) => Promise<{ id: number; name: string }>
  onClientCreated?: (created: { name: string; id: number; partyName: string }) => void
  onRetryConflict?: (name: string, side: PartyRole) => void
}) {
  const [adding, setAdding] = useState<string | null>(null)

  return (
    <div className="flex flex-col gap-1.5">
      <span className="text-[12px] font-[600] text-secondary-foreground">当事人</span>

      {parties.length === 0 && (
        <p className="text-[11.5px] leading-[1.6] text-muted-foreground">
          还没认出当事人 —— 写成「甲诉乙买卖合同纠纷」这样的句子，我方 / 对方会自动认出来；留空也行，建好项目再补。
        </p>
      )}

      {ROWS.map((row) => {
        const list = parties.filter((p) => p.role === row.role)
        if (list.length === 0) return null
        return (
          <div key={row.role} className="flex flex-wrap items-center gap-1.5">
            <span className="flex-none text-[11px] text-muted-foreground">{row.label}</span>
            {list.map((party) => {
              const lookup = conflicts[party.name]
              const canAdd = party.clientId == null && onCreateClient != null
              return (
                // chip 用 div（不是 span）：里面要挂建浮层与利冲面板，span 装 block 子元素是无效 HTML
                <div key={party.name} className={CHIP}>
                  <span className="min-w-0 truncate font-[560] text-secondary-foreground">{party.name}</span>

                  {canAdd && (
                    <button
                      type="button"
                      className={ADD_BUTTON}
                      aria-label={`给「${party.name}」建档`}
                      aria-expanded={adding === party.name}
                      title="客户库里还没有这个人，点这里建档"
                      onClick={() => setAdding((cur) => (cur === party.name ? null : party.name))}
                    >
                      ＋
                    </button>
                  )}

                  {lookup && (
                    <ConflictBadge
                      name={party.name}
                      lookup={lookup}
                      onRetry={onRetryConflict ? () => onRetryConflict(party.name, party.role) : undefined}
                    />
                  )}

                  {adding === party.name && canAdd && (
                    <NewClientPanel
                      partyName={party.name}
                      onSearchCompany={onSearchCompany}
                      onCreateClient={onCreateClient}
                      onCreated={(created) => {
                        onClientCreated?.({ ...created, partyName: party.name })
                        setAdding(null)
                      }}
                      onClose={() => setAdding(null)}
                    />
                  )}
                </div>
              )
            })}
          </div>
        )
      })}

      {cause && (
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="flex-none text-[11px] text-muted-foreground">案由</span>
          <span className={CHIP}>
            <span className="font-[560] text-secondary-foreground">{cause}</span>
            <span className="text-[10px] text-muted-foreground/70">属子项目</span>
          </span>
        </div>
      )}
    </div>
  )
}

/**
 * 建档浮层（挂在 chip 里，绝对定位）。
 *
 * 名称一律**取自项目名那一段**（自然人）或**选中的企业**（法人）：建档后当事人名与
 * 项目名里写的名字必须一致，否则解析出来的 chip 与库里的客户对不上。
 */
function NewClientPanel({
  partyName,
  onSearchCompany,
  onCreateClient,
  onCreated,
  onClose,
}: {
  partyName: string
  onSearchCompany?: (keyword: string) => Promise<CompanyHit[]>
  onCreateClient: (input: CreateClientInput) => Promise<{ id: number; name: string }>
  onCreated: (created: { name: string; id: number }) => void
  onClose: () => void
}) {
  const [kind, setKind] = useState<'natural' | 'legal'>('natural')
  const [phone, setPhone] = useState('')
  const [keyword, setKeyword] = useState(partyName)
  const [hits, setHits] = useState<CompanyHit[] | null>(null)
  const [picked, setPicked] = useState<CompanyHit | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function search() {
    if (!onSearchCompany) return
    const kw = keyword.trim()
    if (!kw) return
    setBusy(true)
    setError(null)
    setHits(null)
    setPicked(null)
    try {
      setHits(await onSearchCompany(kw))
    } catch (e) {
      setError(errMessage(e, '查企业失败，可以直接填名称建档'))
    } finally {
      setBusy(false)
    }
  }

  async function create() {
    const input: CreateClientInput =
      kind === 'natural'
        ? { name: partyName, client_type: 'natural', phone: phone.trim() }
        : { name: picked?.company_name ?? '', client_type: 'legal', phone: picked?.phone ?? '' }
    if (!input.name) return
    setBusy(true)
    setError(null)
    try {
      onCreated(await onCreateClient(input))
    } catch (e) {
      setError(errMessage(e, '建档失败'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="absolute top-[calc(100%+4px)] left-0 z-50 w-[320px] max-w-[80vw] rounded-[9px] border border-border bg-popover p-2.5 text-left shadow-md">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[11.5px] font-[620] text-foreground">给「{partyName}」建档</span>
        <button type="button" className="text-[10.5px] text-muted-foreground hover:text-foreground" onClick={onClose}>
          关闭
        </button>
      </div>

      <div className="mt-1.5 flex gap-1">
        {[
          { value: 'natural' as const, label: '自然人' },
          { value: 'legal' as const, label: '法人' },
        ].map((tab) => (
          <button
            key={tab.value}
            type="button"
            aria-pressed={kind === tab.value}
            onClick={() => setKind(tab.value)}
            className={cn(
              'rounded-[5px] border px-1.5 py-[1px] text-[10.5px]',
              kind === tab.value
                ? 'border-foreground/40 bg-secondary font-[620] text-foreground'
                : 'border-border text-muted-foreground hover:border-foreground/25',
            )}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {kind === 'natural' ? (
        <div className="mt-1.5 flex flex-col gap-1">
          <span className="text-[10.5px] text-muted-foreground">名称取项目名里的这一段，改名请改项目名</span>
          <Input
            className="h-8 text-[12px]"
            value={partyName}
            readOnly
            aria-label="当事人名称"
          />
          <Input
            className="h-8 text-[12px]"
            value={phone}
            placeholder="手机号（可空）"
            aria-label="联系电话"
            onChange={(e) => setPhone(e.target.value)}
          />
        </div>
      ) : (
        <div className="mt-1.5 flex flex-col gap-1">
          <div className="flex gap-1">
            <Input
              className="h-8 text-[12px]"
              value={keyword}
              placeholder="企业名称关键词"
              aria-label="企业名称关键词"
              onChange={(e) => setKeyword(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') void search()
              }}
            />
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="h-8 flex-none text-[11.5px]"
              disabled={!onSearchCompany || busy || !keyword.trim()}
              onClick={() => void search()}
            >
              {busy ? <Loader2 className="size-3 animate-spin" /> : '查企业'}
            </Button>
          </div>
          {hits != null && hits.length === 0 && (
            <span className="text-[10.5px] text-muted-foreground">没搜到企业；名称可直接按项目名建</span>
          )}
          {hits != null && hits.length > 0 && (
            <div className="flex max-h-[140px] flex-col overflow-y-auto">
              {hits.map((hit) => (
                <button
                  key={hit.company_id}
                  type="button"
                  aria-pressed={picked?.company_id === hit.company_id}
                  onClick={() => setPicked(hit)}
                  className={cn(
                    'flex flex-col rounded-[5px] px-1.5 py-1 text-left text-[11px]',
                    picked?.company_id === hit.company_id ? 'bg-secondary text-foreground' : 'hover:bg-secondary/70',
                  )}
                >
                  <span className="truncate font-[560]">{hit.company_name}</span>
                  {(hit.legal_person || hit.status) && (
                    <span className="truncate text-[10px] text-muted-foreground">
                      {[hit.legal_person, hit.status].filter(Boolean).join(' · ')}
                    </span>
                  )}
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      {error && <p className="mt-1 text-[10.5px] leading-[1.5] text-status-yellow">{error}</p>}

      <div className="mt-1.5 flex justify-end">
        <Button
          type="button"
          size="sm"
          className="h-7 text-[11.5px]"
          disabled={busy || (kind === 'legal' && picked == null)}
          onClick={() => void create()}
        >
          {busy ? <Loader2 className="size-3 animate-spin" /> : null}
          建档
        </Button>
      </div>
    </div>
  )
}
