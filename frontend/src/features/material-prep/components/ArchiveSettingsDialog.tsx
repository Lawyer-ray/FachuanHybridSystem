import { useState } from 'react'
import { Loader2 } from 'lucide-react'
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
import { cn } from '@/lib/utils'
import type { components } from '@/types/api-schema'
import { useInboxSources, useSaveArchiveSettings, type InboxSource } from '../inbox/hooks/use-archive-settings'
import { ArchiveFolderBrowser } from './ArchiveFolderBrowser'
import { MailConnectionPanel } from './MailConnectionPanel'

/**
 * 「邮件自动归档」设置弹窗：给邮箱来源指定本地根目录 + 起始时间，以及是否自动转材料包。
 *
 * 归档的两个字段回答同一件事的两半——**往哪写**（根目录）与**从哪封开始写**（起始时间）：
 * 任一为空即「不自动归档」（后端 `auto_archive_ready` 就是这么判的）。
 *
 * 自动转材料包是另一件事，开关也独立：它在收件箱里新建材料包、只复制附件字节，
 * 不认案也不写案件卷宗；关掉时发 `auto_convert_since: null`（后端「留空=不自动」）。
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
            同一个来源也可以开启「附件自动转材料包」，直接进预处理台等待拆分。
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

/** `datetime-local`（本地时间、无时区）→ ISO；空/非法 → null（= 不自动归档 / 不自动转材料包） */
function localInputToIso(value: string): string | null {
  if (!value) return null
  const d = new Date(value)
  return Number.isNaN(d.getTime()) ? null : d.toISOString()
}

/** 当前时刻的 `datetime-local` 值：开关刚打开时用它，即「从现在起的新邮件」 */
function nowLocalInput(): string {
  return isoToLocalInput(new Date().toISOString())
}

/** 来源选择 + 选中来源的表单；来源列表的三态（载入 / 失败 / 空）也在这里 */
function ArchiveSettingsForm({ onClose }: { onClose: () => void }) {
  const sources = useInboxSources()
  const [sourceId, setSourceId] = useState<number | null>(null)
  const [panelTab, setPanelTab] = useState<'archive' | 'connection'>('archive')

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
    return <p className="py-6 text-center text-small text-muted-foreground">没有可配置自动归档的邮箱来源。</p>
  }

  return (
    <>
      <div className="space-y-2 py-1">
        <div className="space-y-1.5">
          <label className="text-body font-medium" htmlFor="archive-source">
            邮箱来源
          </label>
          <select
            id="archive-source"
            value={current.id}
            onChange={(e) => {
              const picked = imapSources.find((s) => String(s.id) === e.target.value)
              if (picked) setSourceId(picked.id)
            }}
            className="h-9 w-full rounded-card border border-input bg-transparent px-2 text-body"
          >
            {imapSources.map((s) => (
              <option key={s.id} value={s.id}>
                {s.display_name || s.imap_account || `来源 #${s.id}`}
              </option>
            ))}
          </select>
        </div>

        <div className="inline-flex rounded-ctl border border-border bg-secondary/40 p-0.5" role="tablist">
          <button
            type="button"
            role="tab"
            aria-selected={panelTab === 'archive'}
            onClick={() => setPanelTab('archive')}
            className={cn(
              'rounded-tag px-3 py-1 text-small font-medium transition-colors',
              panelTab === 'archive' ? 'bg-background text-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground',
            )}
          >
            归档与转包
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={panelTab === 'connection'}
            onClick={() => setPanelTab('connection')}
            className={cn(
              'rounded-tag px-3 py-1 text-small font-medium transition-colors',
              panelTab === 'connection' ? 'bg-background text-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground',
            )}
          >
            邮箱连接
          </button>
        </div>
      </div>

      {/* 换来源即重挂表单：草稿用 useState 初值回填该来源的已存配置 */}
      {panelTab === 'archive' ? (
        <SourceArchiveFields key={`arch-${current.id}`} source={current} onClose={onClose} />
      ) : (
        <MailConnectionPanel key={`conn-${current.id}`} source={current} onClose={onClose} />
      )}
    </>
  )
}

/** 单个来源的自动化配置表单（归档根目录/起始时间 + 自动转材料包开关） */
function SourceArchiveFields({ source, onClose }: { source: InboxSource; onClose: () => void }) {
  const save = useSaveArchiveSettings()
  const [rootPath, setRootPath] = useState(source.auto_archive_root)
  const [sinceLocal, setSinceLocal] = useState(isoToLocalInput(source.auto_archive_since))
  const [convertEnabled, setConvertEnabled] = useState(source.auto_convert_since != null)
  // 已存过就回填，没存过就给「现在」：打开开关时默认只转从现在起的新邮件，不回灌历史
  const [convertSinceLocal, setConvertSinceLocal] = useState(
    isoToLocalInput(source.auto_convert_since) || nowLocalInput(),
  )

  const submit = () => {
    const convertSince = convertEnabled ? localInputToIso(convertSinceLocal) : null
    if (convertEnabled && convertSince === null) {
      toast.error('请先选择自动转材料包的起始时间')
      return
    }
    const body: components['schemas']['MessageSourceUpdateIn'] = {
      // 空串 = 清空（后端把 null 折成空串），不要发一个空格串当路径
      auto_archive_root: rootPath.trim() ? rootPath.trim() : null,
      auto_archive_since: localInputToIso(sinceLocal),
      // 关掉开关必须显式发 null：后端靠 model_fields_set 区分「清空」与「没传」
      auto_convert_since: convertSince,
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
          <label className="text-body font-medium" htmlFor="archive-root-path">
            归档根目录
          </label>
          <div className="flex items-center gap-2">
            <Input
              id="archive-root-path"
              readOnly
              value={rootPath}
              placeholder="（未设置，不会自动归档）"
              className="text-small"
            />
            {rootPath && (
              <button
                type="button"
                onClick={() => setRootPath('')}
                className="flex-none text-small text-secondary-foreground underline underline-offset-2 transition-colors hover:text-foreground"
              >
                清除
              </button>
            )}
          </div>
        </div>

        <ArchiveFolderBrowser sourceId={source.id} onPick={setRootPath} />

        <div className="space-y-1.5">
          <label className="text-body font-medium" htmlFor="archive-since">
            起始时间
          </label>
          <input
            id="archive-since"
            type="datetime-local"
            value={sinceLocal}
            onChange={(e) => setSinceLocal(e.target.value)}
            className="h-9 w-full rounded-card border border-input bg-transparent px-2 text-body"
          />
          <p className="text-meta text-muted-foreground">早于该时间的邮件不处理（留空 = 不自动）</p>
        </div>

        {/* 与上面的归档是两件事：归档复制到本地文件夹；转材料包是在收件箱里新建一条
            材料包（manual_upload），只复制字节、不认案。开关独立，见过的坑是
            「想试转包就必须先开归档」，所以这里单独一段。 */}
        <div className="space-y-2 border-t border-border pt-3">
          <div className="flex items-start justify-between gap-3">
            <div className="space-y-0.5">
              <label className="text-body font-medium" htmlFor="auto-convert-enabled">
                附件自动转材料包
              </label>
              <p className="text-meta text-muted-foreground">
                附件已在本机的邮件会自动生成材料包，出现在「材料包」页签里等待拆分（不认案、不写入案件卷宗）。
              </p>
            </div>
            <input
              id="auto-convert-enabled"
              type="checkbox"
              checked={convertEnabled}
              onChange={(e) => setConvertEnabled(e.target.checked)}
              className="mt-0.5 size-4 flex-none"
            />
          </div>
          {convertEnabled && (
            <div className="space-y-1.5">
              <label className="text-body font-medium" htmlFor="convert-since">
                转材料包起始时间
              </label>
              <input
                id="convert-since"
                type="datetime-local"
                value={convertSinceLocal}
                onChange={(e) => setConvertSinceLocal(e.target.value)}
                className="h-9 w-full rounded-card border border-input bg-transparent px-2 text-body"
              />
              <p className="text-meta text-muted-foreground">
                早于该时间的邮件不转（默认从现在开始，不回灌历史邮件）
              </p>
            </div>
          )}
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
