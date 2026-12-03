import { AlertTriangle, Download, Eye, FileText, Loader2 } from 'lucide-react'

import type { ArchiveA4Report } from '../../../api'
import type { ArchiveArtifacts } from './archive-artifacts'
import type { ArchiveOASubmitState } from './use-archive-checklist'

/**
 * 「生成归档文件夹」的产物条 + 「提交归档到 OA」的进度/结果。
 *
 * ═══ 为什么要有这一条 ═══
 * 生成完只弹一条 toast 时，「生成到哪了、最终卷宗叫什么」全在提示消失后丢失，
 * 而提交 OA 恰好需要那个**绝对路径**。所以产物常驻在这里：目录一条、最终卷宗一条。
 *
 * ═══ 为什么最终卷宗能「查看」而不只是一个路径 ═══
 * 2026-12-03 用户实指：「应该有个地方可以看生成出来的完整卷宗」。只给一行磁盘路径时，
 * 想核对「卷宗是不是全的（19 页 vs 残卷 2 页）」只能自己开 Finder 找过去。
 * 现在这一行本身就是入口：`查看完整卷宗` → `/archive/final-pdf?preview=1` 在新标签页
 * 里直接翻开整卷 PDF，`下载` 落盘。文件由后端按「最新一份 5-Final」定位（与 OA 提交同一条
 * 链路，`resolve_latest_final_archive_file`），所以界面上看到的和交给 OA 的永远是同一份。
 *
 * ═══ 为什么产物来自后端读盘 ═══
 * 之前 `artifacts` 只存在于「本次生成」的组件状态里：刷新/重开工作台就退回
 * 「还没有生成归档文件夹」——盘上明明在。现在由 `/archive/products` 打开即读，
 * 生成完 invalidate 重取；`loading` 专门区分「还没读到」与「确实没有」。
 *
 * 提交结果的相位刻意**不复用**工具栏的 `busy`：OA 侧要开浏览器、搜案、传附件，
 * 分钟级甚至更久，占住 `busy` 会把生成 / 同步这些本地动作一起锁死。
 *
 * ⚠️ 路径是**本机磁盘路径**才有意义（后端按路径反查文件夹绑定后再上传）。
 * 云存储绑定时 `archive_dir` 是 provider 路径，提交会被后端拒掉——这里不猜，
 * 原样展示后端给的错误文案。
 */
export function ArchiveOASubmit({
  artifacts,
  oa,
  loading = false,
  a4 = null,
  a4Busy = false,
  onScaleA4,
  onPreviewFinalPdf,
  onDownloadFinalPdf,
}: {
  artifacts: ArchiveArtifacts | null
  oa: ArchiveOASubmitState
  /** 产物还在读盘：这是「还没读到」，不是「还没生成」 */
  loading?: boolean
  /** A4 体检：哪几份材料不是 A4（只读；生成本身会自动转） */
  a4?: ArchiveA4Report | null
  a4Busy?: boolean
  /** 把材料**原件**也转成 A4（会改写文件；不点也不影响生成，生成时会自动转卷宗） */
  onScaleA4?: () => void
  /** 在新标签页里翻开整卷 PDF（inline 预览） */
  onPreviewFinalPdf: () => void
  /** 把整卷 PDF 下载到本地（attachment） */
  onDownloadFinalPdf: () => void
}) {
  const finalName = artifacts?.finalPdfName ?? null
  return (
    <div className="border-b border-border-light bg-secondary/25 px-3.5 py-2">
      <div className="flex items-baseline gap-2">
        <p className="text-[10.5px] font-[650] tracking-[0.05em] text-muted-foreground/80">归档产物</p>
        {artifacts && artifacts.docCount > 0 && (
          <span className="text-[10px] text-muted-foreground/70 tabular-nums">{artifacts.docCount} 份</span>
        )}
      </div>

      {artifacts?.archiveDir ? (
        <PathLine label="归档文件夹" path={artifacts.archiveDir} />
      ) : (
        <p className="mt-1 text-[11px] leading-[1.55] text-muted-foreground/85">
          {loading ? '正在读取归档文件夹…' : '还没有生成归档文件夹——先生成，才有可提交的最终卷宗。'}
        </p>
      )}

      {artifacts && finalName && (
        <FinalPdfLine
          name={finalName}
          path={artifacts.finalPdfPath}
          pageCount={artifacts.finalPdfPageCount}
          sizeBytes={artifacts.finalPdfSizeBytes}
          generatedAt={artifacts.generatedAt}
          onPreview={onPreviewFinalPdf}
          onDownload={onDownloadFinalPdf}
        />
      )}

      {/* 「生成了但不完整」：产物在，但卷宗是残的（案卷材料有文件没能并入）。
          这条不能只做一次性 toast —— 它必须留在界面上，否则关掉提示就以为可以入卷了。 */}
      {(artifacts?.warnings ?? []).map((w) => (
        <p key={w} className="mt-1 text-[11px] leading-[1.55] text-status-yellow">
          ⚠ {w}
        </p>
      ))}

      {artifacts?.archiveDir && !finalName && (
        <p className="mt-1 text-[11px] leading-[1.55] text-status-yellow">
          归档文件夹里还没有「5-Final案卷材料」（通常因为 4-案卷材料为空），暂无可提交的最终卷宗。
        </p>
      )}

      <A4Line a4={a4} busy={a4Busy} onScaleA4={onScaleA4} />

      <OALine oa={oa} />
    </div>
  )
}

/**
 * A4 体检行：哪些材料的页面不是 A4。
 *
 * 为什么放在产物条而不是只做一条 toast：**它是「生成之前」的信息**——上传进一份 Letter
 * 扫描件、或同步进来一份按 Letter 排版的 Word，这里当场就能看见；而生成时的自动转换
 * 只会在回执里报个页数（`a4_normalized_pages`）。两处各说一件事，不重复。
 *
 * 全部是 A4 时**整块不渲染**：体检通过是常态，不该在界面上占一行。
 */
function A4Line({
  a4,
  busy,
  onScaleA4,
}: {
  a4: ArchiveA4Report | null
  busy: boolean
  onScaleA4?: () => void
}) {
  // 全 A4 是常态：体检通过就整块不渲染，别在界面上占一行
  if (!a4 || a4.non_a4.length === 0) return null
  const sizes = [...new Set(a4.non_a4.flatMap((m) => m.sizes))].join('、')
  return (
    <div className="mt-1 rounded-[6px] border border-status-yellow/25 bg-status-yellow-bg/40 px-2 py-1.5">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <AlertTriangle className="size-3 flex-none text-status-yellow" aria-hidden />
        <span className="min-w-0 flex-1 text-[11px] leading-[1.5] text-status-yellow">
          A4 体检：{a4.non_a4.length} 份材料的页面不是 A4
          {sizes ? `（${sizes}）` : ''}
          <span className="text-muted-foreground"> · 生成卷宗时会自动缩成 A4</span>
        </span>
        {onScaleA4 && (
          <button
            type="button"
            disabled={busy}
            onClick={onScaleA4}
            title="把材料**原件**也改写成 A4（不点也不影响生成：生成卷宗时会自动转）"
            className="inline-flex h-[20px] flex-none items-center rounded-[5px] border border-status-yellow/40 bg-card px-1.5 text-[10.5px] text-status-yellow transition-colors hover:bg-secondary disabled:opacity-50"
          >
            {busy ? '转换中…' : '转原件为 A4'}
          </button>
        )}
      </div>
      <ul className="mt-1 flex flex-col gap-[1px]">
        {a4.non_a4.slice(0, 3).map((m) => (
          <li key={m.material_id} className="truncate text-[10.5px] leading-[1.5] text-muted-foreground" title={m.filename}>
            · {m.filename}
            {m.kind === 'docx' ? '（Word 页面设置）' : m.non_a4_pages > 0 ? `（${m.non_a4_pages}/${m.pages} 页）` : ''}
          </li>
        ))}
        {a4.non_a4.length > 3 && (
          <li className="text-[10.5px] leading-[1.5] text-muted-foreground">…另有 {a4.non_a4.length - 3} 份</li>
        )}
      </ul>
    </div>
  )
}

function PathLine({ label, path }: { label: string; path: string }) {
  return (
    <p className="mt-1 flex items-baseline gap-1.5 text-[11px] leading-[1.55]">
      <span className="flex-none text-muted-foreground">{label}</span>
      {/* 路径很长：截断 + title 给全量，换行会把这条撑成三四行 */}
      <span className="min-w-0 truncate font-mono text-[10.5px] text-secondary-foreground" title={path}>
        {path}
      </span>
    </p>
  )
}

/**
 * 最终卷宗那一行：文件名 + 生成时间/页数/大小 + 两个入口。
 *
 * 页数是「完整」的旁证：19 页的整卷 vs 2 页的残卷，一眼能分辨（见 `ArchiveArtifacts.warnings`）。
 * 云端存储数不出页数（要整份下载），`pageCount` 为 null 时这一项自然消失。
 */
function FinalPdfLine({
  name,
  path,
  pageCount,
  sizeBytes,
  generatedAt,
  onPreview,
  onDownload,
}: {
  name: string
  path: string | null
  pageCount: number | null
  sizeBytes: number | null
  generatedAt: string | null
  onPreview: () => void
  onDownload: () => void
}) {
  const when = shortWhen(generatedAt)
  const size = formatSize(sizeBytes)
  const meta = [when ? `生成 ${when}` : '', pageCount ? `${pageCount} 页` : '', size].filter(Boolean).join(' · ')

  return (
    <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 rounded-[6px] border border-border-light bg-card px-2 py-1.5">
      <FileText className="size-3.5 flex-none text-muted-foreground" aria-hidden />
      {/* 64ch ≈ 工作台满宽时能放下整名（含 `_20261203_2` 这类后缀）；窄容器下 min-w-0 + truncate 自己收窄，
          不需要再按断点写第二套宽度 */}
      <span className="min-w-0 max-w-[64ch] truncate text-[11.5px] leading-[1.5] font-[560]" title={path ?? name}>
        {name}
      </span>
      {meta && <span className="flex-none text-[10px] text-muted-foreground tabular-nums">{meta}</span>}
      <span className="flex-1" />
      {/* 两颗按钮绑成一组：窄容器里换行时**整组**换到下一行，而不是把 ⬇ 单独甩到第二行 */}
      <span className="flex flex-none items-center gap-1">
        <button
          type="button"
          onClick={onPreview}
          title="在新标签页里翻开整卷 PDF 核对"
          className="inline-flex h-[22px] flex-none items-center gap-1 rounded-[5px] bg-foreground px-2 text-[10.5px] font-[600] whitespace-nowrap text-background transition-opacity hover:opacity-85"
        >
          <Eye className="size-3" aria-hidden />
          查看完整卷宗
        </button>
        <button
          type="button"
          onClick={onDownload}
          aria-label="下载完整卷宗"
          title="下载这份完整卷宗（PDF）"
          className="grid size-[22px] flex-none place-items-center rounded-[5px] text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
        >
          <Download className="size-3.5" aria-hidden />
        </button>
      </span>
    </div>
  )
}

/** 字节数 → 人读的大小。0/未知一律空串（这一项就不显示，免得写「0 KB」） */
function formatSize(bytes: number | null): string {
  if (!bytes || bytes <= 0) return ''
  const kb = bytes / 1024
  return kb >= 1024 ? `${(kb / 1024).toFixed(1)} MB` : `${Math.round(kb)} KB`
}

/** ISO 串 → `MM-DD HH:mm`（服务端时区已被后端转成带偏移的 ISO，这里按浏览器本地时区显示） */
function shortWhen(iso: string | null): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

/** 状态文案：键就是后端 `ArchiveSessionStatus` 的值（`oa_filing/models/archive_session.py:10`） */
const OA_STATUS_LABEL: Record<string, string> = {
  pending: '排队中',
  in_progress: '进行中',
  completed: '已完成',
  failed: '失败',
  cancelled: '已取消',
}

/**
 * 提交链路的两层失败都要说出来：
 * ① `oa.error` = 提交本身没成功（反查不到合同 / 无权 / 无 OA 凭证）；
 * ② `session.error_message` = 会话建出来了，但 OA 那边跑失败。
 */
function OALine({ oa }: { oa: ArchiveOASubmitState }) {
  if (oa.phase === 'idle') return null

  if (oa.error) {
    return <p className="mt-1 text-[11px] leading-[1.55] text-status-red">提交失败：{oa.error}</p>
  }
  if (oa.phase === 'submitting') {
    return (
      <p className="mt-1 flex items-center gap-1 text-[11px] leading-[1.55] text-muted-foreground">
        <Loader2 className="size-3 animate-spin" aria-hidden />
        已提交，正在建立 OA 会话…
      </p>
    )
  }
  if (oa.phase === 'running') {
    const label = OA_STATUS_LABEL[oa.status] ?? oa.status
    return (
      <p className="mt-1 flex items-center gap-1 text-[11px] leading-[1.55] text-muted-foreground">
        <Loader2 className="size-3 animate-spin" aria-hidden />
        OA 处理中（{label || '进行中'}）{oa.ticks > 0 ? `，已查询 ${oa.ticks} 次` : ''}…
      </p>
    )
  }
  if (oa.phase === 'timeout') {
    return (
      <p className="mt-1 text-[11px] leading-[1.55] text-status-yellow">
        等待超时（15 分钟）：后端可能仍在跑，去 OA 页面确认结果后再决定是否重试。
      </p>
    )
  }

  // phase === 'done'
  const status = (oa.session?.status ?? '').toLowerCase()
  if (status === 'completed') {
    return (
      <p className="mt-1 text-[11px] leading-[1.55]">
        OA 归档已完成
        {oa.session?.oa_case_number ? `：案件 ${oa.session.oa_case_number}` : ''}
      </p>
    )
  }
  if (oa.session?.status) {
    const label = OA_STATUS_LABEL[status] ?? oa.session.status
    return (
      <p className="mt-1 text-[11px] leading-[1.55] text-status-red">
        会话{label}
        {oa.session.error_message ? `：${oa.session.error_message}` : ''}
      </p>
    )
  }
  return <p className="mt-1 text-[11px] leading-[1.55] text-muted-foreground">提交请求已发出，未拿到会话状态。</p>
}
