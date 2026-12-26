import { useState } from 'react'
import { FolderOpen, Loader2, Sparkles } from 'lucide-react'

import { Dialog, DialogContent } from '@/components/ui/dialog'
import { cn } from '@/lib/utils'

import { isScanRunning, type FolderScanCandidate } from '../../../api'
import { ActionButton } from '../ui'
import { useFolderScan } from './use-folder-scan'

/**
 * 「从合同文件夹同步」弹窗（对标 admin 的 `folder_scan_modal.html`）。
 *
 * 流程：选范围 → 扫描（后台跑）→ 看候选与建议归类 → 勾选 → 导入成归档材料。
 *
 * ═══ 勾选状态是**派生 + 覆盖**，不是「同步一份副本」 ═══
 * 每行显示的值 = `我的覆盖 ?? 服务端建议`。这样：
 * - 扫描/分类在轮询中不断刷新建议时，**我没动过的行会自动跟着变**（AI 归类结果能生效）；
 * - 我手动改过的行保持我的选择（拿 `sel[path]` 覆盖），不会被下一次轮询打回原样。
 * 用 `useEffect` 把服务端数据抄进 state 的写法做不到这两条同时成立——它要么
 * 覆盖用户的选择，要么永远拿不到 AI 的新建议。
 */
export function ArchiveFolderSyncDialog({
  open,
  onOpenChange,
  contractId,
  inline = false,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  contractId: number
  /** `true` = 不套 Dialog，直接渲染成面板（工作台右栏用，避免 modal-on-modal） */
  inline?: boolean
}) {
  const scan = useFolderScan(contractId, open)
  const data = scan.latest.data
  const [subfolder, setSubfolder] = useState('')
  /** 用户覆盖：source_path → 勾选与目标清单项 */
  const [sel, setSel] = useState<Record<string, { selected: boolean; code: string }>>({})

  const candidates = data?.candidates ?? []
  const options = data?.archive_item_options ?? []
  const running = isScanRunning(data?.status)

  /** 每行的有效值 = 我的覆盖 ?? 服务端建议（见文件头注释） */
  function valueOf(c: FolderScanCandidate) {
    return sel[c.source_path] ?? { selected: c.selected && !c.already_imported, code: c.archive_item_code }
  }
  function patch(c: FolderScanCandidate, next: Partial<{ selected: boolean; code: string }>) {
    setSel((prev) => ({ ...prev, [c.source_path]: { ...valueOf(c), ...next } }))
  }

  // 直接算：候选最多几十条，比给 useMemo 配依赖更省事，也不会漏依赖
  const selectedCount = candidates.filter((c) => !c.already_imported && valueOf(c).selected).length

  const content = (
    <div className={inline ? 'flex h-full min-h-0 flex-col' : 'flex max-h-[calc(var(--app-vh)*86)] flex-col'}>
        <div className="flex flex-none items-start gap-2 border-b border-border-light px-4 py-3">
          <div className="min-w-0 flex-1">
            <p className="text-body leading-[1.5] font-[660]">从合同文件夹同步</p>
            <p className="mt-1 text-meta leading-[1.6] text-muted-foreground">
              扫合同绑定的那个文件夹，按归档清单项分类；只导入勾选的，已有材料不受影响。
            </p>
          </div>
          <button
            type="button"
            onClick={() => onOpenChange(false)}
            className="flex-none rounded-ctl px-1.5 py-0.5 text-meta text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
          >
            {inline ? '返回' : '关闭'}
          </button>
        </div>

        {/* ── 扫描范围 + 动作 ── */}
        <div className="border-b border-border-light px-5 py-3">
          <div className="flex items-center gap-2">
            <span className="text-meta font-[650] tracking-[0.04em] text-muted-foreground">扫描范围</span>
            <code className="min-w-0 flex-1 truncate text-meta text-muted-foreground/80" title={scan.subfolders.data?.root_path}>
              {scan.subfolders.data?.root_path ?? (scan.subfolders.isError ? '未绑定项目文件夹' : '')}
            </code>
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-1.5">
            <select
              className="h-[26px] max-w-[280px] flex-1 rounded-ctl border border-border bg-card px-2 text-meta"
              value={subfolder}
              disabled={running}
              onChange={(e) => setSubfolder(e.target.value)}
            >
              <option value="">全部内容（不选子文件夹）</option>
              {(scan.subfolders.data?.subfolders ?? []).map((f) => (
                <option key={f.relative_path} value={f.relative_path}>
                  {f.display_name || f.relative_path}
                </option>
              ))}
            </select>
            <ActionButton sm dark disabled={running} onClick={() => void scan.start({ rescan: false, scanSubfolder: subfolder })}>
              {scan.busy === 'scan' ? <Loader2 className="mr-1 size-3 animate-spin" /> : null}
              开始扫描
            </ActionButton>
            <ActionButton sm disabled={running} onClick={() => void scan.start({ rescan: true, scanSubfolder: subfolder })}>
              重新扫描
            </ActionButton>
            <ActionButton sm disabled={running || !data?.session_id} onClick={() => void scan.clearSessions()}>
              清空结果
            </ActionButton>
            <ActionButton
              sm
              disabled={running || !data?.session_id || scan.busy === 'ai'}
              title="让 AI 重新判定未匹配候选的归档清单项（已导入的除外）"
              onClick={() => void scan.aiClassify('unmatched')}
            >
              {scan.busy === 'ai' ? <Loader2 className="mr-1 size-3 animate-spin" /> : <Sparkles className="mr-1 size-3" />}
              AI 归类
            </ActionButton>
          </div>
        </div>

        {/* ── 进度 / 错误 ── */}
        {running && data && (
          <div className="border-b border-border-light px-5 py-2.5">
            <div className="flex items-center gap-2 text-meta text-muted-foreground">
              <Loader2 className="size-3 animate-spin" aria-hidden />
              <span className="flex-none">{data.status === 'classifying' ? 'AI 归类中' : '扫描中'} {data.progress}%</span>
              <span className="min-w-0 flex-1 truncate">{data.current_file}</span>
            </div>
            <div className="mt-1.5 h-[3px] overflow-hidden rounded-full bg-secondary">
              <div className="h-full rounded-full bg-foreground transition-[width]" style={{ width: `${data.progress}%` }} />
            </div>
          </div>
        )}
        {data?.status === 'failed' && data.error_message && (
          <p className="border-b border-border-light px-5 py-2 text-meta text-status-yellow-fg">扫描失败：{data.error_message}</p>
        )}

        {/* ── 候选列表 ── */}
        <div className="min-h-[120px] flex-1 overflow-y-auto px-2 py-1">
          {scan.latest.isPending && <p className="px-3 py-6 text-center text-meta text-muted-foreground">读取中…</p>}
          {scan.latest.isError && (
            <p className="px-3 py-6 text-center text-meta text-status-yellow-fg">
              扫描结果读取失败
              <button type="button" className="ml-1.5 underline underline-offset-2" onClick={() => void scan.latest.refetch()}>
                重试
              </button>
            </p>
          )}
          {!scan.latest.isPending && !scan.latest.isError && candidates.length === 0 && (
            <p className="px-3 py-6 text-center text-meta text-muted-foreground">
              {running ? '还没扫到文件' : '没有扫描结果：先点「开始扫描」'}
            </p>
          )}
          {candidates.map((c) => {
            const v = valueOf(c)
            const disabled = c.already_imported
            return (
              <div
                key={c.source_path}
                className={cn(
                  'flex items-start gap-2 rounded-card px-3 py-1.5 hover:bg-secondary/50',
                  disabled && 'opacity-55',
                )}
              >
                <input
                  type="checkbox"
                  className="mt-[3px] size-3 accent-foreground"
                  checked={v.selected && !disabled}
                  disabled={disabled}
                  onChange={(e) => patch(c, { selected: e.target.checked })}
                />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-baseline gap-x-1.5">
                    <span className="text-small leading-[1.5] font-[560] break-all">{c.filename}</span>
                    <span className="text-micro text-muted-foreground tabular-nums">{fmtSize(c.file_size)}</span>
                    {disabled && <span className="text-micro text-status-green-fg">已导入</span>}
                    {c.classified_by && (
                      <span className="rounded-tag border border-border-light bg-secondary px-1 text-micro text-muted-foreground">
                        {c.classified_by === 'ai' ? 'AI 归类' : c.classified_by}
                      </span>
                    )}
                  </div>
                  {(c.reason || c.skip_reason) && (
                    <p className="mt-[1px] text-micro leading-[1.5] text-muted-foreground/85">{c.skip_reason || c.reason}</p>
                  )}
                </div>
                <select
                  className="mt-[1px] h-[24px] max-w-[190px] flex-none rounded-ctl border border-border bg-card px-1.5 text-meta"
                  value={v.code}
                  disabled={disabled || !v.selected}
                  onChange={(e) => patch(c, { code: e.target.value })}
                >
                  <option value="">不指定清单项</option>
                  {options.map((o) => (
                    <option key={o.code} value={o.code}>
                      {o.name}
                    </option>
                  ))}
                </select>
              </div>
            )
          })}
        </div>

        <div className="flex flex-none items-center gap-2 border-t border-border-light px-4 py-2.5">
          <div className="mr-auto flex items-center gap-2 text-meta text-muted-foreground">
            <FolderOpen className="size-3" aria-hidden />
            {data?.summary
              ? `共 ${data.summary.total_files} 个文件 · 去重后 ${data.summary.deduped_files} · 已分类 ${data.summary.classified_files}`
              : scan.latest.isError
                ? '扫描结果读取失败'
                : '还没有扫描结果'}
            {(data?.work_log_suggestions?.length ?? 0) > 0 && ` · 工作日志建议 ${data?.work_log_suggestions.length} 条`}
          </div>
          {!inline && <ActionButton onClick={() => onOpenChange(false)}>关闭</ActionButton>}
          <ActionButton
            dark
            disabled={selectedCount === 0 || running || scan.busy === 'confirm'}
            onClick={() => {
              const items = candidates
                .filter((c) => !c.already_imported)
                .map((c) => {
                  const v = valueOf(c)
                  return {
                    source_path: c.source_path,
                    selected: v.selected,
                    category: c.suggested_category || 'archive_document',
                    archive_item_code: v.code,
                    is_docx: c.is_docx,
                  }
                })
              void scan.confirm(items, data?.work_log_suggestions ?? [])
            }}
          >
            {scan.busy === 'confirm' ? <Loader2 className="mr-1 size-3 animate-spin" /> : null}
            导入 {selectedCount} 项
          </ActionButton>
        </div>
    </div>
  )

  if (inline) return content
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-[760px] gap-0 overflow-hidden p-0">{content}</DialogContent>
    </Dialog>
  )
}

function fmtSize(n: number): string {
  if (!n) return ''
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}
