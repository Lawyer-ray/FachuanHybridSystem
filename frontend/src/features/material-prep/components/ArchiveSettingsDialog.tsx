import { useState } from 'react'
import { CornerLeftUp, FolderClosed, Loader2 } from 'lucide-react'
import { toast } from 'sonner'

import { ErrorBlock, LoadingBlock } from '@/components/shared/AsyncState'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { errMessage } from '@/lib/errors'
import type { components } from '@/types/api-schema'
import {
  useArchiveFolderLevel,
  useInboxSources,
  useSaveArchiveSettings,
  type InboxSource,
} from '../inbox/hooks/use-archive-settings'

/**
 * 「邮件自动归档」设置弹窗：给邮箱来源指定本地根目录 + 起始时间。
 *
 * 两个字段回答同一件事的两半——**往哪写**（根目录）与**从哪封开始写**（起始时间）：
 * 任一为空即「不自动归档」（后端 `auto_archive_ready` 就是这么判的）。
 *
 * 根目录不让手抄：`/Users/xxx/新工作/200-诉讼/2026.11.25-[民商事]…` 这种路径抄错
 * 一个字就是「保存了但永远不生效」，所以走 `folder-browse` 逐层点进去。
 *
 * 按钮文案/toast 都在这里，取数与写入在 `use-archive-settings`。
 */
export function ArchiveSettingsDialog({
  open,
  onOpenChange,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>邮件自动归档</DialogTitle>
          <DialogDescription>
            为邮箱来源指定一个本地根目录：符合条件的邮件会自动在其中新建「日期-事由」文件夹，并把附件复制进去。
          </DialogDescription>
        </DialogHeader>
        {/* 内容层只在弹窗打开时挂载（radix 关闭时不渲染 Content 子节点），
            来源列表与目录浏览的请求因此不会跟着 DeskPage 白跑一趟 */}
        <ArchiveSettingsForm onClose={() => onOpenChange(false)} />
      </DialogContent>
    </Dialog>
  )
}

/** ISO（后端 datetime）→ `datetime-local` 的本地值 `YYYY-MM-DDTHH:mm`；空/非法 → 空串 */
function isoToLocalInput(iso: string | null): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}

/** `datetime-local`（本地时间、无时区）→ ISO；空/非法 → null（= 不自动归档） */
function localInputToIso(value: string): string | null {
  if (!value) return null
  const d = new Date(value)
  return Number.isNaN(d.getTime()) ? null : d.toISOString()
}

/** 来源选择 + 选中来源的表单；来源列表的三态（载入 / 失败 / 空）也在这里 */
function ArchiveSettingsForm({ onClose }: { onClose: () => void }) {
  const sources = useInboxSources()
  const [sourceId, setSourceId] = useState<number | null>(null)

  // 自动归档只对邮件成立（一张网送达 / 法院短信 / 材料包不走邮件那条路）
  const imapSources = (sources.data ?? []).filter((s) => s.source_type === 'imap')
  // 默认选第一个：绝大多数人只有一个邮箱，多选一步没有信息量
  const current = imapSources.find((s) => s.id === sourceId) ?? imapSources[0]

  if (sources.isLoading) return <LoadingBlock size="sm" text="正在载入邮箱来源…" className="py-6" />
  if (sources.isError) {
    return (
      <ErrorBlock
        error={sources.error}
        fallback="邮箱来源加载失败"
        onRetry={() => void sources.refetch()}
      />
    )
  }
  if (!current) {
    return <p className="py-6 text-center text-[12px] text-muted-foreground">没有可配置自动归档的邮箱来源。</p>
  }

  return (
    <>
      <div className="space-y-1.5 py-2">
        <label className="text-sm font-medium" htmlFor="archive-source">
          邮箱来源
        </label>
        <select
          id="archive-source"
          value={current.id}
          onChange={(e) => {
            // radix/原生 select 给的是 string：用查表收窄，不 `as` 断言
            const picked = imapSources.find((s) => String(s.id) === e.target.value)
            if (picked) setSourceId(picked.id)
          }}
          className="h-9 w-full rounded-md border border-input bg-transparent px-2 text-sm"
        >
          {imapSources.map((s) => (
            <option key={s.id} value={s.id}>
              {s.display_name || s.imap_account || `来源 #${s.id}`}
            </option>
          ))}
        </select>
      </div>

      {/* 换来源即重挂表单：草稿用 useState 初值回填该来源的已存配置，
          不靠 effect 补写（那会先渲染上一份草稿、再闪一次） */}
      <SourceArchiveFields key={current.id} source={current} onClose={onClose} />
    </>
  )
}

/** 单个来源的归档配置表单（草稿 + 保存） */
function SourceArchiveFields({ source, onClose }: { source: InboxSource; onClose: () => void }) {
  const save = useSaveArchiveSettings()
  const [rootPath, setRootPath] = useState(source.auto_archive_root)
  const [sinceLocal, setSinceLocal] = useState(isoToLocalInput(source.auto_archive_since))

  const submit = () => {
    const body: components['schemas']['MessageSourceUpdateIn'] = {
      // 空串 = 清空（后端把 null 折成空串），不要发一个空格串当路径
      auto_archive_root: rootPath.trim() ? rootPath.trim() : null,
      auto_archive_since: localInputToIso(sinceLocal),
    }
    save
      .mutateAsync({ id: source.id, body })
      .then(() => {
        toast.success('已保存归档设置')
        onClose()
      })
      .catch((e: unknown) => toast.error(errMessage(e, '保存归档设置失败')))
  }

  return (
    <>
      <div className="space-y-3 py-2">
        <div className="space-y-1.5">
          <label className="text-sm font-medium" htmlFor="archive-root-path">
            归档根目录
          </label>
          <div className="flex items-center gap-2">
            <Input
              id="archive-root-path"
              readOnly
              value={rootPath}
              placeholder="（未设置，不会自动归档）"
              className="text-[12px]"
            />
            {rootPath && (
              <button
                type="button"
                onClick={() => setRootPath('')}
                className="flex-none text-[12px] text-secondary-foreground underline underline-offset-2 transition-colors hover:text-foreground"
              >
                清除
              </button>
            )}
          </div>
        </div>

        <FolderBrowser sourceId={source.id} onPick={setRootPath} />

        <div className="space-y-1.5">
          <label className="text-sm font-medium" htmlFor="archive-since">
            起始时间
          </label>
          <input
            id="archive-since"
            type="datetime-local"
            value={sinceLocal}
            onChange={(e) => setSinceLocal(e.target.value)}
            className="h-9 w-full rounded-md border border-input bg-transparent px-2 text-sm"
          />
          <p className="text-[11.5px] text-muted-foreground">早于该时间的邮件不处理（留空 = 不自动）</p>
        </div>
      </div>

      <DialogFooter>
        <Button variant="outline" onClick={onClose} disabled={save.isPending}>
          取消
        </Button>
        <Button onClick={submit} disabled={save.isPending}>
          {save.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
          保存
        </Button>
      </DialogFooter>
    </>
  )
}

/**
 * 目录浏览：一层一层往前走（不预取整棵树，也不从已存根目录起跳）。
 *
 * - 点一行 = **进入**该目录，不是选中它——选中的动作单独给一个按钮，
 *   这样「先看看里面有什么再决定」不必反复改选中态；
 * - 「选这个文件夹」把**当前这一层**写进草稿；根列表（path 为空）没有可选的路径，
 *   此时按钮禁点（后端此时返回的 path 就是空串）；
 * - 「上一级」只在后端给了 parent 时出现：已在允许范围的根上时 parent 是 null。
 */
function FolderBrowser({ sourceId, onPick }: { sourceId: number; onPick: (path: string) => void }) {
  const [path, setPath] = useState('')
  const level = useArchiveFolderLevel(sourceId, path)

  const data = level.data
  const parent = data?.parent ?? null
  const dirs = data?.dirs ?? []

  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between gap-2">
        <span className="text-sm font-medium">选择文件夹</span>
        <button
          type="button"
          onClick={() => onPick(path)}
          disabled={!path}
          className="text-[12px] text-secondary-foreground underline underline-offset-2 transition-colors hover:text-foreground disabled:cursor-not-allowed disabled:opacity-45"
        >
          选这个文件夹
        </button>
      </div>
      <div className="overflow-hidden rounded-md border border-border">
        {level.isLoading && <LoadingBlock size="sm" text="读取目录…" className="py-4" />}
        {level.isError && (
          <div className="space-y-1 p-2">
            <ErrorBlock
              error={level.error}
              fallback="目录读取失败"
              retryText="重试"
              className="px-2 py-3"
              onRetry={() => void level.refetch()}
            />
            {/* 越界 / 目录被删时重试也没用：留一条回到根列表的出口，
                否则弹窗只能关掉重开 */}
            {path && (
              <button
                type="button"
                onClick={() => setPath('')}
                className="text-[11.5px] text-muted-foreground underline underline-offset-2 hover:text-foreground"
              >
                回到根目录
              </button>
            )}
          </div>
        )}
        {!level.isLoading && !level.isError && (
          <>
            {parent != null && (
              <button
                type="button"
                title={parent}
                onClick={() => setPath(parent)}
                className="flex w-full items-center gap-1.5 border-b border-border px-2 py-1.5 text-left text-[12px] text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
              >
                <CornerLeftUp className="size-3.5 flex-none" aria-hidden />
                上一级
              </button>
            )}
            {dirs.length === 0 ? (
              <p className="px-2 py-2 text-[11.5px] text-muted-foreground">（这一层没有子文件夹）</p>
            ) : (
              <ul className="max-h-52 overflow-y-auto">
                {dirs.map((dir) => (
                  <li key={dir.path}>
                    <button
                      type="button"
                      title={dir.path}
                      onClick={() => setPath(dir.path)}
                      className="flex w-full items-center gap-1.5 px-2 py-1.5 text-left text-[12.5px] transition-colors hover:bg-secondary"
                    >
                      <FolderClosed className="size-3.5 flex-none text-muted-foreground" aria-hidden />
                      <span className="min-w-0 flex-1 truncate">{dir.name}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </>
        )}
      </div>
    </div>
  )
}
