/**
 * 当事人建档弹窗（当事人库与业务页共用的唯一入口）。
 *
 * 三件事是刻意的：
 * - **阵营不在表单里选**：入口自带身份（`defaultSide`）。让用户在弹窗里再选一次，
 *   必然出现「从对方当事人区点进来、却存成了我方」这种语义打架。切阵营是**改档**
 *   才做的事，由 `PartyFormFields` 的 `showSide` 负责。
 * - **查重只提示、不阻断**：关键词命中是模糊匹配（同名同姓、同一集团的不同主体都会
 *   算进来）。拿它当闸门，用户只会造出「张三A」「张三B」这类脏数据；真正的拦截点
 *   在库里已有的「重复组」合并流程。
 * - **法人必填法定代表人本地先拦一道**：后端 `ClientIn` 也会 400，但等一趟往返再报，
 *   用户看到的是底部一行红字、光标还停在名称上。本地拦下并聚焦到那一格。
 */

import { useEffect, useRef, useState } from 'react'

import { clientDetail } from '@/app/paths'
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

import { createParty, listParties } from '../api'
import { CLIENT_TYPE_LABEL, EMPTY_FILTER, SIDE_LABEL, maskIdNumber } from '../domain'
import type { PartyDetail, PartyListItem, PartySide, PartyWriteInput } from '../types'
import { PartyFormFields } from './PartyFormFields'

/** 边输边查重的防抖：400ms 是「停手就想看到提示」与「每敲一个字打一次接口」的折中 */
const DUPLICATE_DEBOUNCE_MS = 400
/** 提示条只列前 3 条：这里是提醒，不是列表页；看全量去当事人库 */
const DUPLICATE_LIMIT = 3

function emptyForm(): PartyWriteInput {
  return { name: '', client_type: 'natural' }
}

export function PartyCreateDialog({
  open,
  onOpenChange,
  defaultSide = 'ours',
  onCreated,
}: {
  open: boolean
  onOpenChange: (v: boolean) => void
  /** 建档身份：由入口决定（从「对方当事人」区点进来就是 `theirs`） */
  defaultSide?: PartySide
  onCreated?: (p: PartyDetail) => void
}) {
  const [form, setForm] = useState<PartyWriteInput>(emptyForm)
  const [duplicates, setDuplicates] = useState<PartyListItem[]>([])
  const [error, setError] = useState('')
  const [submitting, setSubmitting] = useState(false)
  /** 「法定代表人」那一格没有 ref 可用（见 focusLegalRepresentative），只能按容器找 */
  const fieldsRef = useRef<HTMLDivElement | null>(null)

  // 每次打开都是空白表单：上一次取消前敲了一半的名字不该出现在新一次建档里
  useEffect(() => {
    if (!open) return
    setForm(emptyForm())
    setDuplicates([])
    setError('')
  }, [open])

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

  const canSubmit = form.name.trim() !== '' && !submitting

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
      const created = await createParty(toPayload(form, defaultSide))
      onCreated?.(created)
      onOpenChange(false)
      setForm(emptyForm())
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
          <DialogTitle className="text-[15px]">新建当事人</DialogTitle>
          <DialogDescription className="mt-0.5 text-[12px] text-muted-foreground">
            以「{SIDE_LABEL[defaultSide]}」身份建档。证件与关联可在当事人 360 里继续补。
          </DialogDescription>
        </DialogHeader>

        {duplicates.length > 0 && (
          <div className="rounded-lg border border-status-yellow/40 bg-status-yellow-bg px-3 py-2">
            <p className="text-[12px] font-semibold text-foreground">库中已有疑似同一人</p>
            <ul className="mt-1.5 flex flex-col gap-1">
              {duplicates.map((p) => (
                <li key={p.id} className="flex items-center justify-between gap-2">
                  <span className="min-w-0 flex-1 truncate text-[12px] text-foreground">
                    {p.name}
                    <span className="ml-1.5 text-[11px] text-muted-foreground">
                      {CLIENT_TYPE_LABEL[p.client_type]} · {SIDE_LABEL[p.is_our_client ? 'ours' : 'theirs']}
                      {p.id_number ? ` · ${maskIdNumber(p.id_number)}` : ''}
                    </span>
                  </span>
                  <a
                    href={clientDetail(p.id)}
                    target="_blank"
                    rel="noreferrer"
                    className="shrink-0 border-b border-dashed border-muted-foreground/60 text-[11.5px] font-[550] hover:border-foreground"
                  >
                    查看 360
                  </a>
                </li>
              ))}
            </ul>
            <p className="mt-1.5 text-[11px] leading-relaxed text-muted-foreground">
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
              onChange={(patch) => setForm((prev) => ({ ...prev, ...patch }))}
            />
          </div>

          {error && (
            <p role="alert" className="text-[12px] leading-relaxed text-destructive">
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
  const representative = text(value.legal_representative)
  if (representative) payload.legal_representative = representative
  const representativeIdNumber = text(value.legal_representative_id_number)
  if (representativeIdNumber) payload.legal_representative_id_number = representativeIdNumber
  return payload
}
