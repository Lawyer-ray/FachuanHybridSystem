import { useCallback, useEffect, useRef, useState } from 'react'
import { FileImage, LoaderCircle, Upload } from 'lucide-react'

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
import { errMessage } from '@/lib/errors'

import {
  partyFromIdDoc,
  recognizeIdentityDoc,
  type IdentityRecognizeResult,
  type PartyFromIdDoc,
} from '../../api'
import { PARTY_ROLE_OPTIONS } from '../../contract-enums'
import { guessClientType } from './party-client-type'

/** 后端 `Client.client_type`：自然人 / 法人（`legal`）/ 非法人组织 */
export type PartyClientType = 'natural' | 'legal' | 'non_legal_org'

const TYPE_OPTIONS: ReadonlyArray<{ value: PartyClientType; label: string }> = [
  { value: 'natural', label: '自然人' },
  { value: 'legal', label: '法人' },
  { value: 'non_legal_org', label: '非法人组织' },
]

/** 识别结果里有没有能填进表单的值：`success` ≠ 「填得进去」（只剩到期日的证件也是 success） */
function hasFillableField(result: IdentityRecognizeResult): boolean {
  const m = partyFromIdDoc(result)
  return Boolean(m.name || m.idNumber || m.legalRepresentative || m.phone || m.address)
}

const DOC_TYPE_LABEL: Record<string, string> = {
  id_card: '身份证',
  passport: '护照',
  hk_macao_permit: '港澳通行证',
  residence_permit: '居住证',
  household_register: '户口本',
  business_license: '营业执照',
  legal_rep_id_card: '法定代表人身份证',
}

/**
 * 新增当事人：先选类型，再按类型给**对应的字段**（自然人不问法定代表人，法人必须填）。
 *
 * | 类型 | 要填的字段 |
 * |---|---|
 * | 自然人 | 名称、身份证号、住址 |
 * | 法人 | 名称、统一社会信用代码、**法定代表人（后端强制）**、地址 |
 * | 非法人组织 | 名称、统一社会信用代码、负责人（可留空）、地址 |
 *
 * 主路径仍是「**粘贴一张证件照片**」：身份证 → 自然人 + 姓名/证件号/住址；
 * 营业执照 → 法人 + 名称/信用代码/法定代表人/地址。识别只做预填，字段可改，
 * 提交前以表单里看到的值为准。识别走 Django admin 的同一个端点
 * （`api/client-identity.ts`）。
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
  const [recognizing, setRecognizing] = useState(false)
  const [preview, setPreview] = useState<string | null>(null)
  const previewUrlRef = useRef<string | null>(null)
  /** 在途识别请求：换图 / 关窗要能把它掐掉（见 recognize 里的注释） */
  const recognizeAbortRef = useRef<AbortController | null>(null)
  const [recognized, setRecognized] = useState<IdentityRecognizeResult | null>(null)
  const [error, setError] = useState('')
  const fileRef = useRef<HTMLInputElement>(null)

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
    setPreview(null)
    setRecognized(null)
    setError('')
    // 上一次识别可能还在飞（关窗时会被 abort）：重开时必须把「识别中」归零，
    // 否则 canSubmit 恒为 false，「建档并添加」永远灰着
    setRecognizing(false)
  }, [open, defaultName, defaultRole])

  const isNatural = clientType === 'natural'
  const isLegal = clientType === 'legal'
  const canSubmit = name.trim() !== '' && !recognizing && !(isLegal && legalRep.trim() === '')

  const recognize = useCallback(
    async (file: File | Blob) => {
      // 连贴两张 / 换图时作废上一张：否则先发的那次晚回来会覆盖后一张的结果
      recognizeAbortRef.current?.abort()
      const controller = new AbortController()
      recognizeAbortRef.current = controller
      setRecognizing(true)
      setError('')
      setRecognized(null)
      try {
        const result = await recognizeIdentityDoc(file, { signal: controller.signal })
        setRecognized(result)
        if (!result.success) {
          setError(result.error || '这张图没认出来，可以手填，或换一张更清楚的')
          return
        }
        const mapped: PartyFromIdDoc = partyFromIdDoc(result)
        // 类型只在用户没手动选过时才跟着证件走（营业执照 → 法人，身份证 → 自然人）
        if (mapped.clientType && !typeTouched) setClientType(mapped.clientType)
        if (mapped.name) setName(mapped.name)
        if (mapped.idNumber) setIdNumber(mapped.idNumber)
        if (mapped.phone) setPhone(mapped.phone)
        if (mapped.legalRepresentative) setLegalRep(mapped.legalRepresentative)
        if (mapped.legalRepresentativeIdNumber) setLegalRepId(mapped.legalRepresentativeIdNumber)
        if (mapped.address) setAddress(mapped.address)
      } catch (e) {
        // 自己掐掉的不算失败（换图 / 关窗），别在预览图下糊一行红字
        if (controller.signal.aborted) return
        setError(
          errMessage(
            e,
            '证件识别没成功，可以手填',
            // 云端 OCR 排队超时：说清楚「还能怎么办」，不要只说「请稍后重试」
            '识别用时过长已中断：可以先手填，或换一张更清晰的照片再识别一次',
          ),
        )
      } finally {
        // 只认「最后一次请求」的收尾：早先那次的 finally 晚到会把新一轮的「识别中」关掉
        if (recognizeAbortRef.current === controller) {
          recognizeAbortRef.current = null
          setRecognizing(false)
        }
      }
    },
    [typeTouched],
  )

  const takeFile = useCallback(
    (file: File | Blob) => {
      // 换图时把上一张的 object URL 释放掉（不释放会一直占着内存）
      if (previewUrlRef.current) URL.revokeObjectURL(previewUrlRef.current)
      let url: string | null = null
      try {
        url = URL.createObjectURL(file)
      } catch {
        // jsdom / 老浏览器没有 createObjectURL：预览图不是必需品，留空即可
      }
      previewUrlRef.current = url
      setPreview(url)
      void recognize(file)
    },
    [recognize],
  )

  // 关弹窗时释放预览图
  useEffect(
    () => () => {
      recognizeAbortRef.current?.abort()
      if (previewUrlRef.current) URL.revokeObjectURL(previewUrlRef.current)
    },
    [],
  )

  // 关弹窗时掐掉在途识别：后端那份识别要跑几十秒，用户已经放弃等待了就别再占着连接
  useEffect(() => {
    if (open) return
    recognizeAbortRef.current?.abort()
  }, [open])

  // 弹窗打开时接住整页的粘贴事件：律师手上就是一张截图/照片，Ctrl+V 最省事
  useEffect(() => {
    if (!open) return
    const onPaste = (e: ClipboardEvent) => {
      const item = Array.from(e.clipboardData?.items ?? []).find((i) => i.type.startsWith('image/'))
      const file = item?.getAsFile()
      if (!file) return
      e.preventDefault()
      takeFile(file)
    }
    document.addEventListener('paste', onPaste)
    return () => document.removeEventListener('paste', onPaste)
  }, [open, takeFile])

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

        <div
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            e.preventDefault()
            const file = e.dataTransfer.files?.[0]
            if (file) takeFile(file)
          }}
          className="flex items-center gap-3 rounded-lg border border-dashed border-border bg-secondary/30 p-3"
        >
          {preview ? (
            <img src={preview} alt="证件预览" className="size-16 flex-none rounded object-cover" />
          ) : (
            <span className="grid size-16 flex-none place-items-center rounded bg-secondary">
              <FileImage className="size-6 text-muted-foreground" />
            </span>
          )}
          <div className="min-w-0 flex-1">
            {recognizing ? (
              <p className="flex items-center gap-1.5 text-[12px] text-muted-foreground">
                <LoaderCircle className="size-3.5 animate-spin" /> 识别中…（云端 OCR 通常 10–80 秒，别关弹窗）
              </p>
            ) : recognized?.success && !hasFillableField(recognized) ? (
              // 认出了证件类型但没读出能填的字段：直说，否则人对着空表单以为功能坏了
              <p className="text-[12px] text-status-red">
                认出是{DOC_TYPE_LABEL[recognized.doc_type] ?? recognized.doc_type}，但没读出能填的字段。
                换一张更清晰的，或直接手填。
              </p>
            ) : recognized?.success ? (
              <p className="text-[12px] text-foreground">
                已识别：{DOC_TYPE_LABEL[recognized.doc_type] ?? recognized.doc_type}
                {recognized.confidence > 0 && (
                  <span className="ml-1 text-muted-foreground">置信度 {Math.round(recognized.confidence * 100)}%</span>
                )}
              </p>
            ) : (
              <p className="text-[12px] text-muted-foreground">
                {isNatural ? '按 Ctrl/⌘+V 粘贴身份证照片' : '按 Ctrl/⌘+V 粘贴营业执照照片'}
              </p>
            )}
            {error && <p className="mt-1 text-[11px] leading-[1.5] text-status-red">{error}</p>}
            <div className="mt-1.5 flex items-center gap-2">
              <Button
                type="button"
                size="sm"
                variant="outline"
                className="h-7 gap-1 px-2 text-[12px]"
                onClick={() => fileRef.current?.click()}
              >
                <Upload className="size-3" />
                {preview ? '换一张' : '选择图片'}
              </Button>
              <span className="text-[10.5px] text-muted-foreground">或把图片拖进来</span>
            </div>
          </div>
          <input
            ref={fileRef}
            type="file"
            accept="image/*"
            aria-label="选择证件图片"
            className="hidden"
            onChange={(e) => {
              const file = e.target.files?.[0]
              if (file) takeFile(file)
              e.target.value = ''
            }}
          />
        </div>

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
