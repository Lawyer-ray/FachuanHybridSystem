import { useEffect, useRef, useState } from 'react'

import { IdentityDocScan } from '@/components/shared/IdentityDocScan'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { cn } from '@/lib/utils'
import type { PartyFromIdDoc } from '@/lib/identity-doc'

import { PARTY_ROLE_OPTIONS } from '../../contract-enums'
import { guessClientType } from './party-client-type'

/** 后端 `Client.client_type`：自然人 / 法人（`legal`）/ 非法人组织 */
export type PartyClientType = 'natural' | 'legal' | 'non_legal_org'

const TYPE_OPTIONS: ReadonlyArray<{ value: PartyClientType; label: string }> = [
  { value: 'natural', label: '自然人' },
  { value: 'legal', label: '法人' },
  { value: 'non_legal_org', label: '非法人组织' },
]

/**
 * 新增当事人：先选类型，再按类型给**对应的字段**（自然人不问法定代表人，法人必须填）。
 *
 * | 类型 | 要填的字段 |
 * |---|---|
 * | 自然人 | 名称、身份证号、住址 |
 * | 法人 | 名称、统一社会信用代码、**法定代表人（后端强制）**、地址 |
 * | 非法人组织 | 名称、统一社会信用代码、负责人（可留空）、地址 |
 *
 * 主路径是「**粘贴一张证件照片**」——那块 UI 与当事人库的建档弹窗**共用**
 * `components/shared/IdentityDocScan`（粘贴 / 拖入 / 选图三条入口、超时文案、掐掉在途请求
 * 都在那一个文件里维护）。识别只做预填，字段可改，提交前以表单里看到的值为准。
 *
 * 本组件**不发建档请求**：`onSubmit` 由调用方接线（项目编辑页/新建项目对话框要顺手把
 * 新人挂到项目名册上），所以这里只负责表单与本地校验。
 */
export function NewPartyForm({
  variant = 'inline',
  defaultName,
  defaultRole,
  onClose,
  onSubmit,
}: {
  /** `inline`：就地在「添加当事人」那一行下面展开；`dialog`：独立弹窗（项目编辑页那种场景） */
  variant?: 'inline' | 'dialog'
  /** 打开时输入框里已有的名字：作为默认名称 */
  defaultName: string
  /** 打开时检索栏选的身份；表单里可以再改（委托人 / 受益人 / 对方当事人） */
  defaultRole: string
  onClose: () => void
  onSubmit: (input: {
    name: string
    clientType: PartyClientType
    legalRepresentative?: string
    legalRepresentativeIdNumber?: string
    idNumber?: string
    phone?: string
    address?: string
    role: string
  }) => void
}) {
  const [clientType, setClientType] = useState<PartyClientType>(guessClientType(defaultName))
  const [typeTouched, setTypeTouched] = useState(false)
  const [role, setRole] = useState(defaultRole)
  const [name, setName] = useState(defaultName)
  const [idNumber, setIdNumber] = useState('')
  const [phone, setPhone] = useState('')
  const [legalRep, setLegalRep] = useState('')
  const [legalRepId, setLegalRepId] = useState('')
  const [address, setAddress] = useState('')
  /** 「识别中」由共用面板回报：在途时不许提交（否则证件还没读完就建了档） */
  const [recognizing, setRecognizing] = useState(false)

  /** 上次整表重置时的 `defaultName`（null = 首次挂载，还没重置过） */
  const lastDefaultName = useRef<string | null>(null)
  // 只在首次挂载 / 换人（defaultName 变了）时整表重置，以调用方给的名字为准；
  // 仅 defaultRole 变了只换身份，不把已经填好的证件号、地址、电话抹掉
  useEffect(() => {
    if (lastDefaultName.current === defaultName) {
      setRole(defaultRole)
      return
    }
    lastDefaultName.current = defaultName
    setClientType(guessClientType(defaultName))
    setTypeTouched(false)
    setRole(defaultRole)
    setName(defaultName)
    setIdNumber('')
    setPhone('')
    setLegalRep('')
    setLegalRepId('')
    setAddress('')
    // 上一次识别可能还在飞（关窗时会被 abort）：重开时必须把「识别中」归零，
    // 否则 canSubmit 恒为 false，「建档并添加」永远灰着
    setRecognizing(false)
  }, [defaultName, defaultRole])

  const isNatural = clientType === 'natural'
  const isLegal = clientType === 'legal'
  const canSubmit = name.trim() !== '' && !recognizing && !(isLegal && legalRep.trim() === '')

  /** 换类型时清掉语义随类型变化的字段：证件号（身份证号 ↔ 信用代码）与自然人没有的法代 */
  function changeClientType(next: PartyClientType) {
    if (next !== clientType) {
      if ((next === 'natural') !== isNatural) setIdNumber('')
      if (next === 'natural') {
        setLegalRep('')
        setLegalRepId('')
      }
    }
    setClientType(next)
  }

  /** 识别结果只做预填：手选过类型之后证件不许再改它（营业执照 → 法人只兜默认） */
  function fillFromDoc(mapped: PartyFromIdDoc) {
    if (mapped.clientType && !typeTouched) changeClientType(mapped.clientType)
    if (mapped.name) setName(mapped.name)
    if (mapped.idNumber) setIdNumber(mapped.idNumber)
    if (mapped.phone) setPhone(mapped.phone)
    if (mapped.legalRepresentative) setLegalRep(mapped.legalRepresentative)
    if (mapped.legalRepresentativeIdNumber) setLegalRepId(mapped.legalRepresentativeIdNumber)
    if (mapped.address) setAddress(mapped.address)
  }

  const inDialog = variant === 'dialog'

  const buttons = (
    <>
      <Button type="button" variant="outline" onClick={onClose}>
        取消
      </Button>
      <Button
        type="button"
        disabled={!canSubmit}
        onClick={() =>
          onSubmit({
            name: name.trim(),
            clientType,
            ...(!isNatural && legalRep.trim() ? { legalRepresentative: legalRep.trim() } : {}),
            ...(!isNatural && legalRepId.trim() ? { legalRepresentativeIdNumber: legalRepId.trim() } : {}),
            ...(idNumber.trim() ? { idNumber: idNumber.trim() } : {}),
            ...(phone.trim() ? { phone: phone.trim() } : {}),
            ...(address.trim() ? { address: address.trim() } : {}),
            role,
          })
        }
      >
        建档并添加
      </Button>
    </>
  )

  return (
    <div className={cn('flex flex-col', inDialog ? 'gap-4' : 'gap-3 rounded-card border border-border bg-card p-3.5')}>
      {inDialog ? (
        <DialogHeader>
          <DialogTitle>新增当事人</DialogTitle>
          <DialogDescription>粘贴证件照片可自动填写；不同身份要填的字段不同，按下面来。</DialogDescription>
        </DialogHeader>
      ) : (
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <h3 className="text-lead">新增当事人</h3>
            <p className="mt-0.5 text-small leading-[1.6] text-muted-foreground">
              粘贴证件照片可自动填写；不同身份要填的字段不同，按下面来。
            </p>
          </div>
          <Button type="button" variant="ghost" size="sm" onClick={onClose}>
            收起
          </Button>
        </div>
      )}

        {/* 类型放最前：先决定「加的是什么人」，下面的字段随之变化 */}
        <div className="flex items-center gap-2">
          <span className="flex-none text-meta text-muted-foreground">类型</span>
          <div role="group" aria-label="当事人类型" className="flex overflow-hidden rounded-card border border-border-light">
            {TYPE_OPTIONS.map((o) => (
              <button
                key={o.value}
                type="button"
                aria-pressed={clientType === o.value}
                onClick={() => {
                  changeClientType(o.value)
                  setTypeTouched(true)
                }}
                className={
                  'h-7 px-2.5 text-small transition-colors pointer-coarse:h-11 pointer-coarse:px-3 ' +
                  (clientType === o.value
                    ? 'bg-secondary font-[600] text-foreground'
                    : 'text-muted-foreground hover:bg-secondary/60')
                }
              >
                {o.label}
              </button>
            ))}
          </div>
        </div>

        {/* 委托相关身份：同一批当事人里要分得出谁委托、谁受益、谁是对手方 */}
        <div className="flex items-center gap-2">
          <span className="flex-none text-meta text-muted-foreground">身份</span>
          <div role="group" aria-label="当事人身份" className="flex overflow-hidden rounded-card border border-border-light">
            {PARTY_ROLE_OPTIONS.map((o) => (
              <button
                key={o.value}
                type="button"
                aria-pressed={role === o.value}
                onClick={() => setRole(o.value)}
                className={
                  'h-7 px-2.5 text-small transition-colors pointer-coarse:h-11 pointer-coarse:px-3 ' +
                  (role === o.value
                    ? 'bg-secondary font-[600] text-foreground'
                    : 'text-muted-foreground hover:bg-secondary/60')
                }
              >
                {o.label}
              </button>
            ))}
          </div>
        </div>

        <IdentityDocScan
          hint={isNatural ? '按 Ctrl/⌘+V 粘贴身份证照片' : '按 Ctrl/⌘+V 粘贴营业执照照片'}
          listenPaste
          onRecognized={fillFromDoc}
          onBusyChange={setRecognizing}
        />

        <div className="grid grid-cols-2 gap-3">
          <label className="col-span-2 flex flex-col gap-1">
            <span className="text-meta text-secondary-foreground">名称</span>
            <Input
              aria-label="当事人名称"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={isNatural ? '姓名' : '营业执照上的全称'}
              className="h-8 text-body"
            />
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-meta text-secondary-foreground">{isNatural ? '身份证号' : '统一社会信用代码'}</span>
            <Input
              aria-label={isNatural ? '身份证号' : '统一社会信用代码'}
              value={idNumber}
              onChange={(e) => setIdNumber(e.target.value)}
              placeholder="可留空"
              className="h-8 text-body"
            />
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-meta text-secondary-foreground">联系电话</span>
            <Input
              aria-label="联系电话"
              value={phone}
              onChange={(e) => setPhone(e.target.value)}
              placeholder="可留空"
              className="h-8 text-body"
            />
          </label>

          {/* 自然人没有「法定代表人」这两栏：字段按类型给，不硬凑 */}
          {!isNatural && (
            <>
              <label className="flex flex-col gap-1">
                <span className="text-meta text-secondary-foreground">
                  {isLegal ? '法定代表人（必填）' : '负责人（可留空）'}
                </span>
                <Input
                  aria-label={isLegal ? '法定代表人' : '负责人'}
                  value={legalRep}
                  onChange={(e) => setLegalRep(e.target.value)}
                  placeholder={isLegal ? '法人建档必填' : '可留空'}
                  className="h-8 text-body"
                />
              </label>
              <label className="flex flex-col gap-1">
                <span className="text-meta text-secondary-foreground">法定代表人身份证号</span>
                <Input
                  aria-label="法定代表人身份证号"
                  value={legalRepId}
                  onChange={(e) => setLegalRepId(e.target.value)}
                  placeholder="可留空"
                  className="h-8 text-body"
                />
              </label>
            </>
          )}

          <label className={isNatural ? 'flex flex-col gap-1' : 'col-span-2 flex flex-col gap-1'}>
            <span className="text-meta text-secondary-foreground">{isNatural ? '住址' : '地址'}</span>
            <Input
              aria-label={isNatural ? '住址' : '地址'}
              value={address}
              onChange={(e) => setAddress(e.target.value)}
              placeholder="可留空"
              className="h-8 text-body"
            />
          </label>
        </div>

        {inDialog ? <DialogFooter>{buttons}</DialogFooter> : <div className="flex justify-end gap-2">{buttons}</div>}
    </div>
  )
}

/**
 * 独立弹窗形态：只给**没有浮层父级**的场景用（项目编辑页的当事人区）。
 * 新建项目对话框里必须用 `NewPartyForm` 就地展开——弹窗叠在新建项目窗上，
 * 底层表单被压暗、律师看不清自己是在给哪个项目加当事人。
 */
export function NewPartyDialog({
  open,
  defaultName,
  defaultRole,
  onClose,
  onSubmit,
}: {
  open: boolean
  defaultName: string
  defaultRole: string
  onClose: () => void
  onSubmit: Parameters<typeof NewPartyForm>[0]['onSubmit']
}) {
  return (
    <Dialog open={open} onOpenChange={(v) => !v && onClose()}>
      <DialogContent className="sm:max-w-[560px]">
        {open ? (
          <NewPartyForm
            variant="dialog"
            defaultName={defaultName}
            defaultRole={defaultRole}
            onClose={onClose}
            onSubmit={onSubmit}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  )
}
