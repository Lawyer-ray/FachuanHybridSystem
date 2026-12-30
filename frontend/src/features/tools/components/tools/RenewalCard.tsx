import { useCallback, useEffect, useState } from 'react'

import { useQuery } from '@tanstack/react-query'
import { format } from 'date-fns'
import { FileText } from 'lucide-react'
import { toast } from 'sonner'

import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import {
  deleteRecord,
  dueHint,
  listRecords,
  loadRecordDraft,
  recordDownloadUrl,
  RenewalCasePicker,
  RenewalPreviewDialog,
  sendRenewalToWechat,
  type DueHint,
  type LinkedCase,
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
  //: 关联案件（可选）。只有带上它，后端才会去案件档案取书记员/法官/执行员写进续封书
  const [linkedCase, setLinkedCase] = useState<LinkedCase | null>(null)
  const [casePickerOpen, setCasePickerOpen] = useState(false)
  const { phase, draft, error, progress, extract, render, update, load } = useRenewalDraft()

  const busy = phase === 'extracting'

  useEffect(() => {
    if (phase === 'preview' && draft) setPreviewOpen(true)
  }, [phase, draft])

  const onFiles = useCallback(
    async (files: File[]) => {
      if (files.length === 0) return
      await extract(files, linkedCase?.id ?? null)
    },
    [extract, linkedCase],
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

      {/* 关联案件可留空：留空只是「法院联系人得手工核对」，不影响识别与生成。
          默认收起——多数场景手上就一个案子，不必先选一遍 */}
      <div className="mt-2 flex items-baseline gap-1.5 text-meta text-muted-foreground @max-[280px]:mt-1.5 @max-[280px]:flex-wrap @max-[280px]:gap-x-1 @max-[280px]:gap-y-0.5">
        <span className="min-w-0 flex-1 line-clamp-2">
          {linkedCase ? `关联案件：${linkedCase.label}` : '未关联案件（法院联系人需手工核对）'}
        </span>
        {linkedCase ? (
          <button
            type="button"
            className="flex-none underline underline-offset-2 hover:text-foreground"
            onClick={() => setLinkedCase(null)}
          >
            取消关联
          </button>
        ) : (
          <button
            type="button"
            disabled={busy}
            className="flex-none underline underline-offset-2 hover:text-foreground disabled:opacity-50"
            onClick={() => setCasePickerOpen(true)}
          >
            关联案件
          </button>
        )}
      </div>

      {casePickerOpen && !linkedCase && (
        <RenewalCasePicker
          onPick={(item) => {
            setLinkedCase(item)
            setCasePickerOpen(false)
          }}
          onCancel={() => setCasePickerOpen(false)}
        />
      )}

      {busy && (
        <div className="mt-2.5" data-testid="renewal-progress">
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-secondary">
            <div
              className="h-full rounded-full bg-foreground transition-[width] duration-300"
              style={{ width: `${progress?.percent ?? 3}%` }}
            />
          </div>
          <p className="mt-1 truncate text-meta text-muted-foreground">{progress?.stage ?? '准备中…'}</p>
        </div>
      )}

      {error && <p className="mt-2 text-small text-destructive">{error}</p>}

      {/* 没有草稿时按钮禁用：它是「核对已识别出来的东西」，不是第二个上传入口
          （之前它兜底去开文件选择框，点了会莫名其妙弹出文件夹选项） */}
      <div className="mt-auto flex items-center gap-2.5 pt-3 @max-[280px]:gap-1 @max-[280px]:pt-2">
        <Button size="sm" className="@max-[280px]:px-2" disabled={busy || !draft} onClick={() => setPreviewOpen(true)}>
          {busy ? (
            <>
              <Spinner /> 识别中…
            </>
          ) : (
            '核对要素'
          )}
        </Button>
        <span className="ml-auto shrink-0 text-micro text-muted-foreground @max-[280px]:hidden">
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
        onOpenDraft={(value, record) => {
          setHistoryOpen(false)
          load(value)
          // 历史留痕带着当时关联的案件：据此决定预览里法院联系人的空态文案，
          // 否则自动生成的记录会被说成「未关联案件」
          setLinkedCase(
            record.case_id != null
              ? { id: record.case_id, label: record.case_name || `案件 ${record.case_id}` }
              : null,
          )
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

/** 到期语气 → 徽章配色：已过期红、45 天内（后端续封窗口）黄、其余灰。 */
const DUE_TONE_CLASS: Record<DueHint['tone'], string> = {
  past: 'border-status-red/40 bg-status-red-bg text-status-red-fg',
  soon: 'border-status-yellow/50 bg-status-yellow-bg text-status-yellow-fg',
  later: 'border-border bg-secondary text-muted-foreground',
}

function RenewalHistoryDialog({
  open,
  onClose,
  onOpenDraft,
}: {
  open: boolean
  onClose: () => void
  /** 带上整条留痕：卡片需要它的 `case_id` 才知道这条当时有没有关联案件 */
  onOpenDraft: (draft: RenewalDraft, record: RenewalRecord) => void
}) {
  //: 正在投递的那条；投递不可撤销且不幂等（同一份文书会再进一次传输助手），所以要挡住连点
  const [sendingId, setSendingId] = useState<number | null>(null)
  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ['preservation-renewal', 'records'],
    queryFn: () => listRecords(),
    enabled: open,
  })

  const openDraft = async (record: RenewalRecord) => {
    try {
      onOpenDraft(await loadRecordDraft(record.id), record)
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

  /**
   * 推到律师本机微信「文件传输助手」。
   *
   * 文案口径：后端回执的 `success=true` 只代表**已入队**，真实投递由后台 worker 调本机
   * helper 完成（送达与否看「微信本机投递任务」）。所以要点成功只说「已提交投递」，
   * 不许说「已发到」——那会让律师去微信里找一份还不存在的东西。
   * 会话名与文件数原样报出来：只报一句「成功」也会让人再点一次，同一份文书就进两次
   * 传输助手。失败文案走后端 message（`sendRenewalToWechat` 已在 api 层把 `{success:false}`
   * 转成 Error）。
   */
  const sendWechat = async (record: RenewalRecord) => {
    setSendingId(record.id)
    try {
      const result = await sendRenewalToWechat(record.id)
      const chat = result.chat_id ? ` →「${result.chat_id}」` : ''
      const count = typeof result.file_count === 'number' ? `，共 ${result.file_count} 个文件` : ''
      toast.success(`已提交投递（后台发送）${chat}${count}`)
    } catch (err) {
      toast.error(errMessage(err, '发到传输助手失败'))
    } finally {
      setSendingId(null)
    }
  }

  return (
    <Dialog open={open} onOpenChange={(next) => (!next ? onClose() : undefined)}>
      <DialogContent className="max-h-[calc(var(--app-vh)*80)] w-[min(880px,94vw)] overflow-y-auto sm:max-w-[880px]">
        <DialogHeader>
          <DialogTitle>续封申请书 · 历史</DialogTitle>
        </DialogHeader>
        {isLoading && <p className="text-small text-muted-foreground">加载中…</p>}
        {error && <p className="text-small text-destructive">历史加载失败，请重试</p>}
        {!isLoading && !error && (data?.items.length ?? 0) === 0 && (
          <p className="text-small text-muted-foreground">还没有记录。</p>
        )}
        <ul className="flex flex-col gap-1.5">
          {data?.items.map((record) => {
            // `next_due_date` 由自动续封扫描补齐，可能还没导出：缺就不渲染这一片，
            // 退化成「剩 NaN 天」比不显示更糟
            const due = record.next_due_date ? dueHint(record.next_due_date) : null
            return (
              <li key={record.id} className="flex items-center gap-2 rounded-card border border-border px-2.5 py-2">
                <span className="min-w-0 flex-1 truncate text-small">
                  {record.original_names.join('、') || '（无文件名）'}
                </span>
                {/* 自动生成的那几条是扫描任务夜里跑出来的，律师要先看它一眼再决定信不信 */}
                {record.auto_generated_at && (
                  <span className="flex-none rounded-tag border border-status-blue/40 bg-status-blue-bg px-1.5 py-0.5 text-meta text-status-blue">
                    自动生成
                  </span>
                )}
                {due && (
                  <span className={`flex-none rounded-tag border px-1.5 py-0.5 text-meta ${DUE_TONE_CLASS[due.tone]}`}>
                    {due.label}
                  </span>
                )}
                <span className="flex-none rounded-tag bg-secondary px-1.5 py-0.5 text-meta text-muted-foreground">
                  {STATUS_LABEL[record.status]}
                </span>
                <span className="flex-none text-meta text-muted-foreground">
                  {format(new Date(record.created_at), 'MM-dd HH:mm')}
                </span>
                {/* 「已识别」也有东西可看：当时抽出来的要素还在，打开就能接着改、重新生成 */}
                <Button size="sm" variant="outline" onClick={() => void openDraft(record)}>
                  打开
                </Button>
                {record.status === 'success' && (
                  <Button size="sm" variant="outline" onClick={() => void download(record)}>
                    下载
                  </Button>
                )}
                {/* 投递需要真的产物文件，所以和「下载」同一档可见性 */}
                {record.status === 'success' && (
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={sendingId !== null}
                    onClick={() => void sendWechat(record)}
                  >
                    {sendingId === record.id ? '发送中…' : '发到传输助手'}
                  </Button>
                )}
                <Button size="sm" variant="ghost" onClick={() => void remove(record)}>
                  删除
                </Button>
              </li>
            )
          })}
        </ul>
      </DialogContent>
    </Dialog>
  )
}
