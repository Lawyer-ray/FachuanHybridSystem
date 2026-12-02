import { useState } from 'react'

import { ConflictBadge, type ConflictLookup } from '../ConflictPanel'
import { NewClientPanel, type CompanyHit, type CreateClientInput, type PartyRole } from './NewClientPanel'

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
 * 建完再回来重打一遍名字：自然人名称取项目名里的那段（不可改——改名要改项目名），
 * 法人名称取营业执照识别结果或选中的企业；两个入口都支持粘贴证件自动填表。
 *
 * 建档是**注入进来的副作用**（`onCreateClient` / `onSearchCompany`）：没接后端时按钮不出，
 * 绝不假装建好了。建档成功把 id 回传给上层，chip 立刻从「未建档」变成已建档。
 *
 * 浮层本体（字段、证件识别、法人必填校验）在 `NewClientPanel`：本文件只负责 chip 与徽标。
 * `PartyRole` / `CompanyHit` / `CreateClientInput` 同名再导出，调用方的 import 不用改。
 */

export type { CompanyHit, CreateClientInput, PartyRole }

/** 当事人草稿：名称来自项目名解析，clientId 为 null = 本地还没档案 */
export interface ProjectPartyDraft {
  name: string
  clientId: number | null
  role: PartyRole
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
                      role={party.role}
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
