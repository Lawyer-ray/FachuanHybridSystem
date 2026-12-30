import { useState, type ReactNode } from 'react'
import { X } from 'lucide-react'

import { PARTY_ROLE_OPTIONS } from '../../contract-enums'
import { conflictSideOfRole } from '../../conflict-domain'
import { ConflictBadge, type ConflictLookup } from '../ConflictPanel'
import { NewClientPanel, type CompanyHit, type CreateClientInput, type PartyRole } from './NewClientPanel'

/**
 * 当事人区：把名册（项目名认出来的 + 律师手动加的）按**利冲立场**分两行渲染，
 * 每行是带利冲徽标的 chip；身份可在 chip 上直接改，也能整行摘掉。
 *
 * ═══ 为什么按「我方 / 对方」分行，而不是按委托人 / 受益人 / 对方当事人分三行 ═══
 * 利冲结论只认两侧（`conflictSideOfRole`：只有对方当事人单列，委托人 / 受益人都算我方，
 * 与后端 `verdict.py` 同一口径）。分行如果按三个身份切，受益人那一行就会让人误以为
 * 它是一条独立的立场，查利冲时还得自己推「它其实算我方」。所以：**行 = 立场，chip 内
 * 的身份下拉 = 法律地位**，两个维度各归各位。
 *
 * ═══ 添加当事人为什么不在这里 ═══
 * 添加要检索客户库、查企业、建档（都是副作用），契约在 `party-picker/PartyPicker`。
 * 这里只留一个 `addSlot`：chip 区不认识那些契约，测试也不必为它 mock 三个接口。
 *
 * ═══ 未建档的 ＋ ═══
 * 名字认出来了、本地客户库里没有（`clientId == null`），就让人**当场建档**，不再跳去客户页
 * 建完再回来重打一遍名字：自然人名称取项目名里的那段（不可改——改名要改项目名），
 * 法人名称取营业执照识别结果或选中的企业；两个入口都支持粘贴证件自动填表。
 *
 * 建档是**注入进来的副作用**（`onCreateClient` / `onSearchCompany`）：没接后端时按钮不出，
 * 绝不假装建好了。建档成功把 id 回传给上层，chip 立刻从「未建档」变成已建档。
 */

export type { CompanyHit, CreateClientInput, PartyRole }

/** 当事人草稿：名称来自项目名解析或手动添加，clientId 为 null = 本地还没档案 */
export interface ProjectPartyDraft {
  name: string
  clientId: number | null
  role: PartyRole
  /** 文书识别透传的主体信息（可空；提交时随 parties 下发，后端新建建档 / 命中只补空） */
  entityType?: 'natural' | 'legal' | 'non_legal_org'
  idNumber?: string
  address?: string
  legalRepresentative?: string
}

const ROWS: ReadonlyArray<{ side: 'PRINCIPAL' | 'OPPOSING'; label: string }> = [
  { side: 'PRINCIPAL', label: '我方' },
  { side: 'OPPOSING', label: '对方' },
]

const CHIP =
  'relative inline-flex items-center gap-1 rounded-tag border border-border-light bg-secondary px-1.5 py-[1px] text-micro'
const ADD_BUTTON = 'flex-none rounded-tag px-0.5 text-muted-foreground hover:bg-secondary-foreground/10 hover:text-foreground pointer-coarse:min-h-11 pointer-coarse:min-w-11 pointer-coarse:inline-flex pointer-coarse:items-center pointer-coarse:justify-center'
const REMOVE_BUTTON = 'flex-none rounded-tag p-[1px] text-muted-foreground hover:bg-secondary-foreground/10 hover:text-foreground pointer-coarse:grid pointer-coarse:min-h-11 pointer-coarse:min-w-11 pointer-coarse:place-items-center'
/** chip 里的身份下拉：比表单控件轻两档，别把 chip 撑成一格输入框 */
const ROLE_SELECT =
  'max-w-[86px] flex-none cursor-pointer appearance-none rounded-tag bg-transparent text-micro text-muted-foreground underline-offset-2 outline-none hover:text-foreground hover:underline focus-visible:text-foreground focus-visible:underline'

export function PartyChips({
  parties,
  cause,
  conflicts,
  onSearchCompany,
  onCreateClient,
  onClientCreated,
  selectedConflict,
  onSelectConflict,
  onRoleChange,
  onRemove,
  addSlot,
}: {
  parties: ProjectPartyDraft[]
  /** 解析出的案由；空串 = 词库里没匹配上（不硬切） */
  cause: string
  /** 按当事人名索引的利冲查询态；没有条目 = 没查过，不出徽标 */
  conflicts: Record<string, ConflictLookup>
  onSearchCompany?: (keyword: string) => Promise<CompanyHit[]>
  onCreateClient?: (input: CreateClientInput) => Promise<{ id: number; name: string }>
  onClientCreated?: (created: { name: string; id: number; partyName: string }) => void
  /**
   * 利冲详情正在看谁（详情开在对话框右侧栏，不在 chip 上浮窗）。
   * chip 区不认识「栏」长什么样：它只负责把「点的是谁」报上去。
   */
  selectedConflict?: string | null
  /** 点徽标 = 展开 / 收起（传 null 表示收起）。没接就不出可点的徽标 */
  onSelectConflict?: (name: string | null) => void
  /** 改法律地位：改完立刻按新立场重查利冲（结论是相对立场的，旧结论不能就近复用） */
  onRoleChange?: (name: string, role: PartyRole) => void
  /** 从本次立项里摘掉（客户档案不受影响；项目名里还写着就手动删一次，别再自动爬回来） */
  onRemove?: (name: string) => void
  /** 添加当事人的入口（`PartyPicker`）：以插槽传入，chip 区不认识它的契约 */
  addSlot?: ReactNode
}) {
  const [adding, setAdding] = useState<string | null>(null)

  return (
    <div className="flex flex-col gap-1.5">
      <span className="text-small font-[600] text-secondary-foreground">当事人</span>

      {ROWS.map((row) => {
        const list = parties.filter((p) => conflictSideOfRole(p.role) === row.side)
        if (list.length === 0) return null
        return (
          <div key={row.side} className="flex flex-wrap items-center gap-1.5">
            <span className="flex-none text-meta text-muted-foreground">{row.label}</span>
            {list.map((party) => {
              const lookup = conflicts[party.name]
              const canAdd = party.clientId == null && onCreateClient != null
              return (
                // chip 用 div（不是 span）：里面要挂建浮层与利冲面板，span 装 block 子元素是无效 HTML
                <div key={party.name} className={CHIP}>
                  <span className="min-w-0 truncate font-[560] text-secondary-foreground">{party.name}</span>

                  {/* 无原生箭头（appearance-none）：靠 title + hover 下划线告知可改 */}
                  {onRoleChange && (
                    <select
                      aria-label={`${party.name} 的身份`}
                      title="改法律地位：委托人 / 受益人 / 对方当事人（换身份会按新立场重查利冲）"
                      className={ROLE_SELECT}
                      value={party.role}
                      onChange={(e) => onRoleChange(party.name, e.target.value as PartyRole)}
                    >
                      {PARTY_ROLE_OPTIONS.map((option) => (
                        <option key={option.value} value={option.value}>
                          {option.label}
                        </option>
                      ))}
                    </select>
                  )}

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
                      active={selectedConflict === party.name}
                      onToggle={
                        onSelectConflict
                          ? () => onSelectConflict(selectedConflict === party.name ? null : party.name)
                          : undefined
                      }
                    />
                  )}

                  {onRemove && (
                    <button
                      type="button"
                      className={REMOVE_BUTTON}
                      aria-label={`移除当事人 ${party.name}`}
                      title="从本次立项里摘掉（客户档案不受影响）"
                      onClick={() => onRemove(party.name)}
                    >
                      <X className="size-2.5" />
                    </button>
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

      {addSlot}

      {cause && (
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="flex-none text-meta text-muted-foreground">案由</span>
          <span className={CHIP}>
            <span className="font-[560] text-secondary-foreground">{cause}</span>
            <span className="text-micro text-muted-foreground">属子项目</span>
          </span>
        </div>
      )}
    </div>
  )
}
