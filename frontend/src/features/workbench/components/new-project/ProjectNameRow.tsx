import { FileUp, Link2, Loader2 } from 'lucide-react'

import { Button } from '@/components/ui/button'

import { ProjectNameInput } from '../ProjectNameInput'
import { INTAKE_ACCEPT, reviewFieldLabel, type ContractIntakeController } from './use-contract-intake'

/**
 * 项目名这一格 + 右侧两个导入入口（合同文件 / OA 案号）+ 识别这一行的回话。
 *
 * ═══ 为什么单独一个文件 ═══
 * 「点图标 → 选文件 → 上传解析 → 回填」带状态（busy / 失败原因 / 摘要），塞回对话框本体
 * 会把那个文件顶过 450 行硬红线；而这一块与「当事人 / 类型 / 阶段 / 收费」互不相干，
 * 边界干净：状态由调用方用 `useContractIntake` 持有（对话框要拿 `busy` 锁住「创建项目」），
 * 这里只负责画。
 *
 * ═══ 为什么两个图标按钮不再各占半屏 ═══
 * 旧版把「AI 智能导入合同」「从 OA 案号导入」做成两块拖拽区，律师得先决定「从哪开始」。
 * 现在它们只负责**填这一句话**，弹窗的主线仍是「一句话 + chips」，入口收成图标就够了。
 */
export function ProjectNameRow({
  name,
  onNameChange,
  intake,
  fileInputRef,
  onImportFromOa,
}: {
  name: string
  onNameChange: (next: string) => void
  /** 上传解析的整块状态（`useContractIntake`）；`analyze` 没接上时按钮保持禁用 */
  intake: ContractIntakeController
  /** 隐藏的文件输入框（由调用方持有，`intake.open` 点它） */
  fileInputRef: React.RefObject<HTMLInputElement | null>
  /** 从 OA 案号带出（接线未落地，保持禁用） */
  onImportFromOa?: () => void
}) {
  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor="new-project-name" className="text-small font-medium">
        项目名称
      </label>
      <div className="flex items-start gap-1.5">
        <div className="min-w-0 flex-1">
          <ProjectNameInput
            id="new-project-name"
            value={name}
            onChange={onNameChange}
            placeholder="例：某市百货有限公司诉乙某买卖合同纠纷"
          />
        </div>
        <div className="flex flex-none gap-1">
          <Button
            type="button"
            variant="outline"
            size="icon-sm"
            aria-label="从合同文件识别"
            title="从合同文件识别：上传一份合同，自动填写项目名、当事人与收费"
            disabled={!intake.available || intake.busy}
            onClick={intake.open}
          >
            {intake.busy ? <Loader2 className="size-3.5 animate-spin" /> : <FileUp className="size-3.5" />}
          </Button>
          <Button
            type="button"
            variant="outline"
            size="icon-sm"
            aria-label="从 OA 案号带出"
            title="从 OA 案号带出"
            disabled={!onImportFromOa}
            onClick={() => onImportFromOa?.()}
          >
            <Link2 className="size-3.5" />
          </Button>
        </div>
      </div>
      <input
        ref={fileInputRef}
        type="file"
        accept={INTAKE_ACCEPT}
        aria-label="选择合同文件"
        className="hidden"
        onChange={intake.onFileChange}
      />
      <IntakeHint busy={intake.busy} error={intake.error} note={intake.note} />
    </div>
  )
}

/**
 * 识别这一行的三种回话：解析中 / 失败原因 / 成功摘要。
 *
 * 摘要只报**能核对的事实**（哪份文件、多少字、哪些字段要人看一眼），不写「识别成功」
 * 这种结论句——解析出来的值是模型给的，最终以律师在表单里看到并改过的为准。
 */
function IntakeHint({
  busy,
  error,
  note,
}: {
  busy: boolean
  error: string | null
  note: ContractIntakeController['note']
}) {
  if (busy) {
    return <p className="text-meta leading-[1.6] text-muted-foreground">正在解析合同（几十秒，别关窗口）…</p>
  }
  if (error) return <p className="text-meta leading-[1.6] text-status-yellow-fg">{error}</p>
  if (!note) return null

  return (
    <div className="flex flex-col gap-0.5">
      <p className="text-meta leading-[1.6] text-muted-foreground">
        已按 {note.filename} 回填（{note.charCount} 字{note.model ? ` · ${note.model}` : ''}），逐项核对后再创建
        {note.needsReview.length > 0 ? `；待复核：${note.needsReview.map(reviewFieldLabel).join('、')}` : ''}
      </p>
      {note.warnings.length > 0 && (
        <p className="text-meta leading-[1.6] text-status-yellow-fg">{note.warnings[0]}</p>
      )}
    </div>
  )
}
