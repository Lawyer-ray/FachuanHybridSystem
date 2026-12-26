import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, Loader2 } from 'lucide-react'
import { toast } from 'sonner'

import { Dialog, DialogContent } from '@/components/ui/dialog'
import { cn } from '@/lib/utils'
import { errMessage } from '@/lib/errors'

import {
  deleteArchiveOverrides,
  getArchiveTemplatePreview,
  saveArchiveOverrides,
  type ArchivePreviewRow,
} from '../../../api'
import { ActionButton } from '../ui'

/**
 * 模板项的**替换词预览**（第三种预览，见 `api/archive-preview.ts` 的说明）。
 *
 * 对标 admin 的「占位符预览/编辑对话框」（`contract/detail.html`）：
 * - 逐条列出模板里的占位符与套上本合同上下文后的值；
 * - `status='empty'` 的键标红、值显示 `/` —— 这才是这个弹窗的意义：**归档前就能看到
 *   哪几个空没填**（律师看得懂「受诉法院：/」意味着什么，看不懂 docx 里的 `{{ court_name }}`）；
 * - 人工改过的替换词可以「撤销修改」（DELETE override）；改值后保存只提交**改动过的键**
 *   （没动的键继续跟着合同自动变）。
 *
 * 不做的事：不在这里生成文件，也不预览排版。要看真正的版面，用清单项上的「预览合并件」。
 */
export function ArchiveTemplatePreviewDialog({
  open,
  onOpenChange,
  contractId,
  itemName,
  templateSubtype,
  inline = false,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  contractId: number
  itemName: string
  /** 清单项的 `template` 值（`case_cover` / `inner_catalog` …），不是 code */
  templateSubtype: string | null
  /**
   * `true` = 不套 Dialog，直接渲染成一块面板（工作台右栏用）。
   *
   * 为什么需要它：工作台本身已经是 Dialog，再弹一层 Dialog 就是 **modal-on-modal**——
   * 用户会同时看到两层遮罩、Esc 先关掉的是内层、焦点陷阱也会打架。主从（master-detail）
   * 才是这种「在清单里点一项看它的详情」的正确形态。
   */
  inline?: boolean
}) {
  const qc = useQueryClient()
  const [editing, setEditing] = useState(false)
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState<string | null>(null)

  const q = useQuery({
    queryKey: ['workbench', 'archive-template-preview', contractId, templateSubtype],
    queryFn: () => getArchiveTemplatePreview(contractId, templateSubtype as string),
    enabled: open && templateSubtype != null,
    staleTime: 0,
  })

  const rows = q.data?.data ?? []
  const hasOverrides = q.data?.has_overrides === true

  /**
   * 只提交改过的键：没动的键要保持「跟着合同自动变」。
   * 不用 `useMemo`：`rows` 每次渲染都是新数组（`?? []` 的产物），
   * 包一层只会得到「依赖每次都变」的假优化 + 一条 lint 报错。
   */
  const changed = Object.entries(drafts).filter(([k, v]) => v !== (rows.find((r) => r.key === k)?.value ?? ''))

  const reload = () => qc.invalidateQueries({ queryKey: ['workbench', 'archive-template-preview', contractId, templateSubtype] })

  async function run(key: string, fn: () => Promise<void>, okText: string, failText: string) {
    setBusy(key)
    try {
      await fn()
      await reload()
      toast.success(okText)
      return true
    } catch (e) {
      toast.error(errMessage(e, failText), { duration: 8000 })
      return false
    } finally {
      setBusy(null)
    }
  }

  const content = (
    <div className={inline ? 'flex h-full min-h-0 flex-col' : 'flex max-h-[calc(var(--app-vh)*84)] flex-col'}>
        <div className="flex-none border-b border-border-light px-4 py-3">
          <p className="text-body leading-[1.5] font-[660]">{itemName}</p>
          <p className="mt-1 text-meta leading-[1.6] text-muted-foreground">
            替换词预览：模板里每个占位符会被下面这些值填进去；值为 <span className="text-status-yellow-fg">/</span> 的是没取到值。
          </p>
        </div>

        <div className="min-h-[160px] flex-1 overflow-y-auto px-4 py-2">
          {q.isPending && (
            <p className="flex items-center gap-2 py-8 text-small text-muted-foreground">
              <Loader2 className="size-3.5 animate-spin" aria-hidden /> 正在读取模板与上下文…
            </p>
          )}
          {q.isError && (
            <p className="py-8 text-small text-status-yellow-fg">
              {errMessage(q.error, '读取替换词失败')}
              <button type="button" className="ml-2 underline underline-offset-2" onClick={() => void q.refetch()}>
                重试
              </button>
            </p>
          )}
          {q.data && q.data.success === false && (
            <p className="py-8 text-small text-status-yellow-fg">{q.data.error || '模板不存在或缺少模板文件'}</p>
          )}
          {q.data?.success && rows.length === 0 && (
            <p className="py-8 text-small text-muted-foreground">这个模板里没有占位符。</p>
          )}

          {rows.map((row) => (
            <PreviewRow
              key={row.key}
              row={row}
              editing={editing}
              draft={drafts[row.key]}
              onDraft={(v) => setDrafts((prev) => ({ ...prev, [row.key]: v }))}
            />
          ))}

          {editing && (
            <p className="mt-3 rounded-ctl bg-secondary/70 px-2 py-1.5 text-meta leading-[1.6] text-muted-foreground">
              改完点「保存」：之后预览与生成都用改后的值。点「放弃修改」退出且不保存。
            </p>
          )}
          {!editing && hasOverrides && (
            <p className="mt-3 flex items-start gap-1.5 rounded-ctl bg-status-yellow-bg px-2 py-1.5 text-meta leading-[1.6] text-status-yellow-fg">
              <AlertTriangle className="mt-[2px] size-[11px] flex-none" aria-hidden />
              当前替换词被人工改过。点「撤销修改」可恢复为自动提取的值。
            </p>
          )}
        </div>

        <div className="flex flex-none items-center justify-end gap-2 border-t border-border-light px-4 py-2.5">
          {editing ? (
            <>
              <ActionButton
                onClick={() => {
                  setEditing(false)
                  setDrafts({})
                }}
              >
                放弃修改
              </ActionButton>
              <ActionButton
                dark
                disabled={busy === 'save' || changed.length === 0}
                title={changed.length === 0 ? '没有改动' : `保存 ${changed.length} 个改动过的替换词`}
                onClick={() =>
                  void run(
                    'save',
                    async () => {
                      await saveArchiveOverrides(
                        contractId,
                        templateSubtype as string,
                        Object.fromEntries(changed),
                      )
                      setEditing(false)
                      setDrafts({})
                    },
                    '替换词已保存',
                    '保存失败',
                  )
                }
              >
                {busy === 'save' ? <Loader2 className="mr-1 size-3 animate-spin" /> : null}
                保存{changed.length ? `（${changed.length}）` : ''}
              </ActionButton>
            </>
          ) : (
            <>
              <ActionButton onClick={() => onOpenChange(false)}>关闭</ActionButton>
              {hasOverrides && (
                <ActionButton
                  disabled={busy === 'revert'}
                  title="删除人工修改，恢复为自动提取的值"
                  onClick={() =>
                    void run(
                      'revert',
                      async () => {
                        await deleteArchiveOverrides(contractId, templateSubtype as string)
                      },
                      '已恢复为自动提取的值',
                      '撤销修改失败',
                    )
                  }
                >
                  {busy === 'revert' ? <Loader2 className="mr-1 size-3 animate-spin" /> : null}
                  撤销修改
                </ActionButton>
              )}
              <ActionButton
                dark
                disabled={rows.length === 0}
                onClick={() => {
                  setDrafts(Object.fromEntries(rows.map((r) => [r.key, r.value])))
                  setEditing(true)
                }}
              >
                修改
              </ActionButton>
            </>
          )}
        </div>
    </div>
  )

  if (inline) return content
  return (
    <Dialog
      open={open}
      onOpenChange={(v) => {
        if (!v) {
          setEditing(false)
          setDrafts({})
        }
        onOpenChange(v)
      }}
    >
      <DialogContent className="max-w-[640px] gap-0 overflow-hidden p-0">{content}</DialogContent>
    </Dialog>
  )
}

function PreviewRow({
  row,
  editing,
  draft,
  onDraft,
}: {
  row: ArchivePreviewRow
  editing: boolean
  draft: string | undefined
  onDraft: (v: string) => void
}) {
  const empty = row.status === 'empty'
  return (
    <div className="border-b border-border-light py-2 last:border-b-0">
      <div className={cn('text-meta font-[650]', empty ? 'text-status-yellow-fg' : 'text-muted-foreground')}>
        {row.key}
      </div>
      {editing ? (
        <textarea
          className="mt-1 w-full resize-y rounded-ctl border border-border bg-card px-2 py-1 text-small leading-[1.6]"
          rows={Math.max(2, Math.min(8, (draft ?? row.value ?? '').split('\n').length + 1))}
          value={draft ?? row.value}
          placeholder={row.value || '/'}
          onChange={(e) => onDraft(e.target.value)}
        />
      ) : (
        <div
          className={cn(
            'mt-[2px] text-small leading-[1.7] break-all whitespace-pre-wrap',
            empty ? 'text-muted-foreground/60' : 'text-foreground',
          )}
        >
          {empty ? '/' : row.value}
        </div>
      )}
    </div>
  )
}
