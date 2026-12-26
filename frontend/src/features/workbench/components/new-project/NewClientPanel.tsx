import { useState } from 'react'
import { Loader2 } from 'lucide-react'

import { errMessage } from '@/lib/errors'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'

import type { PartyFromIdDoc } from '../../api'
import { IdentityDocDrop } from './IdentityDocDrop'

/**
 * 当事人法律地位（与后端 `PartyRole` 同一值域）。
 *
 * 注意：**利冲的「立场」不是这三档**——委托人 / 受益人都算我方，只有对方当事人单独一侧，
 * 换算的唯一实现在 `conflict-domain.conflictSideOfRole`。别在这里加「我方/对方」之类的
 * 二元字段，那会和后端 `ContractParty.save()` 的校正规则分叉。
 */
export type PartyRole = 'PRINCIPAL' | 'BENEFICIARY' | 'OPPOSING'

/** 企业搜索命中的一条，字段与后端 `EnterpriseCompanyCandidateOut` 同形 */
export interface CompanyHit {
  company_id: string
  company_name: string
  legal_person?: string
  status?: string
  phone?: string
}

/**
 * 建档入参：字段名与后端 `ClientIn` 对齐（`client_type` 取 natural / legal）。
 *
 * `role` 不是后端字段，是从 chip 所在那一行带下来的**当事人身份**。建档时后端要的
 * `is_our_client` 只能由它推出（调用方按 `role !== 'OPPOSING'` 换算，与 `ProjectEditForm`
 * 同一口径）：一律按「我方」建档，对方当事人就会被写成「本所客户」——`ContractParty.save()`
 * 又会按 `is_our_client` 反向校正当事人身份，利冲从此把这名对方当成老客户。
 *
 * `legal_representative` 对法人是**必填**：后端
 * `ClientMutationService._validate_create_data` 对 `client_type == legal` 且法代为空的载荷
 * 直接 400 `MISSING_LEGAL_REPRESENTATIVE`。面板里不填就不让点「建档」，不把 400 丢给律师。
 */
export interface CreateClientInput {
  name: string
  /** 与后端 `Client.client_type` 同一值域：`non_legal_org` 只从「新增当事人」弹窗来 */
  client_type: 'natural' | 'legal' | 'non_legal_org'
  phone: string
  /** 法人必填；自然人留空（字段不出现） */
  legal_representative?: string
  /** 法定代表人身份证号：可空，与法人档案一起落库 */
  legal_representative_id_number?: string
  /** 身份证号 / 统一社会信用代码（可空） */
  id_number?: string
  /** 住址 / 注册地址（可空） */
  address?: string
  role: PartyRole
}

/**
 * 建档浮层（挂在 chip 里，绝对定位）。
 *
 * ═══ 名称从哪来 ═══
 * 自然人一律**取项目名那一段**（不可改）：建档后当事人名与项目名里写的名字必须一致，
 * 否则解析出来的 chip 与库里的客户对不上（下次打开又变回「未建档」）。
 * 法人取**营业执照识别结果 / 选中的企业**——公司全称本来就该以证件为准。
 *
 * ═══ 主路径是「贴一张证件」 ═══
 * 身份证 → 证件号 / 电话 / 住址；营业执照 → 名称 / 信用代码 / 法定代表人 / 地址。
 * 识别只做预填，字段可改，提交前以表单里看到的值为准；识别失败在证件区显示原因，
 * 可以继续手填（建档不是必须走识别）。
 */
export function NewClientPanel({
  partyName,
  role,
  onSearchCompany,
  onCreateClient,
  onCreated,
  onClose,
}: {
  partyName: string
  /** 这个 chip 站哪一边：建档时据此定 `is_our_client`（见 `CreateClientInput`） */
  role: PartyRole
  onSearchCompany?: (keyword: string) => Promise<CompanyHit[]>
  onCreateClient: (input: CreateClientInput) => Promise<{ id: number; name: string }>
  onCreated: (created: { name: string; id: number }) => void
  onClose: () => void
}) {
  const [kind, setKind] = useState<'natural' | 'legal'>('natural')
  /** 用户手动点过类型就不再让证件改它（营业执照不该冲掉人选的「自然人」） */
  const [kindTouched, setKindTouched] = useState(false)
  const [name, setName] = useState('')
  const [idNumber, setIdNumber] = useState('')
  const [phone, setPhone] = useState('')
  const [legalRep, setLegalRep] = useState('')
  const [address, setAddress] = useState('')
  const [keyword, setKeyword] = useState(partyName)
  const [hits, setHits] = useState<CompanyHit[] | null>(null)
  const [picked, setPicked] = useState<CompanyHit | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const isLegal = kind === 'legal'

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

  /** 选中一条企业：名称/电话/法代按企业档案回填，其余字段（信用代码/地址）留给识别或手填 */
  function pick(hit: CompanyHit) {
    setPicked(hit)
    setName(hit.company_name)
    if (hit.phone) setPhone(hit.phone)
    if (hit.legal_person) setLegalRep(hit.legal_person)
  }

  /** 识别结果 → 表单：只覆盖识别出值的格子，不清空人已经填的内容 */
  function fillFromDoc(mapped: PartyFromIdDoc) {
    if (mapped.clientType && !kindTouched) setKind(mapped.clientType)
    if (mapped.clientType === 'legal' && mapped.name) setName(mapped.name)
    if (mapped.idNumber) setIdNumber(mapped.idNumber)
    if (mapped.phone) setPhone(mapped.phone)
    if (mapped.legalRepresentative) setLegalRep(mapped.legalRepresentative)
    if (mapped.address) setAddress(mapped.address)
  }

  /** 自然人用项目名那一段（不可改），法人才看输入框 */
  const effectiveName = isLegal ? name.trim() : partyName.trim()
  const canCreate = !busy && effectiveName !== '' && (!isLegal || legalRep.trim() !== '')

  async function create() {
    if (!canCreate) return
    const input: CreateClientInput = isLegal
      ? {
          name: effectiveName,
          client_type: 'legal',
          phone: phone.trim(),
          legal_representative: legalRep.trim(),
          ...(idNumber.trim() ? { id_number: idNumber.trim() } : {}),
          ...(address.trim() ? { address: address.trim() } : {}),
          role,
        }
      : {
          name: effectiveName,
          client_type: 'natural',
          phone: phone.trim(),
          ...(idNumber.trim() ? { id_number: idNumber.trim() } : {}),
          ...(address.trim() ? { address: address.trim() } : {}),
          role,
        }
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
    <div className="absolute top-[calc(100%+4px)] left-0 z-50 w-[340px] max-w-[80vw] rounded-card border border-border bg-popover p-2.5 text-left shadow-md">
      <div className="flex items-center justify-between gap-2">
        <span className="text-meta font-[620] text-foreground">给「{partyName}」建档</span>
        <button type="button" className="text-micro text-muted-foreground hover:text-foreground pointer-coarse:min-h-11 pointer-coarse:px-2" onClick={onClose}>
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
            onClick={() => {
              setKind(tab.value)
              setKindTouched(true)
            }}
            className={cn(
              'rounded-tag border px-1.5 py-[1px] text-micro pointer-coarse:min-h-11 pointer-coarse:px-2.5',
              kind === tab.value
                ? 'border-foreground/40 bg-secondary font-[620] text-foreground'
                : 'border-border text-muted-foreground hover:border-foreground/25',
            )}
          >
            {tab.label}
          </button>
        ))}
      </div>

      <div className="mt-1.5">
        <IdentityDocDrop
          hint={isLegal ? '按 Ctrl/⌘+V 粘贴营业执照照片，自动填名称/法代' : '按 Ctrl/⌘+V 粘贴身份证照片，自动填证件号/住址'}
          onRecognized={fillFromDoc}
        />
      </div>

      {isLegal ? (
        <div className="mt-1.5 flex flex-col gap-1">
          <div className="flex gap-1">
            <Input
              className="h-8 text-small"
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
              className="h-8 flex-none text-meta"
              disabled={!onSearchCompany || busy || !keyword.trim()}
              onClick={() => void search()}
            >
              {busy ? <Loader2 className="size-3 animate-spin" /> : '查企业'}
            </Button>
          </div>
          {hits != null && hits.length === 0 && (
            <span className="text-micro text-muted-foreground">没搜到企业；名称可直接按项目名建</span>
          )}
          {hits != null && hits.length > 0 && (
            <div className="flex max-h-[110px] flex-col overflow-y-auto">
              {hits.map((hit) => (
                <button
                  key={hit.company_id}
                  type="button"
                  aria-pressed={picked?.company_id === hit.company_id}
                  onClick={() => pick(hit)}
                  className={cn(
                    'flex flex-col rounded-tag px-1.5 py-1 text-left text-meta',
                    picked?.company_id === hit.company_id ? 'bg-secondary text-foreground' : 'hover:bg-secondary/70',
                  )}
                >
                  <span className="truncate font-[560]">{hit.company_name}</span>
                  {(hit.legal_person || hit.status) && (
                    <span className="truncate text-micro text-muted-foreground">
                      {[hit.legal_person, hit.status].filter(Boolean).join(' · ')}
                    </span>
                  )}
                </button>
              ))}
            </div>
          )}
        </div>
      ) : (
        <span className="mt-1.5 block text-micro text-muted-foreground">
          名称取项目名里的这一段，改名请改项目名
        </span>
      )}

      <div className="mt-1.5 flex flex-col gap-1">
        {isLegal ? (
          <Input
            className="h-8 text-small"
            value={name}
            placeholder="营业执照上的全称"
            aria-label="名称"
            onChange={(e) => setName(e.target.value)}
          />
        ) : (
          <Input className="h-8 text-small" value={partyName} readOnly aria-label="当事人名称" />
        )}
        <Input
          className="h-8 text-small"
          value={idNumber}
          placeholder={isLegal ? '统一社会信用代码（可空）' : '身份证号（可空）'}
          aria-label={isLegal ? '统一社会信用代码' : '身份证号'}
          onChange={(e) => setIdNumber(e.target.value)}
        />
        <div className="flex gap-1">
          <Input
            className="h-8 text-small"
            value={phone}
            placeholder="电话（可空）"
            aria-label="联系电话"
            onChange={(e) => setPhone(e.target.value)}
          />
          {/* 自然人没有「法定代表人」这一栏：后端只对 legal 强制，别把无关格子摆在自然人面前 */}
          {isLegal && (
            <Input
              className="h-8 text-small"
              value={legalRep}
              placeholder="法定代表人（必填）"
              aria-label="法定代表人"
              onChange={(e) => setLegalRep(e.target.value)}
            />
          )}
        </div>
        <Input
          className="h-8 text-small"
          value={address}
          placeholder={isLegal ? '地址（可空）' : '住址（可空）'}
          aria-label={isLegal ? '地址' : '住址'}
          onChange={(e) => setAddress(e.target.value)}
        />
      </div>

      {error && <p className="mt-1 text-micro leading-[1.5] text-status-yellow-fg">{error}</p>}

      <div className="mt-1.5 flex justify-end">
        <Button type="button" size="sm" className="h-7 text-meta pointer-coarse:h-11" disabled={!canCreate} onClick={() => void create()}>
          {busy ? <Loader2 className="size-3 animate-spin" /> : null}
          建档
        </Button>
      </div>
    </div>
  )
}
