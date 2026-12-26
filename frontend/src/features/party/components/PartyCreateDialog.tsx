/**
 * 当事人建档弹窗（**全站唯一入口**：当事人库、业务页、顶部「新建」菜单都开这一个）。
 *
 * 四件事是刻意的：
 * - **两条「自动填表」都在这里，且与项目编辑页共用同一块 UI**：贴证件
 *   （`components/shared/IdentityDocScan`：粘贴 / 拖入 / 选图）与**查企业**
 *   （`components/shared/CompanyLookupPanel`：企查查 / 天眼查把工商档案带回来）。
 *   此前这里比别人少这两整块能力，同一个「新建当事人」在两个入口里能干的事不一样，
 *   用户只能当作缺陷来报。
 * - **阵营默认跟入口走，表单里可改**：`defaultSide` 只定初值。从顶部菜单 / 当事人库
 *   进来时没有声明身份，所以「我方 / 对方」开关必须看得见——否则想建一个对方当事人，
 *   只能先建错再回 360 改档。
 * - **查重只提示、不阻断**：关键词命中是模糊匹配（同名同姓、同一集团的不同主体都会
 *   算进来）。拿它当闸门，用户只会造出「张三A」「张三B」这类脏数据；真正的拦截点在
 *   库里已有的「重复组」合并流程。
 * - **法人必填法定代表人本地先拦一道**：后端 `ClientIn` 也会 400，但等一趟往返再报，
 *   用户看到的是底部一行红字、光标还停在名称上。本地拦下并聚焦到那一格。
 */

import { useEffect, useRef, useState } from 'react'

import { Building2 } from 'lucide-react'

import { clientDetail } from '@/app/paths'
import { CompanyLookupPanel } from '@/components/shared/CompanyLookupPanel'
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
import { errMessage } from '@/lib/errors'
import type { ClientPrefill } from '@/lib/enterprise-lookup'
import type { PartyFromIdDoc } from '@/lib/identity-doc'

import { createParty, listParties } from '../api'
import { CLIENT_TYPE_LABEL, EMPTY_FILTER, SIDE_LABEL, maskIdNumber } from '../domain'
import type { PartyDetail, PartyListItem, PartySide, PartyWriteInput } from '../types'
import { PartyFormFields } from './PartyFormFields'

/** 边输边查重的防抖：400ms 是「停手就想看到提示」与「每敲一个字打一次接口」的折中 */
const DUPLICATE_DEBOUNCE_MS = 400
/** 提示条只列前 3 条：这里是提醒，不是列表页；看全量去当事人库 */
const DUPLICATE_LIMIT = 3

function emptyForm(side: PartySide): PartyWriteInput {
  return { name: '', client_type: 'natural', is_our_client: side === 'ours' }
}

export function PartyCreateDialog({
  open,
  onOpenChange,
  defaultSide = 'ours',
  onCreated,
}: {
  open: boolean
  onOpenChange: (v: boolean) => void
  /** 阵营初值：由入口决定（没有声明身份的入口就给「我方」） */
  defaultSide?: PartySide
  onCreated?: (p: PartyDetail) => void
}) {
  const [form, setForm] = useState<PartyWriteInput>(() => emptyForm(defaultSide))
  const [duplicates, setDuplicates] = useState<PartyListItem[]>([])
  const [error, setError] = useState('')
  const [submitting, setSubmitting] = useState(false)
  /** 证件识别在途：不许提交（否则证件还没读完就建了档） */
  const [recognizing, setRecognizing] = useState(false)
  /** 手选过主体类型之后，证件识别不许再改它（营业执照 → 法人只兜默认） */
  const [typeTouched, setTypeTouched] = useState(false)
  /** 「查企业」面板展开中：法人建档时信用代码 / 法代 / 地址靠它一次带回来 */
  const [lookupOpen, setLookupOpen] = useState(false)
  /** 「法定代表人」那一格没有 ref 可用（见 focusLegalRepresentative），只能按容器找 */
  const fieldsRef = useRef<HTMLDivElement | null>(null)

  // 每次打开都是空白表单：上一次取消前敲了一半的名字不该出现在新一次建档里
  useEffect(() => {
    if (!open) return
    setForm(emptyForm(defaultSide))
    setDuplicates([])
    setError('')
    setTypeTouched(false)
    setLookupOpen(false)
    // 上一次识别可能还在飞（关窗时会被 abort）：重开必须把「识别中」归零，
    // 否则「建档」按钮永远灰着
    setRecognizing(false)
  }, [open, defaultSide])

  // 边输边查重：姓名或证件号任一变化，防抖 400ms 打一次列表。
  // 关键词优先用证件号（更精确），填了证件号就按证件号查。
  // 请求失败**静默降级**：查重是锦上添花，后端不通时建档照样要能提交。
  useEffect(() => {
    if (!open) return
    const keyword = (form.id_number ?? '').trim() || form.name.trim()
    if (!keyword) {
      setDuplicates([])
      return
    }
    const controller = new AbortController()
    const timer = setTimeout(() => {
      listParties({ ...EMPTY_FILTER, keyword, page: 1 }, controller.signal)
        .then((page) => setDuplicates(page.items.slice(0, DUPLICATE_LIMIT)))
        .catch(() => {
          // 被防抖/关窗掐掉的旧请求不算失败；真失败也只是没有提示条
          if (!controller.signal.aborted) setDuplicates([])
        })
    }, DUPLICATE_DEBOUNCE_MS)
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [open, form.name, form.id_number])

  const canSubmit = form.name.trim() !== '' && !submitting && !recognizing
  const side = form.is_our_client === false ? 'theirs' : 'ours'

  /** 证件识别只做预填：字段可改，提交前以表单里看到的值为准 */
  function fillFromDoc(mapped: PartyFromIdDoc) {
    setForm((prev) => {
      const nextType = mapped.clientType && !typeTouched ? mapped.clientType : prev.client_type
      const base =
        nextType !== prev.client_type
          ? resetTypeSpecificFields(prev, { client_type: nextType })
          : prev
      return {
        ...base,
        ...(mapped.clientType && !typeTouched ? { client_type: mapped.clientType } : {}),
        ...(mapped.name ? { name: mapped.name } : {}),
        ...(mapped.idNumber ? { id_number: mapped.idNumber } : {}),
        ...(mapped.phone ? { phone: mapped.phone } : {}),
        ...(mapped.address ? { address: mapped.address } : {}),
        ...(mapped.legalRepresentative ? { legal_representative: mapped.legalRepresentative } : {}),
        ...(mapped.legalRepresentativeIdNumber
          ? { legal_representative_id_number: mapped.legalRepresentativeIdNumber }
          : {}),
      }
    })
  }

  /**
   * 查企业回来的工商档案 → 表单。
   *
   * 与证件识别同一套口径：只做预填。但这里把主体类型一并钉成「法人」并标记
   * `typeTouched`——数据源给的就是企业档案，之后贴一张身份证不该把它掰回自然人。
   */
  function fillFromCompany(prefill: ClientPrefill) {
    setForm((prev) => {
      const base =
        prev.client_type === 'legal'
          ? prev
          : resetTypeSpecificFields(prev, { client_type: 'legal' })
      return {
        ...base,
        client_type: 'legal',
        name: prefill.name || prev.name,
        ...(prefill.id_number ? { id_number: prefill.id_number } : {}),
        ...(prefill.legal_representative
          ? { legal_representative: prefill.legal_representative }
          : {}),
        ...(prefill.address ? { address: prefill.address } : {}),
        ...(prefill.phone ? { phone: prefill.phone } : {}),
      }
    })
    setTypeTouched(true)
  }

  async function handleSubmit() {
    if (form.name.trim() === '') {
      setError('请填写名称')
      return
    }
    if (form.client_type === 'legal' && (form.legal_representative ?? '').trim() === '') {
      setError('主体类型选「法人」时必须填写法定代表人')
      focusLegalRepresentative(fieldsRef.current)
      return
    }
    setSubmitting(true)
    setError('')
    try {
      const created = await createParty(toPayload(form, side))
      onCreated?.(created)
      onOpenChange(false)
      setForm(emptyForm(defaultSide))
    } catch (err) {
      // 后端对法人缺法定代表人、证件号格式等都会给可读文案：原样透出，别盖成「建档失败」
      setError(errMessage(err, '建档失败，请稍后重试'))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="grid-cols-[minmax(0,1fr)] max-h-[calc(100%-2rem)] overflow-y-auto sm:max-w-[520px]">
        <DialogHeader>
          <DialogTitle className="text-lead">新建当事人</DialogTitle>
          <DialogDescription className="mt-0.5 text-small text-muted-foreground">
            {`默认以「${SIDE_LABEL[defaultSide]}」建档，下方可改。贴证件照片或查工商档案都能自动填。`}
          </DialogDescription>
        </DialogHeader>

        {/* 证件识别放最前：律师手上通常就是一张照片，先贴完再看还缺哪一格 */}
        <IdentityDocScan
          hint={
            form.client_type === 'natural'
              ? '按 Ctrl/⌘+V 粘贴身份证照片'
              : '按 Ctrl/⌘+V 粘贴营业执照照片'
          }
          listenPaste={open}
          disabled={submitting}
          onRecognized={fillFromDoc}
          onBusyChange={setRecognizing}
        />

        {/* 查企业：与贴证件并列的第二条自动填表路径（法人建档靠它拿信用代码与法定代表人） */}
        {lookupOpen ? (
          <CompanyLookupPanel
            keyword={form.name}
            disabled={submitting}
            context="library"
            onBack={() => setLookupOpen(false)}
            onPick={({ prefill }) => {
              fillFromCompany(prefill)
              setLookupOpen(false)
            }}
          />
        ) : (
          <div className="flex items-center gap-2 rounded-panel border border-border-light bg-secondary/20 px-3 py-2">
            <span className="min-w-0 flex-1 text-meta leading-[1.6] text-muted-foreground">
              {form.name.trim()
                ? '也可以用企查查 / 天眼查把信用代码、法定代表人、地址一次带回来。'
                : '先在「名称」里填上企业名，再用企查查 / 天眼查把工商档案带回来。'}
            </span>
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="h-7 flex-none gap-1 px-2 text-small pointer-coarse:h-11"
              disabled={submitting || form.name.trim() === ''}
              title={form.name.trim() === '' ? '先填名称' : '查企业工商档案'}
              onClick={() => setLookupOpen(true)}
            >
              <Building2 className="size-3" />
              查企业
            </Button>
          </div>
        )}

        {duplicates.length > 0 && (
          <div className="rounded-panel border border-status-yellow/40 bg-status-yellow-bg px-3 py-2">
            <p className="text-small font-semibold text-foreground">库中已有疑似同一人</p>
            <ul className="mt-1.5 flex flex-col gap-1">
              {duplicates.map((p) => (
                <li key={p.id} className="flex items-center justify-between gap-2">
                  <span className="min-w-0 flex-1 truncate text-small text-foreground">
                    {p.name}
                    <span className="ml-1.5 text-meta text-muted-foreground">
                      {CLIENT_TYPE_LABEL[p.client_type]} · {SIDE_LABEL[p.is_our_client ? 'ours' : 'theirs']}
                      {p.id_number ? ` · ${maskIdNumber(p.id_number)}` : ''}
                    </span>
                  </span>
                  <a
                    href={clientDetail(p.id)}
                    target="_blank"
                    rel="noreferrer"
                    className="shrink-0 border-b border-dashed border-muted-foreground/60 text-meta font-[550] hover:border-foreground"
                  >
                    查看 360
                  </a>
                </li>
              ))}
            </ul>
            <p className="mt-1.5 text-meta leading-relaxed text-muted-foreground">
              提示不阻断建档：确认不是同一人，可直接提交。
            </p>
          </div>
        )}

        <form
          className="flex flex-col gap-3"
          onSubmit={(e) => {
            e.preventDefault()
            void handleSubmit()
          }}
        >
          <div ref={fieldsRef}>
            <PartyFormFields
              value={form}
              disabled={submitting}
              showSide
              onChange={(patch) => {
                if ('client_type' in patch) setTypeTouched(true)
                setForm((prev) =>
                  patch.client_type !== undefined && patch.client_type !== prev.client_type
                    ? resetTypeSpecificFields(prev, patch)
                    : { ...prev, ...patch },
                )
              }}
            />
          </div>

          {error && (
            <p role="alert" className="text-small leading-relaxed text-destructive">
              {error}
            </p>
          )}

          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={submitting}
              onClick={() => onOpenChange(false)}
            >
              取消
            </Button>
            <Button type="submit" size="sm" disabled={!canSubmit}>
              {submitting ? '建档中…' : '建档'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

/**
 * 把光标送到「法定代表人」那一格。
 *
 * `PartyFormFields` 是只读契约、不接受 `ref`，只能按它写死的占位符在容器里找。
 * 找不到就静默返回：错误文案已经在弹窗里，聚焦只是便利。
 */
function focusLegalRepresentative(root: HTMLElement | null) {
  root?.querySelector<HTMLInputElement>('input[placeholder="后端强制必填"]')?.focus()
}

/**
 * 换主体类型时丢掉上一类型的专属字段：证件号在两类里语义不同（身份证号 ≠ 统一社会
 * 信用代码），自然人也根本没有法定代表人——表单把后两格藏起来不代表值被清掉。
 */
function resetTypeSpecificFields(
  prev: PartyWriteInput,
  patch: Partial<PartyWriteInput>,
): PartyWriteInput {
  return {
    ...prev,
    ...patch,
    id_number: null,
    legal_representative: '',
    legal_representative_id_number: '',
  }
}

/** 表单 → `POST /clients` 入参：空白可选字段不下发（空串会被后端当成「已填」存进库） */
function toPayload(value: PartyWriteInput, side: PartySide): PartyWriteInput {
  const text = (v: string | null | undefined) => (v ?? '').trim()
  const payload: PartyWriteInput = {
    name: value.name.trim(),
    client_type: value.client_type,
    is_our_client: side === 'ours',
  }
  const idNumber = text(value.id_number)
  if (idNumber) payload.id_number = idNumber
  const phone = text(value.phone)
  if (phone) payload.phone = phone
  const address = text(value.address)
  if (address) payload.address = address
  // 自然人的档案里没有法定代表人：后端 ClientIn 不清洗，表单藏起来的旧值不能照发
  if (value.client_type !== 'natural') {
    const representative = text(value.legal_representative)
    if (representative) payload.legal_representative = representative
    const representativeIdNumber = text(value.legal_representative_id_number)
    if (representativeIdNumber) payload.legal_representative_id_number = representativeIdNumber
  }
  return payload
}
