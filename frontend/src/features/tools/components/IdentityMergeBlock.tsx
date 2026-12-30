/**
 * 小工具页 · 身份证正反面合并块。
 *
 * 链路（全部复用既有后端端点，不改后端）：
 *   选当事人（可搜索，选中后归档用）→ 选正/反面图 → `mergeIdCardPdf` 自动找边合 PDF
 *   → 成功可预览 / 下载，并「归档到当事人」（`bindMergedIdentityDoc`）；
 *   自动找边失败时后端会回两张临时图，就地展示供判断是否重拍。
 *
 * 手动四角裁剪（`merge-id-card-manual`）本轮不做（需要本地 canvas 选四角），失败态
 * 文案已提示可重拍 / 去 Django admin 手动框选。
 */

import { useRef, useState, type ChangeEvent } from 'react'
import { useQuery } from '@tanstack/react-query'
import { IdCard, UserRound } from 'lucide-react'

import { clientDetail } from '@/app/paths'
import { Button } from '@/components/ui/button'
import { LoadingBlock } from '@/components/shared/AsyncState'
import {
  bindMergedIdentityDoc,
  EMPTY_FILTER,
  listParties,
  mergeIdCardPdf,
  type MergeIdCardResult,
  type PartyListItem,
} from '@/features/party'
import { useDebouncedValue } from '@/hooks/use-debounced-value'
import { errMessage } from '@/lib/errors'
import { PANEL } from '../ui'

const SEARCH_DEBOUNCE_MS = 250
const IMAGE_ACCEPT = 'image/*'

/** 单个图片选择器：按钮打开文件框，选完就地显示文件名 */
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
  const handleChange = (event: ChangeEvent<HTMLInputElement>) => {
    const picked = event.target.files?.[0]
    event.target.value = ''
    if (picked) onPick(picked)
  }
  return (
    <span className="inline-flex min-w-0 items-center gap-1.5">
      <input
        ref={inputRef}
        type="file"
        accept={IMAGE_ACCEPT}
        className="hidden"
        aria-label={`${label}文件`}
        disabled={disabled}
        onChange={handleChange}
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
      <span className="max-w-[120px] truncate text-meta text-muted-foreground" title={file?.name}>
        {file ? file.name : '未选择'}
      </span>
    </span>
  )
}

/** 自动找边失败：展示后端临时图（正面 / 反面），提示重拍 */
function DetectFailurePreview({ result }: { result: MergeIdCardResult }) {
  return (
    <div
      role="alert"
      className="rounded-card border border-status-red/30 bg-status-red-bg/60 px-3 py-2.5 text-small text-status-red-fg"
    >
      <p>自动找边失败：请重拍（四角清晰、证件占画面大部分），或在 Django admin 里手动框选。</p>
      {result.message ? <p className="mt-1 text-meta text-status-red-fg/80">{result.message}</p> : null}
      {result.front_image_url || result.back_image_url ? (
        <div className="mt-2 grid grid-cols-2 gap-2">
          {result.front_image_url ? (
            <figure className="min-w-0">
              <img
                src={result.front_image_url}
                alt="身份证正面临时图"
                className="h-[110px] w-full rounded-ctl border border-border bg-card object-contain"
              />
              <figcaption className="mt-1 text-meta text-muted-foreground">正面（后端临时图）</figcaption>
            </figure>
          ) : null}
          {result.back_image_url ? (
            <figure className="min-w-0">
              <img
                src={result.back_image_url}
                alt="身份证反面临时图"
                className="h-[110px] w-full rounded-ctl border border-border bg-card object-contain"
              />
              <figcaption className="mt-1 text-meta text-muted-foreground">反面（后端临时图）</figcaption>
            </figure>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}

export function IdentityMergeBlock() {
  const [keyword, setKeyword] = useState('')
  const debouncedKeyword = useDebouncedValue(keyword.trim(), SEARCH_DEBOUNCE_MS)
  const [party, setParty] = useState<PartyListItem | null>(null)
  const [front, setFront] = useState<File | null>(null)
  const [back, setBack] = useState<File | null>(null)
  const [merging, setMerging] = useState(false)
  const [binding, setBinding] = useState(false)
  const [mergeError, setMergeError] = useState('')
  const [bindMessage, setBindMessage] = useState('')
  const [bindError, setBindError] = useState('')
  const [detectFailure, setDetectFailure] = useState<MergeIdCardResult | null>(null)
  const [merged, setMerged] = useState<MergeIdCardResult | null>(null)

  const searchQuery = useQuery({
    queryKey: ['tools-party-search', debouncedKeyword],
    queryFn: ({ signal }) => listParties({ ...EMPTY_FILTER, keyword: debouncedKeyword, page: 1 }, signal),
    enabled: debouncedKeyword.length > 0 && party === null,
    staleTime: 30_000,
  })

  const busy = merging || binding
  const candidates = searchQuery.data?.items ?? []

  const selectParty = (next: PartyListItem) => {
    setParty(next)
    setKeyword('')
    setBindMessage('')
    setBindError('')
  }

  const runMerge = async () => {
    if (!front || !back || busy) return
    setMerging(true)
    setMergeError('')
    setDetectFailure(null)
    setMerged(null)
    setBindMessage('')
    setBindError('')
    try {
      const res = await mergeIdCardPdf(front, back)
      if (!res.success) {
        if (res.error === 'AUTO_DETECT_FAILED') setDetectFailure(res)
        else setMergeError(res.message || res.error || '合并失败，请重试')
        return
      }
      if (!res.pdf_path) {
        setMergeError('后端没有返回 PDF 路径，请重试')
        return
      }
      setMerged(res)
    } catch (e) {
      setMergeError(errMessage(e, '合并失败，请重试'))
    } finally {
      setMerging(false)
    }
  }

  const bindToParty = async () => {
    if (!party || !merged?.pdf_path || busy) return
    setBinding(true)
    setBindMessage('')
    setBindError('')
    try {
      const bound = await bindMergedIdentityDoc({ client_id: party.id, pdf_path: merged.pdf_path })
      if (!bound.success) {
        setBindError(bound.message || bound.error || '归档失败，请重试')
        return
      }
      setBindMessage(`已归档到「${party.name}」的身份证档案`)
    } catch (e) {
      setBindError(errMessage(e, '归档失败，请重试'))
    } finally {
      setBinding(false)
    }
  }

  return (
    <section className={`${PANEL} overflow-hidden`} aria-label="身份证正反面合并">
      <div className="flex items-center gap-2 px-4 pt-[15px] pb-1">
        <IdCard className="size-3.5 flex-none text-muted-foreground" aria-hidden />
        <b className="text-body font-semibold">身份证正反面合并</b>
        <span className="min-w-0 truncate text-meta text-muted-foreground">自动找边 → 一张 PDF</span>
      </div>

      <div className="flex flex-col gap-3 px-4 pt-2 pb-4">
        {/* 1. 选当事人（可搜索；选中用于最后归档） */}
        <div className="flex flex-col gap-1.5">
          <div className="flex items-center justify-between gap-2">
            <span className="text-small font-medium text-foreground">归档到当事人（可选）</span>
            {party ? (
              <button
                type="button"
                className="text-meta text-secondary-foreground underline underline-offset-2 hover:text-foreground"
                onClick={() => setParty(null)}
              >
                换人
              </button>
            ) : null}
          </div>

          {party ? (
            <div className="flex flex-wrap items-center gap-2 rounded-card border border-border-light bg-secondary/30 px-2.5 py-2">
              <UserRound className="size-3.5 flex-none text-muted-foreground" aria-hidden />
              <span className="min-w-0 truncate text-small font-[560] text-foreground">{party.name}</span>
              <span className="text-meta text-muted-foreground">
                {party.is_our_client ? '我方' : '对方'}
              </span>
              <a
                href={clientDetail(party.id)}
                target="_blank"
                rel="noreferrer"
                className="ml-auto text-meta text-secondary-foreground underline underline-offset-2 hover:text-foreground"
              >
                打开档案
              </a>
            </div>
          ) : (
            <div className="flex flex-col gap-1.5">
              <input
                type="text"
                aria-label="搜索当事人"
                value={keyword}
                onChange={(e) => setKeyword(e.target.value)}
                placeholder="搜索姓名 / 电话 / 证件号（不选也可只合并 PDF）"
                className="h-8 w-full rounded-card border border-input bg-background px-2.5 text-small text-foreground outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px]"
              />
              {debouncedKeyword ? (
                searchQuery.isLoading ? (
                  <p className="text-meta text-muted-foreground">检索中…</p>
                ) : candidates.length > 0 ? (
                  <ul className="max-h-40 divide-y divide-border-light overflow-y-auto rounded-card border border-border-light">
                    {candidates.slice(0, 8).map((item) => (
                      <li key={item.id}>
                        <button
                          type="button"
                          className="flex w-full items-center gap-2 px-2.5 py-1.5 text-left hover:bg-secondary"
                          onClick={() => selectParty(item)}
                        >
                          <span className="min-w-0 flex-1 truncate text-small text-foreground">{item.name}</span>
                          <span className="flex-none text-meta text-muted-foreground">
                            {item.is_our_client ? '我方' : '对方'}
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-meta text-muted-foreground">没有匹配的当事人</p>
                )
              ) : null}
            </div>
          )}
        </div>

        {/* 2. 选正反面图 + 合并 */}
        <div className="flex flex-wrap items-center gap-2">
          <ImagePicker
            label="正面图"
            file={front}
            disabled={busy}
            onPick={(file) => {
              setFront(file)
              setDetectFailure(null)
            }}
          />
          <ImagePicker
            label="反面图"
            file={back}
            disabled={busy}
            onPick={(file) => {
              setBack(file)
              setDetectFailure(null)
            }}
          />
          <Button
            type="button"
            size="sm"
            disabled={busy || !front || !back}
            onClick={() => void runMerge()}
          >
            {merging ? '合成中…' : '合成 PDF'}
          </Button>
        </div>

        {merging ? <LoadingBlock size="sm" text="正在合成身份证 PDF…" className="justify-start py-1.5" /> : null}
        {mergeError ? (
          <p role="alert" className="rounded-card border border-destructive/25 bg-destructive/5 px-3 py-2 text-small text-destructive">
            {mergeError}
          </p>
        ) : null}
        {detectFailure ? <DetectFailurePreview result={detectFailure} /> : null}

        {/* 3. 成功：预览 / 下载 + 归档到选中的当事人 */}
        {merged ? (
          <div className="flex flex-col gap-2 rounded-card border border-border-light bg-secondary/30 px-3 py-2.5">
            <p className="text-small font-[560] text-foreground">身份证 PDF 已生成</p>
            <div className="flex flex-wrap items-center gap-2">
              {merged.pdf_url ? (
                <>
                  <a
                    href={merged.pdf_url}
                    target="_blank"
                    rel="noreferrer"
                    className="text-small text-secondary-foreground underline underline-offset-2 hover:text-foreground"
                  >
                    预览 PDF
                  </a>
                  <a
                    href={merged.pdf_url}
                    download
                    className="text-small text-secondary-foreground underline underline-offset-2 hover:text-foreground"
                  >
                    下载 PDF
                  </a>
                </>
              ) : (
                <span className="text-meta text-muted-foreground">后端未返回 PDF 地址</span>
              )}
              {party ? (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={busy || !merged.pdf_path}
                  onClick={() => void bindToParty()}
                >
                  {binding ? '归档中…' : `归档到「${party.name}」`}
                </Button>
              ) : (
                <span className="text-meta text-muted-foreground">先选当事人才能归档</span>
              )}
            </div>
            {bindMessage ? (
              <p role="status" className="text-meta text-status-green-fg">
                {bindMessage}
              </p>
            ) : null}
            {bindError ? (
              <p role="alert" className="text-meta text-status-red-fg">
                {bindError}
              </p>
            ) : null}
          </div>
        ) : null}
      </div>
    </section>
  )
}
