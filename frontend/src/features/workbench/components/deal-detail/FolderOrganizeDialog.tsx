/**
 * 「AI 整理」复核弹窗：先看方案，再决定动哪些文件。
 *
 * 这一层只做**复核**，不做判断：谁命名、归到哪一栏，全由后端模型给草稿，
 * 律师在这里改名字、取消勾选、换归档目录，点「应用」才落盘。
 *
 * 为什么坚持两段式（plan → apply）而不是一个「一键整理」按钮：改名和移动都是
 * 不可撤销的手感破坏（Finder 里的原路径没了、正在打开的文档会失效）。把建议
 * 摆出来让人过一眼，成本是几十秒，收益是没人会因为一次模型抽风丢卷宗结构。
 */

import { useEffect, useState } from 'react'

import { Loader2, Sparkles } from 'lucide-react'
import { toast } from 'sonner'

import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { errMessage } from '@/lib/errors'

import { applyFolderOrganize, planFolderOrganize } from '../../api/folder-organize'
import { listFolderEntries } from '../../api'
import type { FolderOrganizeItem } from '../../types'

/** 单行可编辑状态：勾选 + 新名 + 归档目录 */
type Draft = FolderOrganizeItem & { checked: boolean }

export function FolderOrganizeDialog({
  contractId,
  defaultSubpath = '',
  onClose,
  onApplied,
}: {
  contractId: number
  /** 默认整理哪一层（空 = 项目根目录） */
  defaultSubpath?: string
  onClose: () => void
  /** 应用成功后通知调用方刷新目录树 */
  onApplied: () => void
}) {
  const [subpath, setSubpath] = useState(defaultSubpath)
  /**
   * 可选项**累积**而不是每次替换：只列"当前层的子目录"时，选中 `1-律师资料`
   * 之后下拉里就只剩它的子目录，当前值不在选项里（select 显空），也回不去。
   * 累积后每下钻一层就在后面追加，任何去过的层级都还能选回来。
   */
  const [options, setOptions] = useState<Array<{ label: string; value: string }>>([
    { label: '项目根目录', value: '' },
  ])
  const [loading, setLoading] = useState(false)
  const [applying, setApplying] = useState(false)
  const [drafts, setDrafts] = useState<Draft[] | null>(null)
  const [candidates, setCandidates] = useState<string[]>([])
  /** 同时写 `.md` 旁注：默认勾选（律师要的是「卷宗里能搜到内容」，不是再打开一次原件） */
  const [writeMarkdown, setWriteMarkdown] = useState(true)

  useEffect(() => {
    let cancelled = false
    listFolderEntries('contract', contractId, subpath)
      .then((res) => {
        if (cancelled) return
        const children = (res.folders ?? []).map((f) => ({ label: f.subpath, value: f.subpath }))
        setOptions((prev) => {
          const known = new Set(prev.map((o) => o.value))
          const merged = prev.map((o) => o)
          // 当前层自己先补上（从更深层退回上一层时它可能还没进过列表）
          if (subpath && !known.has(subpath)) merged.unshift({ label: subpath, value: subpath })
          for (const c of children) if (!known.has(c.value)) merged.push(c)
          return merged.sort((a, b) => (a.value === '' ? -1 : b.value === '' ? 1 : a.value.localeCompare(b.value)))
        })
      })
      .catch(() => {
        /* 目录读不到不影响分析：plan 自己会再读一次并给出更准的错 */
      })
    return () => {
      cancelled = true
    }
  }, [contractId, subpath])

  const run = async () => {
    setLoading(true)
    setDrafts(null)
    try {
      const plan = await planFolderOrganize(contractId, subpath)
      setCandidates(plan.candidates)
      setDrafts(plan.items.map((it) => ({ ...it, checked: it.renamed || Boolean(it.move_to) })))
      if (plan.items.length === 0) {
        // 「没文件」和「有文件但类型不支持」是两件事：客户来稿里最常见的是微信截图，
        // 一句「没有可整理的文件」会让人以为上传丢了。
        toast.info(
          plan.unsupported > 0
            ? `这 ${plan.unsupported} 份文件暂不支持内容分析（压缩包等），可先手动改名归档`
            : '这个目录里没有可整理的文件',
        )
      }
    } catch (e) {
      toast.error(errMessage(e, '分析失败'))
    } finally {
      setLoading(false)
    }
  }

  const patch = (i: number, next: Partial<Draft>) =>
    setDrafts((prev) => (prev ? prev.map((d, idx) => (idx === i ? { ...d, ...next } : d)) : prev))

  const apply = async () => {
    const picked = (drafts ?? []).filter((d) => d.checked)
    if (picked.length === 0) return
    setApplying(true)
    try {
      const out = await applyFolderOrganize(
        contractId,
        picked.map((d) => ({ subpath: d.subpath, new_name: d.new_name, target_subpath: d.target_subpath })),
        writeMarkdown,
      )
      if (out.failed.length === 0) {
        toast.success(`已整理 ${out.done.length} 份文件`)
      } else {
        toast.warning(`整理完成 ${out.done.length} 份，${out.failed.length} 份没动`, {
          description: out.failed[0]?.reason,
        })
      }
      onApplied()
      onClose()
    } catch (e) {
      toast.error(errMessage(e, '应用失败'))
    } finally {
      setApplying(false)
    }
  }

  const pickedCount = (drafts ?? []).filter((d) => d.checked).length

  return (
    <Dialog open onOpenChange={(v) => !v && !applying && onClose()}>
      <DialogContent className="max-h-[calc(var(--app-vh)*88)] max-w-[860px] overflow-y-auto">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Sparkles className="size-4" /> AI 整理文件夹
          </DialogTitle>
          <DialogDescription>
            先读文件正文（docx / pdf 本地解析），再让模型给出「规范文件名 + 该归到哪一栏」。方案只是建议，
            你可以逐行改名、取消勾选；点「应用」才会真的动磁盘。
          </DialogDescription>
        </DialogHeader>

        <div className="flex items-center gap-2">
          <select
            value={subpath}
            onChange={(e) => {
              setSubpath(e.target.value)
              setDrafts(null)
            }}
            aria-label="整理哪个文件夹"
            disabled={loading}
            className="h-9 min-w-0 flex-1 rounded-ctl border border-input bg-background px-2 text-body"
          >
            {options.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
          <Button onClick={() => void run()} disabled={loading}>
            {loading ? <Loader2 className="size-4 animate-spin" /> : <Sparkles className="size-4" />}
            {loading ? '分析中…' : '开始分析'}
          </Button>
        </div>

        {loading && (
          <p className="py-6 text-center text-small text-muted-foreground">
            正在读正文并让模型过一遍，几十份文件通常十几秒…
          </p>
        )}

        {drafts && drafts.length > 0 && (
          <div className="overflow-hidden rounded-card border border-border">
            <table className="w-full text-small">
              <thead className="bg-secondary/60 text-left text-meta text-muted-foreground">
                <tr>
                  <th className="w-8 px-2 py-1.5" />
                  <th className="px-2 py-1.5">现在</th>
                  <th className="px-2 py-1.5">建议名</th>
                  <th className="px-2 py-1.5">归档到</th>
                  <th className="px-2 py-1.5">说明</th>
                </tr>
              </thead>
              <tbody>
                {drafts.map((d, i) => (
                  <tr key={d.subpath} className="border-t border-border-light align-top">
                    <td className="px-2 py-1.5">
                      <input
                        type="checkbox"
                        checked={d.checked}
                        onChange={(e) => patch(i, { checked: e.target.checked })}
                        aria-label={`选择 ${d.name}`}
                      />
                    </td>
                    <td className="max-w-[180px] px-2 py-1.5 break-all text-muted-foreground">
                      {d.name}
                      {!d.has_text && (
                        <span className="ml-1 rounded bg-secondary px-1 text-micro text-muted-foreground">
                          未取到正文
                        </span>
                      )}
                    </td>
                    <td className="px-2 py-1.5">
                      <input
                        value={d.new_name}
                        onChange={(e) => patch(i, { new_name: e.target.value })}
                        aria-label={`${d.name} 的新名字`}
                        className="w-full rounded-tag border border-input bg-background px-1.5 py-1"
                      />
                    </td>
                    <td className="px-2 py-1.5">
                      <select
                        value={d.move_to}
                        onChange={(e) =>
                          patch(i, {
                            move_to: e.target.value,
                            target_subpath: e.target.value
                              ? `${d.subpath.includes('/') ? d.subpath.slice(0, d.subpath.lastIndexOf('/')) : ''}/${e.target.value}`.replace(/^\//, '')
                              : d.subpath.includes('/')
                                ? d.subpath.slice(0, d.subpath.lastIndexOf('/'))
                                : '',
                          })
                        }
                        aria-label={`${d.name} 的归档目录`}
                        className="w-full rounded-tag border border-input bg-background px-1 py-1"
                      >
                        <option value="">（留在原目录）</option>
                        {candidates.map((c) => (
                          <option key={c} value={c}>
                            {c}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td className="px-2 py-1.5 text-muted-foreground">
                      {d.summary}
                      <span className="ml-1 tabular-nums">{Math.round(d.confidence * 100)}%</span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        <div className="flex items-center justify-end gap-2 pt-1">
          <label className="mr-auto flex cursor-pointer items-center gap-1.5 text-meta text-muted-foreground">
            <input
              type="checkbox"
              checked={writeMarkdown}
              onChange={(e) => setWriteMarkdown(e.target.checked)}
            />
            同时生成 Markdown 旁注（同名 .md，便于检索）
          </label>
          <span className="text-meta text-muted-foreground">已选 {pickedCount} 份</span>
          <Button variant="outline" onClick={onClose} disabled={applying}>
            取消
          </Button>
          <Button onClick={() => void apply()} disabled={applying || pickedCount === 0}>
            {applying ? <Loader2 className="size-4 animate-spin" /> : null}
            应用整理
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}
