import { Loader2 } from 'lucide-react'

import type { ArchiveArtifacts } from './archive-artifacts'
import type { ArchiveOASubmitState } from './use-archive-checklist'

/**
 * 「生成归档文件夹」的产物条 + 「提交归档到 OA」的进度/结果。
 *
 * ═══ 为什么要有这一条 ═══
 * 生成完只弹一条 toast 时，「生成到哪了、最终卷宗叫什么」全在提示消失后丢失，
 * 而提交 OA 恰好需要那个**绝对路径**。所以产物常驻在这里：目录一条、最终卷宗一条。
 *
 * 提交结果的相位刻意**不复用**工具栏的 `busy`：OA 侧要开浏览器、搜案、传附件，
 * 分钟级甚至更久，占住 `busy` 会把生成 / 同步这些本地动作一起锁死。
 *
 * ⚠️ 路径是**本机磁盘路径**才有意义（后端按路径反查文件夹绑定后再上传）。
 * 云存储绑定时 `archive_dir` 是 provider 路径，提交会被后端拒掉——这里不猜，
 * 原样展示后端给的错误文案。
 */
export function ArchiveOASubmit({ artifacts, oa }: { artifacts: ArchiveArtifacts | null; oa: ArchiveOASubmitState }) {
  const finalPath = artifacts?.finalPdfPath ?? null
  return (
    <div className="border-b border-border-light bg-secondary/25 px-3.5 py-2">
      <p className="text-[10.5px] font-[650] tracking-[0.05em] text-muted-foreground/80">归档产物</p>

      {artifacts?.archiveDir ? (
        <PathLine label="归档文件夹" path={artifacts.archiveDir} />
      ) : (
        <p className="mt-1 text-[11px] leading-[1.55] text-muted-foreground/85">
          还没有生成归档文件夹——先生成，才有可提交的最终卷宗。
        </p>
      )}

      {finalPath && <PathLine label="最终卷宗" path={finalPath} />}
      {/* 「生成了但不完整」：产物在，但卷宗是残的（案卷材料有文件没能并入）。
          这条不能只做一次性 toast —— 它必须留在界面上，否则关掉提示就以为可以入卷了。 */}
      {(artifacts?.warnings ?? []).map((w) => (
        <p key={w} className="mt-1 text-[11px] leading-[1.55] text-status-yellow">
          ⚠ {w}
        </p>
      ))}

      {artifacts?.archiveDir && !finalPath && (
        <p className="mt-1 text-[11px] leading-[1.55] text-status-yellow">
          本次没有产出「5-Final案卷材料」（通常因为 4-案卷材料为空），暂无可提交的最终卷宗。
        </p>
      )}

      <OALine oa={oa} />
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
