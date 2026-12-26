/**
 * 客户上传单页（公开路由 /u/:token，无登录壳层）。
 *
 * 布局自足：不在 AppShell 内（无导航栏/侧栏），移动端（微信内置浏览器）
 * 优先——大按钮、全宽拖放区、逐文件进度。三态：加载中 / 链接无效 / 正常。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useParams } from 'react-router'
import { HTTPError } from 'ky'
import { CheckCircle2, Download, FilePlus2, Loader2, ShieldCheck, UploadCloud } from 'lucide-react'
import { ErrorBlock, LoadingBlock } from '@/components/shared/AsyncState'
import { BrandMark } from '@/components/shared/BrandMark'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { formatBytes } from '@/lib/format'
import { errMessage } from '@/lib/errors'
import { saveBlob } from '@/lib/download'
import { downloadResultFile, getLinkInfo, listUploadedFiles, uploadFiles } from '../api'
import { ROUTES } from '@/app/paths'
import { ACCEPT_ATTR, CLOSED_STATE_TEXT, MAX_ARCHIVE_MB, MAX_SINGLE_FILE_MB } from '../constants'
import type { LinkFileItem } from '../api'
import type { LinkState, PublicFileItem, PublicLinkInfo } from '../types'

function stateHint(state: LinkState): string {
  if (state === 'open') return ''
  return `${CLOSED_STATE_TEXT[state]}，请联系律师重新获取链接`
}

/** 律师回复行的行键：列表 key 与下载态/错误态共用（按条目索引，同名两行互不干扰） */
function replyRowKey(item: PublicFileItem, index: number): string {
  return `reply:${item.filename}:${item.size}:${index}`
}

/** 只有 404 是后端对「链接无效/已关闭」的明确答复；断网、超时、5xx、限流只是这次没取到 */
const isLinkNotFound = (e: unknown): boolean => e instanceof HTTPError && e.response.status === 404

/** 非 404 的文案：后端给了中文就用；传输层失败的英文串（Failed to fetch）对客户无意义 */
const loadErrorMessage = (e: unknown): string =>
  e instanceof HTTPError || (e as { name?: unknown } | null)?.name === 'TimeoutError'
    ? errMessage(e, '服务暂时不可用，请重试')
    : '网络异常，请检查网络后重试'

export function ClientUploadPage() {
  const { token = '' } = useParams()
  const [info, setInfo] = useState<PublicLinkInfo | null>(null)
  const [invalid, setInvalid] = useState(false)
  const [loadError, setLoadError] = useState('')
  const [reloadKey, setReloadKey] = useState(0)
  const [uploaded, setUploaded] = useState<LinkFileItem[]>([])
  const [files, setFiles] = useState<File[]>([])
  const [remark, setRemark] = useState('')
  const [busy, setBusy] = useState(false)
  const [progress, setProgress] = useState(0)
  const [error, setError] = useState('')
  const [doneCount, setDoneCount] = useState<number | null>(null)
  const [downloading, setDownloading] = useState<Set<string>>(new Set())
  const [downloadErrors, setDownloadErrors] = useState<Record<string, string>>({})
  const inputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    let cancelled = false
    // /u/:token 只改路由参数、不换组件实例：换链接时必须复位上一个链接的残留状态，
    // 否则 invalid 一旦置 true 会永久遮蔽后续成功返回的链接信息
    setInvalid(false)
    setLoadError('')
    setInfo(null)
    setUploaded([])
    setFiles([])
    setRemark('')
    setDoneCount(null)
    setError('')
    // 下载错误是按行记录的 dict（`downloadErrors`），复位要清整张表不是单个字符串
    setDownloadErrors({})
    getLinkInfo(token)
      .then((linkInfo) => {
        if (cancelled) return
        setInfo(linkInfo)
        // 收件箱链接读客户已传清单；项目文件夹链接读「我提交的材料」+「律师回复」两组
        listUploadedFiles(token)
          .then((items) => {
            if (!cancelled) setUploaded(items)
          })
          .catch(() => {
            /* 名录是辅助信息，读不到不影响上传 */
          })
      })
      .catch((e) => {
        if (cancelled) return
        // 取不到链接信息不等于链接已失效：只有 404 才落「链接不存在或已关闭」，
        // 其余（超时/断网/5xx/限流）给可读原因 + 重试，否则客户会误以为链接作废而放弃上传
        if (isLinkNotFound(e)) setInvalid(true)
        else setLoadError(loadErrorMessage(e))
      })
    return () => {
      cancelled = true
    }
  }, [token, reloadKey])

  const addFiles = useCallback((incoming: FileList | null) => {
    if (!incoming || incoming.length === 0) return
    setFiles((prev) => {
      const seen = new Set(prev.map((f) => `${f.name}:${f.size}`))
      const merged = [...prev]
      for (const f of Array.from(incoming)) {
        const key = `${f.name}:${f.size}`
        if (!seen.has(key)) {
          merged.push(f)
          seen.add(key)
        }
      }
      return merged
    })
    setDoneCount(null)
    setError('')
  }, [])

  const submit = useCallback(async () => {
    if (!info || files.length === 0 || busy) return
    setBusy(true)
    setProgress(0)
    setError('')
    try {
      const result = await uploadFiles(token, files, remark, setProgress)
      setDoneCount(result.files.length)
      // 服务端已扣本次额度并回传新鲜剩余量，页脚必须跟着变，否则客户按旧额度判断还能传多少
      setInfo((prev) => (prev ? { ...prev, remaining_bytes: result.remaining_bytes } : prev))
      setFiles([])
      setRemark('')
      // 名录回读是辅助信息：上传已入账并扣额度，回读失败（限流/网络抖动）
      // 不能再落进上传失败提示，否则客户重试会重复上传、重复扣容量
      try {
        setUploaded(await listUploadedFiles(token))
      } catch {
        /* 保留原已传清单即可，不影响本次提交成功 */
      }
    } catch (e) {
      setError(errMessage(e, '上传失败，请重试'))
    } finally {
      setBusy(false)
    }
  }, [info, files, busy, token, remark])

  const download = useCallback(
    async (item: PublicFileItem, index: number) => {
      const rowKey = replyRowKey(item, index)
      setDownloading((prev) => new Set(prev).add(rowKey))
      setDownloadErrors((prev) => {
        const next = { ...prev }
        delete next[rowKey]
        return next
      })
      try {
        const blob = await downloadResultFile(token, item.filename)
        saveBlob(blob, item.filename)
      } catch (e) {
        setDownloadErrors((prev) => ({ ...prev, [rowKey]: errMessage(e, '下载失败，请重试') }))
      } finally {
        setDownloading((prev) => {
          const next = new Set(prev)
          next.delete(rowKey)
          return next
        })
      }
    },
    [token],
  )

  if (invalid) {
    return (
      <main className="mx-auto flex min-h-[calc(var(--app-vh)*100)] max-w-md flex-col items-center justify-center gap-4 px-6 text-center">
        <BrandMark size="lg" />
        <p className="text-lead font-medium">链接不存在或已关闭</p>
        <p className="text-body text-secondary-foreground">请向律师核对上传链接是否正确、是否仍在有效期内。</p>
      </main>
    )
  }

  if (!info) {
    return (
      <main className="flex min-h-[calc(var(--app-vh)*100)] flex-col items-center justify-center gap-6">
        <BrandMark size="lg" />
        {loadError ? (
          <ErrorBlock error={loadError} onRetry={() => setReloadKey((n) => n + 1)} className="mx-6" />
        ) : (
          <LoadingBlock text="正在打开…" className="py-0 text-secondary-foreground" />
        )}
      </main>
    )
  }

  const closed = info.state !== 'open'
  const folderMode = !!info.folder_mode
  // 项目文件夹链接按来源分两组；收件箱模式仍是单一清单（全部是客户自己上传）
  const myUploads = folderMode ? uploaded.filter((item) => item.source === 'uploaded') : []
  const lawyerReplies = folderMode ? uploaded.filter((item) => item.source === 'reply') : []

  return (
    <div className="min-h-[calc(var(--app-vh)*100)] bg-secondary/40">
      <main className="mx-auto min-h-[calc(var(--app-vh)*100)] max-w-xl px-4 pb-16 pt-8 sm:px-6">
        {/* 页头：品牌字标 + 来源说明。客户上传页是律所对外门面，
            没有品牌会被当成钓鱼页面，所以品牌必须出现在第一屏 */}
        <header className="mb-6 flex flex-col items-center gap-1.5 text-center">
          <BrandMark size="lg" />
          <p className="flex items-center gap-1.5 text-meta text-muted-foreground">
            <ShieldCheck className="h-3.5 w-3.5" />
            律师专用材料收取通道
          </p>
        </header>

        <div className="rounded-panel border border-border bg-card p-5 shadow-sm sm:p-6">
          <div className="mb-6">
            <h1 className="text-title font-semibold leading-snug">{info.title}</h1>
            <p className="mt-1.5 text-body text-secondary-foreground">
              {info.lawyer_name ? `${info.lawyer_name}律师` : ''}
              {info.contract_name ? ` · ${info.contract_name}` : ''}
              {info.client_name ? ` · ${info.client_name}` : ''}
            </p>
            {info.note && (
              <p className="mt-3 rounded-panel border border-border bg-secondary/60 px-3 py-2 text-body leading-6">{info.note}</p>
            )}
          </div>

        {closed ? (
          <section className="rounded-panel border border-dashed border-zinc-300 px-4 py-12 text-center text-body text-secondary-foreground">
            {stateHint(info.state)}
          </section>
        ) : (
          <>
            {/* 上传区：整个区域可点（行为不变），但必须同时能键盘进入并回车/空格触发。
                这是客户（非律师）唯一的上传入口，微信内置浏览器里也常有键盘/读屏用户。 */}
            <section
              role="button"
              tabIndex={0}
              className="cursor-pointer rounded-panel border-2 border-dashed border-zinc-300 px-4 py-10 text-center transition-colors hover:border-zinc-400 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
              onClick={() => inputRef.current?.click()}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault()
                  inputRef.current?.click()
                }
              }}
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault()
                addFiles(e.dataTransfer.files)
              }}
            >
              <UploadCloud className="mx-auto mb-3 h-8 w-8 text-muted-foreground" aria-hidden />
              <p className="text-body font-medium">点击选择文件，或把文件拖到这里</p>
              <p className="mt-2 text-small text-muted-foreground">
                支持 PDF / Word / Excel / PPT / 图片 / 压缩包；单个文件 ≤ {MAX_SINGLE_FILE_MB}MB，压缩包 ≤ {MAX_ARCHIVE_MB}MB
              </p>
            </section>
            {/* 真正的 file input 留在按钮之外：`display:none` 时本来就不在无障碍树上，
                放进去只会形成 role=button 内嵌交互控件。由上面的区域负责触发。 */}
            <input
              ref={inputRef}
              type="file"
              multiple
              accept={ACCEPT_ATTR}
              aria-label="选择要上传的文件"
              className="hidden"
              onChange={(e) => {
                addFiles(e.target.files)
                e.target.value = ''
              }}
            />

            {/* 已选份数给读屏播报（视觉上不新增任何文字，份数仍在提交按钮上） */}
            <p className="sr-only" aria-live="polite">
              {files.length > 0 ? `已选 ${files.length} 个文件` : ''}
            </p>

            {files.length > 0 && (
              <ul className="mt-4 space-y-2">
                {files.map((f) => (
                  <li key={`${f.name}:${f.size}`} className="flex items-center justify-between gap-3 rounded-panel border px-3 py-2 text-body">
                    <span className="min-w-0 truncate">{f.name}</span>
                    <span className="flex shrink-0 items-center gap-3 text-small text-muted-foreground">
                      {formatBytes(f.size)}
                      <button
                        type="button"
                        className="text-secondary-foreground hover:text-foreground"
                        disabled={busy}
                        onClick={() => setFiles((prev) => prev.filter((x) => x !== f))}
                      >
                        移除
                      </button>
                    </span>
                  </li>
                ))}
              </ul>
            )}

            <div className="mt-4">
              <Textarea
                value={remark}
                disabled={busy}
                maxLength={500}
                aria-label="给律师的备注（选填）"
                placeholder="给律师的备注（选填），如：这是第一批证据材料"
                onChange={(e) => setRemark(e.target.value)}
              />
            </div>

            {busy && (
              <div className="mt-4">
                <div className="h-1.5 overflow-hidden rounded-full bg-secondary">
                  <div className="h-full rounded-full bg-primary transition-[width] duration-200" style={{ width: `${progress}%` }} />
                </div>
                <p className="mt-1.5 text-small text-muted-foreground">正在上传 {progress}%（请勿关闭页面）</p>
              </div>
            )}

            {error && <p className="mt-3 text-body text-destructive">{error}</p>}

            {doneCount != null && (
              <p className="mt-3 flex items-center gap-1.5 text-body text-status-green-fg">
                <CheckCircle2 className="h-4 w-4" />
                {folderMode ? '已提交，律师收到后会与您联系；定稿后回复文件会出现在这里' : `已提交 ${doneCount} 份材料，律师收到后会与您联系`}
              </p>
            )}

            <Button className="mt-4 w-full" size="lg" disabled={files.length === 0 || busy} onClick={() => void submit()}>
              {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <FilePlus2 className="h-4 w-4" />}
              {/* 未选文件时按钮是 disabled 的，文案要把「为什么不能点」说清楚，
                  而不是干巴巴一个「提交」让客户以为坏了 */}
              {busy ? '上传中…' : files.length > 0 ? `提交 ${files.length} 个文件` : '请先选择文件'}
            </Button>

            {folderMode && (
              <p className="mt-3 text-small leading-6 text-muted-foreground">
                本链接用于上传材料；律师定稿后，回复文件会出现在本页，可直接下载。
                <Link to={ROUTES.login} className="ml-1 underline underline-offset-2 hover:text-foreground">
                  已有项目账号？登录后可在项目中与律师协作
                </Link>
              </p>
            )}

          </>
        )}

        {folderMode ? (
          <>
            {myUploads.length > 0 && (
              <section className="mt-10">
                <h2 className="mb-3 text-body font-medium text-secondary-foreground">我提交的材料（{myUploads.length}）</h2>
                <ul className="space-y-1.5">
                  {myUploads.map((item, i) => (
                    <li
                      key={`uploaded:${item.filename}:${item.size}:${i}`}
                      className="flex items-center justify-between gap-3 rounded-panel bg-secondary/60 px-3 py-2 text-body"
                    >
                      <span className="min-w-0">
                        <span className="block truncate">{item.filename}</span>
                        {item.subpath && (
                          <span className="block truncate text-meta text-muted-foreground">存到「{item.subpath}」</span>
                        )}
                      </span>
                      <span className="shrink-0 text-small text-muted-foreground">{formatBytes(item.size)}</span>
                    </li>
                  ))}
                </ul>
              </section>
            )}

            {lawyerReplies.length > 0 ? (
              <section className="mt-10">
                <h2 className="mb-3 text-body font-medium text-secondary-foreground">
                  律师回复的文件（{lawyerReplies.length}）
                </h2>
                <ul className="space-y-1.5">
                  {lawyerReplies.map((item, i) => (
                    <li
                      key={replyRowKey(item, i)}
                      className="flex flex-wrap items-center justify-between gap-3 rounded-panel bg-secondary/60 px-3 py-2 text-body"
                    >
                      <span className="min-w-0 truncate">{item.filename}</span>
                      <span className="flex shrink-0 items-center gap-2 text-small text-muted-foreground">
                        {formatBytes(item.size)}
                        <button
                          type="button"
                          className="inline-flex items-center gap-1 font-medium text-status-blue hover:underline disabled:opacity-50"
                          disabled={downloading.has(replyRowKey(item, i))}
                          onClick={() => void download(item, i)}
                        >
                          {downloading.has(replyRowKey(item, i)) ? <Loader2 className="h-3 w-3 animate-spin" /> : <Download className="h-3 w-3" />}
                          下载
                        </button>
                      </span>
                      {/* 失败提示挂在出错条目内：全局单串落在列表之外，
                          长列表 / 移动端上与出错行相距太远 */}
                      {downloadErrors[replyRowKey(item, i)] && (
                        <p className="w-full text-small text-destructive">{downloadErrors[replyRowKey(item, i)]}</p>
                      )}
                    </li>
                  ))}
                </ul>
              </section>
            ) : (
              <p className="mt-8 text-center text-small text-muted-foreground">律师定稿后，回复文件会出现在这里，可直接下载。</p>
            )}
          </>
        ) : uploaded.length > 0 ? (
          <section className="mt-10">
            <h2 className="mb-3 text-body font-medium text-secondary-foreground">已提交的材料（{uploaded.length}）</h2>
            <ul className="space-y-1.5">
              {uploaded.map((item, i) => (
                <li
                  key={`${item.filename}:${item.size}:${i}`}
                  className="flex items-center justify-between gap-3 rounded-panel bg-secondary/60 px-3 py-2 text-body"
                >
                  <span className="min-w-0 truncate">{item.filename}</span>
                  <span className="shrink-0 text-small text-muted-foreground">{formatBytes(item.size)}</span>
                </li>
              ))}
            </ul>
          </section>
        ) : null}
        <footer className="mt-10 text-center text-small text-muted-foreground">
          本链接由律师一对一发送，请勿转发他人 · 剩余容量 {formatBytes(info.remaining_bytes)}
        </footer>
        </div>
      </main>
    </div>
  )
}
