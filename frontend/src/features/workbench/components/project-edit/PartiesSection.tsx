import { Loader2, X } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { PartyLink } from '@/features/party'

import { PARTY_ROLE_OPTIONS } from '../../contract-enums'
import type { ClientPrefill, PartyClientHit } from '../../api'
import type { ContractParty } from '../../types'
import { ConflictBadge, type ConflictLookup } from '../ConflictPanel'
import type { PartyClientType } from '../party-picker/NewPartyDialog'
import { PartyPicker } from '../party-picker/PartyPicker'

/**
 * 项目编辑页的「当事人」区：增 / 删 / 改身份，每行带利冲预查徽标。
 *
 * ═══ 为什么这里的改动**即时生效**，不像上面那些字段等「保存」 ═══
 * 合同当事人的写接口是独立资源（`POST/DELETE /contracts/{id}/parties`，见
 * `api/party.ts` 的注释：`ContractUpdate.parties` 后端根本没消费）。要把它塞进
 * 「差异一次提交」，就得在保存时串一串（建档 → 挂接 → 摘除），中途失败会留下
 * 半截状态、重试还会重复建档。改成「点一下发一次、成功即回读」：
 * 每一步都有明确的成功/失败反馈，服务端始终是唯一真相。代价是「取消」不会撤销
 * 当事人改动——所以区头上写着「即时生效」。
 *
 * ═══ 版式只有两级 ═══
 * 一行一个当事人：名字 + 利冲徽标在左，身份与移除在右；添加只有一个搜索框，
 * 身份选择收在它的下拉里。之前「行上一个身份下拉 + 添加行又一个身份下拉」并列，
 * 两个一模一样的控件挨着，谁管谁都看不出来。
 */
export function PartiesSection({
  parties,
  busy,
  conflicts,
  onAdd,
  onAddFromCompany,
  onAddManual,
  onRemove,
  onRoleChange,
  onRetryConflict,
}: {
  /** 合同现有当事人（服务端数据，改完由上层 refetch 回读） */
  parties: ContractParty[]
  /** 有请求在飞：整块控件禁用，避免连点出重复当事人 */
  busy: boolean
  /** 按当事人名索引的利冲查询态（`use-party-conflicts` 提供；没有条目 = 还没查） */
  conflicts: Record<string, ConflictLookup>
  onAdd: (hit: PartyClientHit, role: string) => void
  onAddFromCompany: (input: {
    prefill: ClientPrefill
    existingClientId: number | null
    companyName: string
    role: string
  }) => void
  onAddManual: (input: {
    name: string
    clientType: PartyClientType
    legalRepresentative?: string
    idNumber?: string
    address?: string
    role: string
  }) => void
  onRemove: (clientId: number) => void
  onRoleChange: (clientId: number, role: string) => void
  onRetryConflict: (name: string, role: string) => void
}) {
  return (
    <section className="flex flex-col gap-2.5 border-b border-border-light pb-5">
      <div className="flex items-baseline gap-2">
        <h2 className="text-[13px] font-[650]">当事人</h2>
        <span className="text-[11px] text-muted-foreground/80">即时生效</span>
        {busy && <Loader2 className="size-3 animate-spin text-muted-foreground" aria-hidden />}
      </div>

      {parties.length === 0 ? (
        <p className="text-[11.5px] text-muted-foreground">还没有当事人</p>
      ) : (
        <ul className="flex flex-col">
          {parties.map((party) => {
            const name = party.client_detail?.name || `客户 #${party.client_id}`
            const isOur = party.client_detail?.is_our_client !== false
            const lookup = conflicts[name]
            return (
              <li
                key={party.client_id}
                className="flex items-center gap-2 border-b border-border-light py-1.5 last:border-b-0"
              >
                {/* 名字是当事人 360 的唯一入口（新窗口打开：本区「即时生效」，同页其它
                    字段却等「保存」，带走在途编辑会丢）。`client_detail` 缺 id 时
                    PartyLink 自己退化成纯文本，不再拼 /parties/undefined。 */}
                <PartyLink
                  id={party.client_detail?.id}
                  name={name}
                  className="min-w-0 shrink truncate"
                />
                {lookup && (
                  <ConflictBadge name={name} lookup={lookup} onRetry={() => onRetryConflict(name, party.role)} />
                )}
                <span className="ml-auto flex flex-none items-center gap-1">
                  <select
                    aria-label={`${name} 的身份`}
                    className={rowSelectCls}
                    value={party.role}
                    disabled={busy}
                    onChange={(e) => onRoleChange(party.client_id, e.target.value)}
                  >
                    {PARTY_ROLE_OPTIONS.map((o) => (
                      <option key={o.value} value={o.value} disabled={o.value !== 'OPPOSING' && !isOur}>
                        {o.label}
                      </option>
                    ))}
                  </select>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-xs"
                    aria-label={`移除当事人 ${name}`}
                    title="从本项目摘除（客户档案不受影响）"
                    disabled={busy}
                    className="text-muted-foreground/60 hover:text-foreground"
                    onClick={() => onRemove(party.client_id)}
                  >
                    <X className="size-3.5" />
                  </Button>
                </span>
              </li>
            )
          })}
        </ul>
      )}

      <PartyPicker
        excludeIds={new Set(parties.map((p) => p.client_id))}
        disabled={busy}
        placeholder={parties.length > 0 ? '继续添加已有客户…' : '搜索已有客户'}
        onPick={onAdd}
        onAddFromCompany={onAddFromCompany}
        onCreateManual={onAddManual}
      />
    </section>
  )
}

/** 行内身份：比表单控件轻一档（h-7 + 细边），不和下面的输入框抢视觉 */
const rowSelectCls =
  'h-7 flex-none rounded-md border border-border-light bg-transparent px-1.5 text-[11.5px] text-secondary-foreground outline-none hover:border-border focus-visible:border-ring disabled:opacity-55'
