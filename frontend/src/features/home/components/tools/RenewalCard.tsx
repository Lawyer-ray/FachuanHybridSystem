import { useCallback, useEffect, useState } from 'react'

import { useQuery } from '@tanstack/react-query'
import { FileText } from 'lucide-react'
import { toast } from 'sonner'

import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import {
  deleteRecord,
  listRecords,
  loadRecordDraft,
  recordDownloadUrl,
  RenewalPreviewDialog,
  type RenewalDraft,
  type RenewalRecord,
  useRenewalDraft,
} from '@/features/preservation-renewal'
import { errMessage } from '@/lib/errors'

import { HistoryButton } from './history/HistoryParts'
import { FilePicker, Spinner, ToolShell } from './shared'

/** 法院文书常见形态：扫描件、PDF、老 .doc 都收。 */
const ACCEPT = '.pdf,.doc,.docx,.png,.jpg,.jpeg,.webp,.bmp,.tif,.tiff'

/**
 * 首页快捷工具坞的「续封申请书」卡：拖法院文书进来 → 认出要素 → 生成 docx 下载。
 *
 * 这是一个**独立入口**，不依赖任何自动发现的流程（不看提醒、不看案子状态、不写项目文件夹）：
 * 律师想用就用。理由是这个能力的第一阶段要的是「嘴上说一句就能出一份稿」，
 * 而不是让系统猜你什么时候需要它——台账/定时/提醒都是后面的事。
 *
 * 卡片本身只管拖放与状态机，字段口径全在 `domain.ts` 与预览弹窗里。
 */
export function RenewalCard() {
  const [previewOpen, setPreviewOpen] = useState(false)
  const [historyOpen, setHistoryOpen] = useState(false)
  const { phase, draft, error, progress, extract, render, update, load } = useRenewalDraft()

  const busy = phase === 'extracting'

  useEffect(() => {
    if (phase === 'preview' && draft) setPreviewOpen(true)
  }, [phase, draft])

  const onFiles = useCallback(
    async (files: File[]) => {
      if (files.length === 0) return
      await extract(files)
    },
    [extract],
  )

  const onDrop = useCallback(
    (files: File[]) => {
      void onFiles(files)
    },
    [onFiles],
  )

  return (
    <ToolShell
      icon={<FileText className="h-3.5 w-3.5" />}
      title="续封申请书"
      testId="renewal-card"
      dropAccept={ACCEPT}
      onDropFiles={onDrop}
      headerExtra={<HistoryButton title="历史记录" onClick={() => setHistoryOpen(true)} />}
    >
      <FilePicker
        label="选择文书"
        hint="PDF / Word / 图片 ≤ 20MB，可多选"
        accept={ACCEPT}
        multiple
        disabled={busy}
        onPick={onDrop}
      />

      {busy && (
        <div className="mt-2.5" data-testid="renewal-progress">
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-secondary">
            <div
              className="h-full rounded-full bg-foreground transition-[width] duration-300"
              style={{ width: `${progress?.percent ?? 3}%` }}
            />
          </div>
          <p className="mt-1 truncate text-[11px] text-muted-foreground">{progress?.stage ?? '准备中…'}</p>
        </div>
      )}

      {error && <p className="mt-2 text-[12px] text-destructive">{error}</p>}

      {/* 没有草稿时按钮禁用：它是「核对已识别出来的东西」，不是第二个上传入口
          （之前它兜底去开文件选择框，点了会莫名其妙弹出文件夹选项） */}
      <div className="mt-auto flex items-center gap-2.5 pt-3">
        <Button size="sm" disabled={busy || !draft} onClick={() => setPreviewOpen(true)}>
          {busy ? (
            <>
              <Spinner /> 识别中…
            </>
          ) : (
            '核对要素'
          )}
        </Button>
        <span className="ml-auto text-[10.5px] text-muted-foreground">
          {draft ? '已识别，可改后生成' : '多份一起识别'}
        </span>
      </div>


      <RenewalPreviewDialog
        draft={draft}
        open={previewOpen}
        rendering={phase === 'rendering'}
        error={error}
        onChange={update}
        onClose={() => setPreviewOpen(false)}
        onSubmit={(value) => {
          void render(value)
        }}
      />

      <RenewalHistoryDialog
        open={historyOpen}
        onClose={() => setHistoryOpen(false)}
        onOpenDraft={(value) => {
          setHistoryOpen(false)
          load(value)
          setPreviewOpen(true)
        }}
      />
    </ToolShell>
  )
}

/** 留痕列表：每次识别与每次生成都各落一条，产物可取回。 */
const STATUS_LABEL: Record<RenewalRecord['status'], string> = {
  draft: '已识别',
  success: '已生成',
  failed: '失败',
}

function RenewalHistoryDialog({
  open,
  onClose,
  onOpenDraft,
}: {
  open: boolean
  onClose: () => void
  onOpenDraft: (draft: RenewalDraft) => void
}) {
  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ['preservation-renewal', 'records'],
    queryFn: () => listRecords(),
    enabled: open,
  })

  const openDraft = async (record: RenewalRecord) => {
    try {
      onOpenDraft(await loadRecordDraft(record.id))
    } catch (err) {
      toast.error(errMessage(err, '打不开这条记录'))
    }
  }

  const download = async (record: RenewalRecord) => {
    try {
      window.open(await recordDownloadUrl(record.id), '_blank', 'noopener')
    } catch (err) {
      toast.error(errMessage(err, '下载失败'))
    }
  }

  const remove = async (record: RenewalRecord) => {
    try {
      await deleteRecord(record.id)
      await refetch()
    } catch (err) {
      toast.error(errMessage(err, '删除失败'))
    }
  }

  return (
    <Dialog open={open} onOpenChange={(next) => (!next ? onClose() : undefined)}>
      <DialogContent className="max-h-[80vh] w-[min(880px,94vw)] overflow-y-auto sm:max-w-[880px]">
        <DialogHeader>
          <DialogTitle>续封申请书 · 历史</DialogTitle>
        </DialogHeader>
        {isLoading && <p className="text-[12.5px] text-muted-foreground">加载中…</p>}
        {error && <p className="text-[12.5px] text-destructive">历史加载失败，请重试</p>}
        {!isLoading && !error && (data?.items.length ?? 0) === 0 && (
          <p className="text-[12.5px] text-muted-foreground">还没有记录。</p>
        )}
        <ul className="flex flex-col gap-1.5">
          {data?.items.map((record) => (
            <li key={record.id} className="flex items-center gap-2 rounded-[8px] border border-border px-2.5 py-2">
              <span className="min-w-0 flex-1 truncate text-[12.5px]">{record.original_names.join('、') || '（无文件名）'}</span>
              <span className="rounded-[5px] bg-secondary px-1.5 py-0.5 text-[11px] text-muted-foreground">
                {STATUS_LABEL[record.status]}
              </span>
              <span className="text-[11.5px] text-muted-foreground">{record.created_at.slice(0, 16).replace('T', ' ')}</span>
              {/* 「已识别」也有东西可看：当时抽出来的要素还在，打开就能接着改、重新生成 */}
              <Button size="sm" variant="outline" onClick={() => void openDraft(record)}>
                打开
              </Button>
              {record.status === 'success' && (
                <Button size="sm" variant="outline" onClick={() => void download(record)}>
                  下载
                </Button>
              )}
              <Button size="sm" variant="ghost" onClick={() => void remove(record)}>
                删除
              </Button>
            </li>
          ))}
        </ul>
      </DialogContent>
    </Dialog>
  )
}
