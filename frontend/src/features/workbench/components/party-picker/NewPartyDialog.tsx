import { useEffect, useState } from 'react'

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
export function NewPartyDialog({
  open,
  defaultName,
  defaultRole,
  onClose,
  onSubmit,
}: {
  open: boolean
  /** 打开时输入框里已有的名字：作为默认名称 */
  defaultName: string
  /** 打开时检索栏选的身份；弹窗里可以再改（委托人 / 受益人 / 对方当事人） */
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

  // 每次打开都以调用方给的名字为准（同一个人可能改完名字再来）
  useEffect(() => {
    if (!open) return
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
  }, [open, defaultName, defaultRole])

  const isNatural = clientType === 'natural'
  const isLegal = clientType === 'legal'
  const canSubmit = name.trim() !== '' && !recognizing && !(isLegal && legalRep.trim() === '')

  /** 识别结果只做预填：手选过类型之后证件不许再改它（营业执照 → 法人只兜默认） */
  function fillFromDoc(mapped: PartyFromIdDoc) {
    if (mapped.clientType && !typeTouched) setClientType(mapped.clientType)
    if (mapped.name) setName(mapped.name)
    if (mapped.idNumber) setIdNumber(mapped.idNumber)
    if (mapped.phone) setPhone(mapped.phone)
    if (mapped.legalRepresentative) setLegalRep(mapped.legalRepresentative)
    if (mapped.legalRepresentativeIdNumber) setLegalRepId(mapped.legalRepresentativeIdNumber)
    if (mapped.address) setAddress(mapped.address)
  }

  return (
    <Dialog open={open} onOpenChange={(v) => !v && onClose()}>
      <DialogContent className="sm:max-w-[560px]">
        <DialogHeader>
          <DialogTitle>新增当事人</DialogTitle>
          <DialogDescription>粘贴证件照片可自动填写；不同身份要填的字段不同，按下面来。</DialogDescription>
        </DialogHeader>

        {/* 类型放最前：先决定「加的是什么人」，下面的字段随之变化 */}
        <div className="flex items-center gap-2">
          <span className="flex-none text-[11.5px] text-muted-foreground">类型</span>
          <div role="group" aria-label="当事人类型" className="flex overflow-hidden rounded-md border border-border-light">
            {TYPE_OPTIONS.map((o) => (
              <button
                key={o.value}
                type="button"
                aria-pressed={clientType === o.value}
                onClick={() => {
                  setClientType(o.value)
                  setTypeTouched(true)
                }}
                className={
                  'h-7 px-2.5 text-[12px] transition-colors ' +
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
          <span className="flex-none text-[11.5px] text-muted-foreground">身份</span>
          <div role="group" aria-label="当事人身份" className="flex overflow-hidden rounded-md border border-border-light">
            {PARTY_ROLE_OPTIONS.map((o) => (
              <button
                key={o.value}
                type="button"
                aria-pressed={role === o.value}
                onClick={() => setRole(o.value)}
                className={
                  'h-7 px-2.5 text-[12px] transition-colors ' +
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
          listenPaste={open}
          onRecognized={fillFromDoc}
          onBusyChange={setRecognizing}
        />

        <div className="grid grid-cols-2 gap-3">
          <label className="col-span-2 flex flex-col gap-1">
            <span className="text-[11.5px] text-secondary-foreground">名称</span>
            <Input
              aria-label="当事人名称"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={isNatural ? '姓名' : '营业执照上的全称'}
              className="h-8 text-[13px]"
            />
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-[11.5px] text-secondary-foreground">{isNatural ? '身份证号' : '统一社会信用代码'}</span>
            <Input
              aria-label={isNatural ? '身份证号' : '统一社会信用代码'}
              value={idNumber}
              onChange={(e) => setIdNumber(e.target.value)}
              placeholder="可留空"
              className="h-8 text-[13px]"
            />
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-[11.5px] text-secondary-foreground">联系电话</span>
            <Input
              aria-label="联系电话"
              value={phone}
              onChange={(e) => setPhone(e.target.value)}
              placeholder="可留空"
              className="h-8 text-[13px]"
            />
          </label>

          {/* 自然人没有「法定代表人」这两栏：字段按类型给，不硬凑 */}
          {!isNatural && (
            <>
              <label className="flex flex-col gap-1">
                <span className="text-[11.5px] text-secondary-foreground">
                  {isLegal ? '法定代表人（必填）' : '负责人（可留空）'}
                </span>
                <Input
                  aria-label={isLegal ? '法定代表人' : '负责人'}
                  value={legalRep}
                  onChange={(e) => setLegalRep(e.target.value)}
                  placeholder={isLegal ? '法人建档必填' : '可留空'}
                  className="h-8 text-[13px]"
                />
              </label>
              <label className="flex flex-col gap-1">
                <span className="text-[11.5px] text-secondary-foreground">法定代表人身份证号</span>
                <Input
                  aria-label="法定代表人身份证号"
                  value={legalRepId}
                  onChange={(e) => setLegalRepId(e.target.value)}
                  placeholder="可留空"
                  className="h-8 text-[13px]"
                />
              </label>
            </>
          )}

          <label className={isNatural ? 'flex flex-col gap-1' : 'col-span-2 flex flex-col gap-1'}>
            <span className="text-[11.5px] text-secondary-foreground">{isNatural ? '住址' : '地址'}</span>
            <Input
              aria-label={isNatural ? '住址' : '地址'}
              value={address}
              onChange={(e) => setAddress(e.target.value)}
              placeholder="可留空"
              className="h-8 text-[13px]"
            />
          </label>
        </div>

        <DialogFooter>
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
                ...(legalRep.trim() ? { legalRepresentative: legalRep.trim() } : {}),
                ...(legalRepId.trim() ? { legalRepresentativeIdNumber: legalRepId.trim() } : {}),
                ...(idNumber.trim() ? { idNumber: idNumber.trim() } : {}),
                ...(phone.trim() ? { phone: phone.trim() } : {}),
                ...(address.trim() ? { address: address.trim() } : {}),
                role,
              })
            }
          >
            建档并添加
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
