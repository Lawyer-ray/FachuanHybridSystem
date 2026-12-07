/**
 * 当事人 360「证件」tab：证件清单 + 上传 + 身份证正反面合成。
 *
 * 数据仍由父级详情（`party.identity_docs`）一次传入，本面板只负责写动作；每次写成功
 * 都调 `onChanged()` 让父级重取详情——列表以服务端为准，不在前端拼行，否则上传后的
 * `media_url`、到期日会与后端漂移。
 *
 * 后端四个端点（上传 / 删 / 合成 / 绑定）早已实现，此前 360 的证件 tab 只读列表、
 * 从不调用，所以永远显示「还没有上传证件」。
 */

import { useRef, useState, type ChangeEvent } from 'react'
import { Upload } from 'lucide-react'
import { toast } from 'sonner'

import { EmptyBlock, ErrorBlock, LoadingBlock } from '@/components/shared/AsyncState'
import { ConfirmDialog } from '@/components/shared/ConfirmDialog'
import { Button } from '@/components/ui/button'

import type { MergeIdCardResult, PartyIdentityDoc } from '../../types'
import { useIdentityDocs } from './use-identity-docs'

/** 与后端 `IdentityDocType` 逐项对应（`backend/apps/client/models/identity_doc.py`） */
const DOC_TYPES = [
  { value: 'id_card', label: '身份证' },
  { value: 'passport', label: '护照' },
  { value: 'hk_macao_permit', label: '港澳通行证' },
  { value: 'residence_permit', label: '居住证' },
  { value: 'household_register', label: '户口本' },
  { value: 'business_license', label: '营业执照' },
  { value: 'legal_rep_id_card', label: '法定代表人/负责人身份证' },
] as const

/** 普通证件允许 PDF（合同/执照常是扫描件）；合成只收图片 */
const DOC_ACCEPT = 'image/*,application/pdf'
const IMAGE_ACCEPT = 'image/*'

export function IdentityDocsPanel({
  partyId,
  docs,
  loading = false,
  onChanged,
}: {
  partyId: number
  docs: PartyIdentityDoc[]
  loading?: boolean
  onChanged: () => void
}) {
  const {
    pending,
    deletingId,
    uploadError,
    mergeError,
    deleteError,
    mergeDetectFailure,
    upload,
    merge,
    remove,
    clearMergeDetectFailure,
  } = useIdentityDocs({ partyId, onChanged })
  const busy = pending !== null
  const disabled = busy || loading

  const [docType, setDocType] = useState<string>('id_card')
  const [front, setFront] = useState<File | null>(null)
  const [back, setBack] = useState<File | null>(null)
  const [deleting, setDeleting] = useState<PartyIdentityDoc | null>(null)
  const uploadRef = useRef<HTMLInputElement>(null)

  const selectedLabel = docTypeLabel(docType)
  // 后端 (client, doc_type) 唯一：同类型再传会报错，先在这里说清楚原因
  const duplicated = docs.some((doc) => doc.doc_type === docType)
  const hasIdCard = docs.some((doc) => doc.doc_type === 'id_card')

  const pickUpload = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    // 清空 value：上次失败后原样重选同一个文件也要能触发 change
    event.target.value = ''
    if (!file) return
    if (await upload(docType, file)) toast.success(`已上传${selectedLabel}`)
  }

  const runMerge = async () => {
    if (!front || !back) return
    if (await merge(front, back)) {
      toast.success('身份证正反面已合成并归档')
      setFront(null)
      setBack(null)
    }
  }

  const confirmDelete = async () => {
    const target = deleting
    if (!target) return
    setDeleting(null)
    if (await remove(target.id)) {
      toast.success(`已删除「${target.doc_type_label || target.doc_type}」`)
    }
  }

  return (
    <section aria-label="证件档案" aria-busy={disabled}>
      {loading ? (
        <LoadingBlock size="sm" text="正在加载证件…" />
      ) : docs.length === 0 ? (
        <EmptyBlock className="py-8">还没有上传证件</EmptyBlock>
      ) : (
        <ul className="divide-y divide-border-light">
          {docs.map((doc) => (
            <li key={doc.id} className="flex items-center gap-3 px-4 py-2.5">
              <div className="min-w-0 flex-1">
                <div className="text-body font-[550] text-foreground">{doc.doc_type_label || doc.doc_type}</div>
                <div className="mt-0.5 text-meta text-muted-foreground">到期 {formatDate(doc.expiry_date)}</div>
              </div>
              {doc.media_url ? (
                <a
                  href={doc.media_url}
                  target="_blank"
                  rel="noreferrer"
                  className="flex-none text-meta text-secondary-foreground underline underline-offset-2 hover:text-foreground"
                >
                  查看
                </a>
              ) : (
                <span className="flex-none text-meta text-muted-foreground/70" title="后端没有返回可打开的媒体地址">
                  文件不可用
                </span>
              )}
              <button
                type="button"
                onClick={() => setDeleting(doc)}
                disabled={disabled}
                className="flex-none text-meta text-status-red-fg underline underline-offset-2 hover:opacity-80 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {deletingId === doc.id ? '删除中…' : '删除'}
              </button>
            </li>
          ))}
        </ul>
      )}

      {deleteError ? <ErrorBlock error={deleteError} className="mx-4 mt-2 px-3 py-2 text-left" /> : null}

      {/* 上传：选类型 + 选文件即传，成功后由 onChanged 重新拉详情 */}
      <div className="border-t border-border-light px-4 py-3">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-small font-medium text-foreground">上传证件</span>
          <select
            value={docType}
            onChange={(event) => setDocType(event.target.value)}
            disabled={disabled}
            aria-label="证件类型"
            className="h-8 rounded-card border border-input bg-background px-2 text-small outline-none focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px] disabled:opacity-50"
          >
            {DOC_TYPES.map((item) => (
              <option key={item.value} value={item.value}>
                {item.label}
              </option>
            ))}
          </select>
          <input
            ref={uploadRef}
            type="file"
            accept={DOC_ACCEPT}
            className="hidden"
            onChange={(event) => void pickUpload(event)}
          />
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={disabled || duplicated}
            onClick={() => uploadRef.current?.click()}
          >
            <Upload className="size-3.5" aria-hidden />
            {pending === 'upload' ? '上传中…' : '选择文件并上传'}
          </Button>
          <span className="text-meta text-muted-foreground">图片或 PDF</span>
        </div>

        {duplicated ? (
          <p className="mt-1.5 text-meta text-status-red-fg">该当事人已有「{selectedLabel}」，请先删除旧证件再上传</p>
        ) : null}

        {pending === 'upload' ? <LoadingBlock size="sm" text="正在上传证件…" className="justify-start py-1.5" /> : null}
        {uploadError ? <ErrorBlock error={uploadError} className="mt-2 px-3 py-2 text-left" /> : null}
      </div>

      {/* 合成：两张图 → 后端自动找边合 PDF → 绑成这位当事人的身份证记录 */}
      <div className="border-t border-border-light px-4 py-3">
        <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
          <span className="text-small font-medium text-foreground">身份证正反面合成</span>
          <span className="text-meta text-muted-foreground">
            自动找边后合成一张 PDF，存为身份证
          </span>
        </div>

        <div className="mt-2 flex flex-wrap items-center gap-2">
          <ImagePicker
            label="正面图"
            file={front}
            disabled={disabled}
            onPick={(file) => { setFront(file); clearMergeDetectFailure() }}
          />
          <ImagePicker
            label="反面图"
            file={back}
            disabled={disabled}
            onPick={(file) => { setBack(file); clearMergeDetectFailure() }}
          />
          <Button
            type="button"
            size="sm"
            disabled={disabled || hasIdCard || !front || !back}
            onClick={() => void runMerge()}
          >
            {pending === 'merge' ? '合成中…' : '合成并归档'}
          </Button>
        </div>

        {hasIdCard ? (
          <p className="mt-1.5 text-meta text-status-red-fg">已有身份证证件，请先删除旧证再合成归档</p>
        ) : null}

        {pending === 'merge' ? <LoadingBlock size="sm" text="正在合成身份证 PDF…" className="justify-start py-1.5" /> : null}
        {mergeError ? <ErrorBlock error={mergeError} className="mt-2 px-3 py-2 text-left" /> : null}
        {mergeDetectFailure ? <DetectFailurePreview result={mergeDetectFailure} /> : null}
      </div>

      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(open) => {
          if (!open) setDeleting(null)
        }}
        title="删除证件"
        description={deleting ? `确定删除「${deleting.doc_type_label || deleting.doc_type}」？删除后不可恢复。` : ''}
        confirmText="删除"
        tone="destructive"
        onConfirm={() => void confirmDelete()}
      />
    </section>
  )
}

/** 单个图片选择器：按钮只负责打开文件框，文件名就地显示，选完不改表单提交时机 */
function ImagePicker({
  label,
  file,
  disabled,
  onPick,
}: {
  label: string
  file: File | null
  disabled: boolean
  onPick: (file: File) => void
}) {
  const inputRef = useRef<HTMLInputElement>(null)
  return (
    <span className="inline-flex min-w-0 items-center gap-1.5">
      <input
        ref={inputRef}
        type="file"
        accept={IMAGE_ACCEPT}
        className="hidden"
        disabled={disabled}
        onChange={(event) => {
          const picked = event.target.files?.[0]
          event.target.value = ''
          if (picked) onPick(picked)
        }}
      />
      <Button
        type="button"
        variant="outline"
        size="sm"
        disabled={disabled}
        onClick={() => inputRef.current?.click()}
      >
        {file ? `更换${label}` : `选择${label}`}
      </Button>
      <span className="max-w-[130px] truncate text-meta text-muted-foreground" title={file?.name}>
        {file ? file.name : '未选择'}
      </span>
    </span>
  )
}

/** 自动找边失败：展示后端留下的两张临时图，方便律师判断该重拍还是去 admin 手动框选 */
function DetectFailurePreview({ result }: { result: MergeIdCardResult }) {
  return (
    <div
      role="alert"
      className="mt-2 rounded-card border border-status-red/30 bg-status-red-bg/60 px-3 py-2.5 text-small text-status-red-fg"
    >
      <p>自动找边失败，请重拍或在 Django admin 里手动框选。</p>
      {result.message ? <p className="mt-1 text-meta text-status-red-fg/80">{result.message}</p> : null}
      {result.front_image_url || result.back_image_url ? (
        <div className="mt-2 grid grid-cols-2 gap-2">
          <TempImage url={result.front_image_url} label="正面" />
          <TempImage url={result.back_image_url} label="反面" />
        </div>
      ) : null}
    </div>
  )
}

function TempImage({ url, label }: { url?: string; label: string }) {
  if (!url) return null
  return (
    <figure className="min-w-0">
      <img
        src={url}
        alt={`身份证${label}临时图`}
        className="h-[110px] w-full rounded-ctl border border-border bg-card object-contain"
      />
      <figcaption className="mt-1 text-meta text-muted-foreground">{label}（后端临时图）</figcaption>
    </figure>
  )
}

function docTypeLabel(value: string): string {
  return DOC_TYPES.find((item) => item.value === value)?.label ?? value
}

/** 到期日只显示日期：后端给的是 `YYYY-MM-DD`，不要用 Date 做时区换算 */
function formatDate(raw: string | null): string {
  if (!raw) return '未登记'
  const day = raw.slice(0, 10)
  return /^\d{4}-\d{2}-\d{2}$/.test(day) ? day : raw
}
