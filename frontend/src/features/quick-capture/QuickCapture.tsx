import { Suspense, useRef, useState } from 'react'
import { Loader2, Paperclip, Sparkles, X } from 'lucide-react'
import { toast } from 'sonner'

import { BTN_PRIMARY } from '@/components/shared/panel-styles'
import { fileFromClipboard } from '@/lib/clipboard-file'
import { errMessage } from '@/lib/errors'
import { cn } from '@/lib/utils'
import {
  fileRejectReason,
  preloadRecognizeDialog,
  RecognizeDialogLazy,
  type CandidateRow,
} from '@/features/document-recognition'

import type { CaptureStrategy } from './types'

/**
 * 快速捕获：一句话进系统，外加可选的文书。
 *
 * 这是**唯一**的一行输入实现——首页顶部「记一笔」和案件卡的「＋ 记日志」都用它，
 * 差别全部收在 `CaptureStrategy` 里（见 types.ts）。此前两边各写一套：首页那行是
 * 输入框 + 📎 + 解析确认，案件卡那边是一个自带标题/说明/提示三行文案的弹窗，
 * 同一件事两种手感、两份文案要分别维护。
 *
 * 交互固定：回车提交（防重入靠 busy 闸，按钮 disabled 拦不住回车）、⌘V 粘截图 /
 * 拖文件进输入行、📎 选文书、解析出日期才进确认弹窗（**全部**候选都在里面，
 * 多日期不再只取第一个）。
 */
export function QuickCapture({
  strategy,
  onSaved,
  onCaptured,
  className,
  autoFocus = false,
  onEscape,
}: {
  strategy: CaptureStrategy
  /** 写入成功（日志落库 / 候选行写入 / 文件归档）后由调用方刷新数据 */
  onSaved: () => void
  /**
   * 文字/候选行这条路走完（不含传文书那条）：内联使用时可据此收起这一行。
   *
   * 与 onSaved 分开是因为文书路径的弹窗会在写完后继续展示归档结果——卡片不能
   * 因为「数据变了」就把还在看的弹窗卸载掉。
   */
  onCaptured?: () => void
  /** 外壳宽度等覆盖（首页那行靠右、卡片里占满，见 cn 的类名合并） */
  className?: string
  autoFocus?: boolean
  /** Esc：卡片内联使用时收起这一行（弹窗场景不给，交给 Dialog 自己关） */
  onEscape?: () => void
}) {
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [file, setFile] = useState<File | null>(null)
  const [dragOver, setDragOver] = useState(false)
  const [dialogOpen, setDialogOpen] = useState(false)
  const [textRows, setTextRows] = useState<CandidateRow[] | undefined>(undefined)
  /**
   * 这一批候选上一次尝试是否**写进去过**（不是「跑过」）。
   * 部分失败后重试：日志域已经落过日志，只剩期限要补；整批全失败则要连日志一起重做。
   *
   * 用 ref 而不是 state：确认回调会被弹窗按需反复调用，state 的闭包快照会让第二次
   * 调用读到的还是旧值（重试就等于没生效，日志被建两遍）。
   */
  const wroteSome = useRef(false)
  const fileRef = useRef<HTMLInputElement>(null)

  const pickFile = (f: File | null | undefined) => {
    if (!f) return
    preloadRecognizeDialog()
    const reason = fileRejectReason(f)
    if (reason) {
      toast.warning(reason)
      return
    }
    setFile(f)
    setDialogOpen(true)
  }

  const submitText = async () => {
    if (busy) return // 回车与按钮共用防重入闸：按钮 disabled 拦不住回车
    const v = text.trim()
    if (!v) {
      if (strategy.emptyHint) toast.info(strategy.emptyHint)
      return
    }
    setBusy(true)
    preloadRecognizeDialog() // 解析请求期间并行下载弹窗 chunk
    try {
      const rows = await strategy.parse(v)
      if (rows.length === 0) {
        // 没有日期：收不收由域决定（提醒域拒收、日志域直接落库）
        const saved = await strategy.savePlainText(v)
        if (saved) {
          setText('')
          onSaved()
          onCaptured?.()
        } else if (strategy.plainTextHint) {
          toast.warning(strategy.plainTextHint)
        }
        return
      }
      setTextRows(rows)
      setDialogOpen(true)
    } catch (e) {
      toast.error(errMessage(e, '提交失败，请稍后重试'))
    } finally {
      setBusy(false)
    }
  }

  /** 文字路径的确认回调：逐条写入，失败的留在列表里（成功的不重复创建） */
  const confirmDatedRows = async (rows: CandidateRow[]): Promise<number> => {
    const { created, failedKeys } = await strategy.saveDatedRows(rows, text, { retry: wroteSome.current })
    // 一旦写过就保持 true（直到整批成功/关闭弹窗复位）：重试轮再次全败不能把它覆盖回 false，
    // 否则下一轮 retry=false 会让案件日志域重复 createCaseLog
    wroteSome.current = wroteSome.current || created > 0
    setTextRows((prev) => {
      if (!prev) return prev
      const remain = prev.filter((r) => failedKeys.includes(r.key))
      return remain.length > 0 ? remain : undefined
    })
    if (failedKeys.length === 0) {
      setText('')
      wroteSome.current = false
      onCaptured?.()
    }
    else toast.warning(strategy.partialSavedText(created, failedKeys.length))
    return created
  }

  const closeDialog = () => {
    setDialogOpen(false)
    setFile(null)
    setTextRows(undefined)
    wroteSome.current = false
    if (fileRef.current) fileRef.current.value = ''
  }

  const showFileChip = file !== null

  return (
    <>
      <div
        className={cn(
          // min-w 用 min(320px,100%)：宽度够时保住 320px 让它整行占位（父级 flex-wrap 会把它
          // 折到第二行），净宽不足 320px 时（Bot 并排拉宽、分屏）就缩到容器宽——
          // 写死 320px 会让整行溢出到容器外，行尾的「记一笔」被右下方的助手面板盖住看不见。
          'flex h-[42px] min-w-[min(320px,100%)] max-w-[480px] flex-1 items-center gap-[7px] rounded-panel border border-input bg-card py-0 pr-[5px] pl-[13px] shadow-sm transition-colors focus-within:border-ring/40 @min-[700px]:ml-auto',
          dragOver && 'border-ring/60 bg-secondary/60',
          className,
        )}
        onDragOver={(e) => {
          e.preventDefault()
          setDragOver(true)
        }}
        onDragLeave={() => setDragOver(false)}
        onDrop={(e) => {
          e.preventDefault()
          setDragOver(false)
          pickFile(e.dataTransfer.files?.[0])
        }}
        onPaste={(e) => {
          const f = fileFromClipboard(e.clipboardData)
          if (!f) return // 纯文字粘贴：交给输入框默认行为
          e.preventDefault()
          pickFile(f)
        }}
      >
        {busy ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin text-muted-foreground" />
        ) : showFileChip ? (
          <Paperclip className="h-3.5 w-3.5 flex-none text-muted-foreground" />
        ) : (
          <Sparkles className="h-3.5 w-3.5 text-muted-foreground" />
        )}

        {showFileChip && file ? (
          <>
            <span className="min-w-0 flex-1 truncate text-body">{file.name}</span>
            <button
              type="button"
              title="移除文件"
              aria-label="移除文件"
              className="flex h-5 w-5 flex-none items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
              onClick={() => setFile(null)}
            >
              <X className="h-3 w-3" />
            </button>
          </>
        ) : (
          <input
            className="min-w-0 flex-1 border-none bg-transparent text-body text-foreground outline-none placeholder:text-muted-foreground"
            value={text}
            autoFocus={autoFocus}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') void submitText()
              else if (e.key === 'Escape' && onEscape) onEscape()
            }}
            placeholder={strategy.placeholder}
          />
        )}

        <input
          ref={fileRef}
          type="file"
          accept=".pdf,.jpg,.jpeg,.png"
          className="hidden"
          onChange={(e) => pickFile(e.target.files?.[0])}
        />
        <button
          type="button"
          title="上传文书识别"
          aria-label="上传文书识别"
          className="flex h-[30px] w-[30px] flex-none items-center justify-center rounded-card text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground pointer-coarse:h-11 pointer-coarse:w-11"
          onClick={() => fileRef.current?.click()}
        >
          <Paperclip className="h-3.5 w-3.5" />
        </button>
        <button type="button" className={BTN_PRIMARY} onClick={showFileChip ? closeDialog : submitText} disabled={busy}>
          {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
          {showFileChip ? '识别并确认' : strategy.submitLabel}
        </button>
      </div>

      {/* 懒加载域：仅弹窗打开时挂载（open=false 常驻渲染会让首屏就拉下整个识别域） */}
      {dialogOpen && (
        <Suspense fallback={null}>
          <RecognizeDialogLazy
            open={dialogOpen}
            onClose={closeDialog}
            onSaved={onSaved}
            file={file}
            textRows={textRows}
            onConfirmText={confirmDatedRows}
            textConfirmToast={(n) => strategy.datedSavedText(n)}
          />
        </Suspense>
      )}
    </>
  )
}
